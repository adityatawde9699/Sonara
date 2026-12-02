import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { DesktopAction, FrontendSession, OpenedDocument } from "../lib/tauri";

const SHA = "cd".repeat(32);
const session: FrontendSession = {
  sourceName: "book.epub",
  sourceSha256: SHA,
  narrationRulesetVersion: "rules-7",
  voice: "en_US-ryan-medium",
  sampleRate: 22050,
  channels: 1,
  sampleWidthBytes: 2,
  audioBaseUrl: "http://127.0.0.1:5555/v1/token",
  chunks: [
    { durationSeconds: 10, pauseAfterMs: 0, unitId: "u-a" },
    { durationSeconds: 20, pauseAfterMs: 0, unitId: "u-b" },
    { durationSeconds: 30, pauseAfterMs: 0, unitId: "u-c" },
  ],
};

const backend = vi.hoisted(() => ({
  handlers: {} as Record<string, (payload: unknown) => void>,
  opened: [] as Array<OpenedDocument | Error | null>,
  setPlaying: vi.fn().mockResolvedValue(undefined),
  finished: vi.fn().mockResolvedValue(undefined),
}));

vi.mock("../lib/tauri", async () => {
  const actual = await vi.importActual<typeof import("../lib/tauri")>("../lib/tauri");
  return {
    ...actual,
    isTauriAvailable: () => true,
    currentSession: vi.fn(async () => session),
    loadProgress: vi.fn(async () => null),
    saveProgress: vi.fn(async () => undefined),
    listVoices: vi.fn(async () => []),
    listLibrary: vi.fn(async () => []),
    pickDocument: vi.fn(async () => null),
    onSynthesisFinished: vi.fn(async () => () => {}),
    onSynthesisProgress: vi.fn(async () => () => {}),
    desktopSetPlaying: backend.setPlaying,
    notifyReadingFinished: backend.finished,
    takeOpenedDocument: vi.fn(async () => {
      const next = backend.opened.shift() ?? null;
      if (next instanceof Error) throw next;
      return next;
    }),
    onDesktopEvent: vi.fn(async (event: string, handler: (payload: unknown) => void) => {
      backend.handlers[event] = handler;
      return () => delete backend.handlers[event];
    }),
  };
});

const { useSonara } = await import("./useSonara");
const { useDesktop } = await import("./useDesktop");
const tauri = await import("../lib/tauri");

type Handler = ((details: MediaSessionActionDetails) => void) | null;
let mediaHandlers: Record<string, Handler>;
let audio: HTMLAudioElement;

function installMediaSession() {
  mediaHandlers = {};
  const mediaSession = {
    metadata: null as MediaMetadata | null,
    playbackState: "none",
    setActionHandler: vi.fn((action: string, handler: Handler) => { mediaHandlers[action] = handler; }),
    setPositionState: vi.fn(),
  };
  Object.defineProperty(navigator, "mediaSession", { configurable: true, value: mediaSession });
  vi.stubGlobal("MediaMetadata", class {
    title: string;
    artist: string;
    album: string;
    constructor(init: { title: string; artist: string; album: string }) {
      this.title = init.title;
      this.artist = init.artist;
      this.album = init.album;
    }
  });
  return mediaSession;
}

function renderDesktop() {
  const onOpened = vi.fn();
  const onOpenLibrary = vi.fn();
  const onQuickSearch = vi.fn();
  const hook = renderHook(() => {
    const sonara = useSonara();
    const desktop = useDesktop({ sonara, onOpened, onOpenLibrary, onQuickSearch });
    return { sonara, desktop };
  });
  hook.result.current.sonara.audioRef.current = audio;
  return { ...hook, onOpened, onOpenLibrary, onQuickSearch };
}

async function renderReady() {
  const rendered = renderDesktop();
  await waitFor(() => expect(rendered.result.current.sonara.phase).toBe("ready"));
  await waitFor(() => expect(backend.handlers["desktop-action"]).toBeDefined());
  return rendered;
}

const audioPlayCount = () => (audio.play as unknown as { mock: { calls: unknown[] } }).mock.calls.length;
const act_ = (action: DesktopAction) => act(() => backend.handlers["desktop-action"](action));

