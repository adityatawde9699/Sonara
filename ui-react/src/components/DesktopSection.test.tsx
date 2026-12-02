import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { DesktopSection } from "./DesktopSection";
import * as tauri from "../lib/tauri";

vi.mock("../lib/tauri", async () => {
  const actual = await vi.importActual<typeof import("../lib/tauri")>("../lib/tauri");
  return {
    ...actual,
    desktopSettings: vi.fn(),
    desktopUpdateSettings: vi.fn(),
    desktopSetAutostart: vi.fn(),
    onDesktopEvent: vi.fn(async () => () => {}),
  };
});

const settings = (patch: Partial<tauri.DesktopSettings> = {}): tauri.DesktopSettings => ({
  version: 1,
  closeToTray: false,
  startHiddenAtLogin: true,
  notifications: true,
  globalShortcuts: false,
  shortcuts: {
    "toggle-window": "CommandOrControl+Alt+S",
    "play-pause": "CommandOrControl+Alt+P",
    "next-passage": "CommandOrControl+Alt+Period",
    "previous-passage": "CommandOrControl+Alt+Comma",
    "open-document": "CommandOrControl+Alt+O",
    "quick-search": "CommandOrControl+Alt+F",
  },
  ...patch,
});

const status = (patch: Partial<tauri.DesktopStatus> = {}): tauri.DesktopStatus => ({
  settings: settings(),
  autostart: false,
  autostartError: null,
  trayAvailable: true,
  shortcutBackend: "native",
  shortcuts: [],
  ...patch,
});

describe("DesktopSection", () => {
  beforeEach(() => {
    vi.mocked(tauri.desktopSettings).mockReset().mockResolvedValue(status());
    vi.mocked(tauri.desktopUpdateSettings).mockReset().mockImplementation(async (next) => status({ settings: next }));
    vi.mocked(tauri.desktopSetAutostart).mockReset().mockImplementation(async (enabled) => status({ autostart: enabled }));
  });

  it("saves the close-to-tray choice", async () => {
    render(<DesktopSection />);
    const toggle = await screen.findByRole("checkbox", { name: /Keep running in the tray/ });
    expect(toggle).not.toBeChecked();
    fireEvent.click(toggle);
    await waitFor(() => expect(tauri.desktopUpdateSettings).toHaveBeenCalledWith(expect.objectContaining({ closeToTray: true })));
    expect(await screen.findByRole("checkbox", { name: /Keep running in the tray/ })).toBeChecked();
  });

  it("cannot hide to a tray that does not exist", async () => {
    vi.mocked(tauri.desktopSettings).mockResolvedValue(status({ trayAvailable: false }));
    render(<DesktopSection />);
    expect(await screen.findByRole("checkbox", { name: /Keep running in the tray/ })).toBeDisabled();
    expect(screen.getByText(/no system tray/)).toBeInTheDocument();
  });

  it("turns the login item on through the OS, and offers starting in the tray then", async () => {
    render(<DesktopSection />);
    const hidden = await screen.findByRole("checkbox", { name: /Start in the tray at login/ });
    expect(hidden).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox", { name: /Open Sonara when you log in/ }));
    await waitFor(() => expect(tauri.desktopSetAutostart).toHaveBeenCalledWith(true));
    await waitFor(() => expect(screen.getByRole("checkbox", { name: /Start in the tray at login/ })).not.toBeDisabled());
  });

  it("records a new global shortcut and shows its registration", async () => {
    vi.mocked(tauri.desktopSettings).mockResolvedValue(status({
      settings: settings({ globalShortcuts: true }),
      shortcuts: [{ action: "play-pause", description: "Play or pause reading", accelerator: "CommandOrControl+Alt+P", registered: true, error: null }],
    }));
    render(<DesktopSection />);
    const recorder = await screen.findByRole("button", { name: /Shortcut for Play or pause reading/ });
    expect(screen.getByText("Active")).toBeInTheDocument();
    fireEvent.click(recorder);
    expect(recorder).toHaveTextContent("Press keys…");
    // Modifiers alone are not a shortcut.
    fireEvent.keyDown(recorder, { key: "Control", code: "ControlLeft", ctrlKey: true });
    expect(tauri.desktopUpdateSettings).not.toHaveBeenCalled();
    fireEvent.keyDown(recorder, { key: "r", code: "KeyR", ctrlKey: true, shiftKey: true });
    await waitFor(() => expect(tauri.desktopUpdateSettings).toHaveBeenCalledWith(expect.objectContaining({
      shortcuts: expect.objectContaining({ "play-pause": "Control+Shift+KeyR" }),
    })));
  });

  it("stops recording on Escape without changing anything", async () => {
    vi.mocked(tauri.desktopSettings).mockResolvedValue(status({ settings: settings({ globalShortcuts: true }) }));
    const outside = vi.fn();
    window.addEventListener("keydown", outside);
    render(<DesktopSection />);
    const recorder = await screen.findByRole("button", { name: /Shortcut for Next passage/ });
    fireEvent.click(recorder);
    fireEvent.keyDown(recorder, { key: "Escape", code: "Escape" });
    expect(recorder).not.toHaveTextContent("Press keys…");
    expect(tauri.desktopUpdateSettings).not.toHaveBeenCalled();
    // Settings stays open: the dialog's Escape handler never sees it.
    expect(outside).not.toHaveBeenCalled();
    window.removeEventListener("keydown", outside);
  });

  it("shows a shortcut the backend refused", async () => {
    vi.mocked(tauri.desktopSettings).mockResolvedValue(status({ settings: settings({ globalShortcuts: true }) }));
    vi.mocked(tauri.desktopUpdateSettings).mockRejectedValue("Play or pause reading and Next passage use the same shortcut.");
    render(<DesktopSection />);
    fireEvent.click(await screen.findByRole("button", { name: "Remove the shortcut for Next passage" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("use the same shortcut");
  });

  it("explains that a Wayland desktop confirms the keys, and shows the keys it bound", async () => {
    vi.mocked(tauri.desktopSettings).mockResolvedValue(status({
      settings: settings({ globalShortcuts: true }),
      shortcutBackend: "portal",
      shortcuts: [
        { action: "play-pause", description: "Play or pause reading", accelerator: "Ctrl+Alt+P", registered: true, error: null },
        { action: "next-passage", description: "Next passage", accelerator: "CommandOrControl+Alt+Period", registered: false, error: "Waiting for the desktop to confirm the shortcut…" },
      ],
    }));
    render(<DesktopSection />);
    expect(await screen.findByText(/Your desktop asks you to confirm/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Shortcut for Play or pause reading: Ctrl\+Alt\+P/ })).toBeInTheDocument();
    expect(screen.getByText("Waiting for the desktop to confirm the shortcut…")).toBeInTheDocument();
  });
});
