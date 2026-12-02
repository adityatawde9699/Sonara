import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { MemorySection } from "./MemorySection";
import * as tauri from "../lib/tauri";

vi.mock("../lib/tauri", async () => {
  const actual = await vi.importActual<typeof import("../lib/tauri")>("../lib/tauri");
  return { ...actual, memoryUsage: vi.fn() };
});

const MiB = 1024 * 1024;

describe("MemorySection", () => {
  beforeEach(() => {
    vi.mocked(tauri.memoryUsage).mockReset().mockResolvedValue({
      availableBytes: 14 * 1024 * MiB,
      totalBytes: 22 * 1024 * MiB,
      roles: [
        { role: "voice", bytes: 590 * MiB, processes: 1 },
        { role: "app", bytes: 250 * MiB, processes: 1 },
        { role: "window", bytes: 300 * MiB, processes: 2 },
      ],
    });
  });

  it("lists what each part of Sonara holds, and what is free", async () => {
    render(<MemorySection />);
    const rows = within(await screen.findByLabelText("Memory in use")).getAllByRole("term").map((term) => term.textContent);
    // Sonara first, then the window, then the voice, whatever order they came in.
    expect(rows[0]).toMatch(/^Sonara/);
    expect(rows[1]).toMatch(/^Window/);
    expect(rows[2]).toMatch(/^Piper voice/);
    expect(screen.getByText("590 MB")).toBeInTheDocument();
    expect(screen.getByText("1.1 GB")).toBeInTheDocument();
    expect(screen.getByText("Free on this system: 14 GB of 22 GB")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(tauri.memoryUsage).toHaveBeenCalledTimes(2));
  });

  it("says so where memory use cannot be read", async () => {
    vi.mocked(tauri.memoryUsage).mockResolvedValue({ availableBytes: null, totalBytes: null, roles: [] });
    render(<MemorySection />);
    expect(await screen.findByText("Memory use is not available on this system.")).toBeInTheDocument();
    expect(screen.queryByText(/Free on this system/)).not.toBeInTheDocument();
  });
});