beforeEach(() => {
  backend.handlers = {};
  backend.opened = [];
  backend.setPlaying.mockClear();
  backend.finished.mockClear();
  audio = document.createElement("audio");
  audio.play = vi.fn().mockResolvedValue(undefined) as unknown as HTMLMediaElement["play"];
  audio.pause = vi.fn();
  audio.load = vi.fn();
  Object.defineProperty(audio, "readyState", { configurable: true, get: () => HTMLMediaElement.HAVE_ENOUGH_DATA });
  Object.defineProperty(audio, "duration", { configurable: true, value: 10 });
});

afterEach(() => {
  vi.unstubAllGlobals();
  Reflect.deleteProperty(navigator, "mediaSession");
});

describe("useDesktop", () => {
  it("plays and pauses from the tray and reports playback for the tray", async () => {
    const { result } = await renderReady();
    await act_("play-pause");
    await waitFor(() => expect(audio.play).toHaveBeenCalled());
    act(() => result.current.sonara.handlePlaying());
    await waitFor(() => expect(backend.setPlaying).toHaveBeenLastCalledWith(true));

    await act_("play-pause");
    expect(audio.pause).toHaveBeenCalled();
    await waitFor(() => expect(result.current.sonara.playerState.isPlaying).toBe(false));
    await waitFor(() => expect(backend.setPlaying).toHaveBeenLastCalledWith(false));
  });

  it("pauses before the computer sleeps, and never starts playback for it", async () => {
    const { result } = await renderReady();
    await act_("pause");
    expect(audio.play).not.toHaveBeenCalled();
    expect(result.current.sonara.playerState.isPlaying).toBe(false);

    await act_("play-pause");
    await waitFor(() => expect(result.current.sonara.playerState.isPlaying).toBe(true));
    await act_("pause");
    expect(audio.pause).toHaveBeenCalled();
    expect(result.current.sonara.playerState.isPlaying).toBe(false);
    await waitFor(() => expect(backend.setPlaying).toHaveBeenLastCalledWith(false));
  });

  it("moves between passages, restarting the current one after a few seconds", async () => {
    const { result } = await renderReady();
    await act_("next-passage");
    expect(result.current.sonara.playerState.segment).toBe(1);
    await act_("next-passage");
    expect(result.current.sonara.playerState.segment).toBe(2);
    // Past the last passage nothing happens.
    await act_("next-passage");
    expect(result.current.sonara.playerState.segment).toBe(2);

    audio.currentTime = 7;
    await act_("previous-passage");
    expect(result.current.sonara.playerState.segment).toBe(2);
    expect(audio.src).toMatch(/\/2$/);
    audio.currentTime = 1;
    await act_("previous-passage");
    expect(result.current.sonara.playerState.segment).toBe(1);
  });

  it("routes navigation actions to the app", async () => {
    const rendered = await renderReady();
    await act_("open-library");
    expect(rendered.onOpenLibrary).toHaveBeenCalled();
    await act_("quick-search");
    expect(rendered.onQuickSearch).toHaveBeenCalled();
    await act_("open-settings");
    expect(rendered.result.current.sonara.isSettingsOpen).toBe(true);
    await act_("open-document");
    expect(tauri.pickDocument).toHaveBeenCalled();
  });

  it("shows a document opened from outside, and the reader for the open one", async () => {
    const rendered = await renderReady();
    backend.opened.push({ displayName: "book.epub", sourceSha256: SHA, isCurrent: true, ignored: 0, origin: "drop" });
    await act(async () => backend.handlers["document-opened"](null));
    await waitFor(() => expect(rendered.onOpened).toHaveBeenCalledWith("current"));
    expect(rendered.result.current.sonara.phase).toBe("ready");

    backend.opened.push({ displayName: "notes.md", sourceSha256: null, isCurrent: false, ignored: 2, origin: "instance" });
    await act(async () => backend.handlers["document-opened"](null));
    await waitFor(() => expect(rendered.onOpened).toHaveBeenLastCalledWith("selected"));
    expect(rendered.result.current.sonara.phase).toBe("selected");
    expect(rendered.result.current.sonara.documentName).toBe("notes.md");
    expect(rendered.result.current.sonara.statusText).toContain("2 other files were not opened");
  });

  it("shows why an opened file was refused", async () => {
    const rendered = await renderReady();
    backend.opened.push(new Error("Choose a readable PDF, text, Markdown, DOCX, or EPUB document."));
    await act(async () => backend.handlers["document-opened"](null));
    await waitFor(() => expect(rendered.result.current.sonara.errorText).toContain("Choose a readable"));
    expect(rendered.onOpened).toHaveBeenCalledWith("failed");
    expect(rendered.result.current.sonara.phase).toBe("ready");
  });

  it("takes a document passed on the command line before it listened", async () => {
    backend.opened.push({ displayName: "report.pdf", sourceSha256: null, isCurrent: false, ignored: 0, origin: "launch" });
    const rendered = renderDesktop();
    await waitFor(() => expect(rendered.onOpened).toHaveBeenCalledWith("selected"));
    expect(rendered.result.current.sonara.documentName).toBe("report.pdf");
  });

  it("offers again a document Sonara stopped preparing", async () => {
    backend.opened.push({ displayName: "long.pdf", sourceSha256: null, isCurrent: false, ignored: 0, origin: "interrupted" });
    const rendered = renderDesktop();
    await waitFor(() => expect(rendered.onOpened).toHaveBeenCalledWith("selected"));
    expect(rendered.result.current.sonara.documentName).toBe("long.pdf");
    expect(rendered.result.current.sonara.statusText).toMatch(/closed before this document's speech was ready/);
    expect(audioPlayCount()).toBe(0);
  });

  it("shows a launch document after the previous session is restored, not under it", async () => {
    let restore = (_value: FrontendSession) => {};
    vi.mocked(tauri.currentSession).mockImplementationOnce(() => new Promise((resolve) => { restore = resolve; }));
    backend.opened.push({ displayName: "report.pdf", sourceSha256: null, isCurrent: false, ignored: 0, origin: "launch" });
    const rendered = renderDesktop();
    await waitFor(() => expect(backend.handlers["document-opened"]).toBeDefined());
    // The restore finishes after the event listeners are up.
    await act(async () => restore(session));
    await waitFor(() => expect(rendered.onOpened).toHaveBeenCalledWith("selected"));
    expect(rendered.result.current.sonara.phase).toBe("selected");
    expect(rendered.result.current.sonara.documentName).toBe("report.pdf");
  });

  it("recognises a launch document that is the restored session", async () => {
    backend.opened.push({ displayName: "book.epub", sourceSha256: SHA, isCurrent: true, ignored: 0, origin: "launch" });
    const rendered = renderDesktop();
    await waitFor(() => expect(rendered.onOpened).toHaveBeenCalledWith("current"));
    expect(rendered.result.current.sonara.phase).toBe("ready");
  });

  it("shows the drop overlay only while a document is dragged over", async () => {
    const { result } = await renderReady();
    await waitFor(() => expect(backend.handlers["document-drag"]).toBeDefined());
    act(() => backend.handlers["document-drag"](true));
    expect(result.current.desktop.dragging).toBe(true);
    act(() => backend.handlers["document-drag"](false));
    expect(result.current.desktop.dragging).toBe(false);
  });

  it("drives the OS media controls", async () => {
    const mediaSession = installMediaSession();
    const { result } = await renderReady();
    await waitFor(() => expect(mediaSession.metadata).not.toBeNull());
    expect(mediaSession.metadata).toMatchObject({ title: "book.epub", artist: "Sonara", album: "Passage 1 of 3" });
    expect(mediaSession.playbackState).toBe("paused");

    act(() => mediaHandlers.nexttrack?.({ action: "nexttrack" }));
    expect(result.current.sonara.playerState.segment).toBe(1);
    await waitFor(() => expect(mediaSession.metadata).toMatchObject({ album: "Passage 2 of 3" }));

    act(() => mediaHandlers.seekto?.({ action: "seekto", seekTime: 35 }));
    expect(result.current.sonara.playerState.segment).toBe(2);

    act(() => mediaHandlers.play?.({ action: "play" }));
    await waitFor(() => expect(audio.play).toHaveBeenCalled());
    act(() => result.current.sonara.handlePlaying());
    await waitFor(() => expect(mediaSession.playbackState).toBe("playing"));
    expect(mediaSession.setPositionState).toHaveBeenCalledWith(expect.objectContaining({ duration: 60 }));
  });

  it("notifies once the last passage ends", async () => {
    const { result } = await renderReady();
    await act_("next-passage");
    await act_("next-passage");
    act(() => result.current.sonara.handleEnded());
    await waitFor(() => expect(backend.finished).toHaveBeenCalledTimes(1));
  });
});
