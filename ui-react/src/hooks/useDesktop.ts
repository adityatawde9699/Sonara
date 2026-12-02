import { useEffect, useLayoutEffect, useRef, useState } from "react";
import {
  type DesktopAction,
  desktopSetPlaying,
  notifyReadingFinished,
  onDesktopEvent,
} from "../lib/tauri";
import { isListeningPhase, type OpenDocumentOutcome, type useSonara } from "./useSonara";

type Sonara = ReturnType<typeof useSonara>;

interface DesktopOptions {
  sonara: Sonara;
  /** Where an opened document should be shown. */
  onOpened: (outcome: OpenDocumentOutcome) => void;
  onOpenLibrary: () => void;
  onQuickSearch: () => void;
}

/** Restart the passage rather than going back, after this many seconds of it. */
const RESTART_PASSAGE_AFTER_S = 3;

/**
 * The webview's side of desktop integration. Actions from the tray, OS-wide
 * shortcuts and the OS media controls; documents opened from outside the
 * window; and the playback state the tray and the media controls show.
 */
export function useDesktop({ sonara, onOpened, onOpenLibrary, onQuickSearch }: DesktopOptions) {
  const [dragging, setDragging] = useState(false);
  const { tauriReady, session, phase, playerState } = sonara;
  const listening = Boolean(session) && isListeningPhase(phase);

  // Handlers registered once call the latest render's actions.
  const latest = useRef({ sonara, onOpened, onOpenLibrary, onQuickSearch, listening });
  useLayoutEffect(() => {
    latest.current = { sonara, onOpened, onOpenLibrary, onQuickSearch, listening };
  });

  const passageStep = (direction: 1 | -1) => {
    const { sonara: current, listening: canListen } = latest.current;
    if (!canListen || !current.session) return;
    const segment = current.playerState.segment;
    if (direction < 0 && current.passageTime() > RESTART_PASSAGE_AFTER_S) {
      current.seekToChunk(segment);
      return;
    }
    current.seekToChunk(segment + direction);
  };

  const runAction = (action: DesktopAction) => {
    const current = latest.current;
    switch (action) {
      case "play-pause":
        if (current.listening) current.sonara.togglePlayback();
        break;
      case "pause":
        if (current.sonara.playerState.isPlaying) current.sonara.pausePlayback();
        break;
      case "next-passage":
        passageStep(1);
        break;
      case "previous-passage":
        passageStep(-1);
        break;
      case "open-document":
        void current.sonara.chooseDocument();
        break;
      case "open-library":
        current.onOpenLibrary();
        break;
      case "quick-search":
        current.onQuickSearch();
        break;
      case "open-settings":
        current.sonara.setIsSettingsOpen(true);
        break;
      case "toggle-window":
        break;
    }
  };
  const runActionRef = useRef(runAction);
  useLayoutEffect(() => {
    runActionRef.current = runAction;
  });

  // Backend events, registered once.
  useEffect(() => {
    if (!tauriReady) return;
    const unlisteners: Array<() => void> = [];
    let disposed = false;
    const receive = async () => {
      const outcome = await latest.current.sonara.receiveOpenedDocument();
      if (outcome && !disposed) latest.current.onOpened(outcome);
    };
    const register = async () => {
      const pairs = [
        onDesktopEvent<DesktopAction>("desktop-action", (action) => runActionRef.current(action)),
        onDesktopEvent<null>("document-opened", () => void receive()),
        onDesktopEvent<boolean>("document-drag", (active) => setDragging(Boolean(active))),
      ];
      for (const pending of pairs) {
        try {
          const unlisten = await pending;
          if (disposed) unlisten();
          else unlisteners.push(unlisten);
        } catch {
          /* event API unavailable */
        }
      }
      // A document passed on the command line arrived before we listened.
      await receive();
    };
    void register();
    return () => {
      disposed = true;
      unlisteners.forEach((unlisten) => unlisten());
    };
  }, [tauriReady]);

  // The tray shows Play or Pause and the document being read.
  const playing = listening && playerState.isPlaying;
  useEffect(() => {
    if (!tauriReady) return;
    void desktopSetPlaying(playing).catch(() => undefined);
  }, [playing, tauriReady, session?.sourceSha256]);

  // Finishing a document is worth a notification (shown only when Sonara is
  // not in front).
  const reachedEnd = listening && playerState.reachedEnd;
  useEffect(() => {
    if (tauriReady && reachedEnd) void notifyReadingFinished().catch(() => undefined);
  }, [reachedEnd, tauriReady]);

  // OS media controls: MPRIS on Linux, the media transport controls on
  // Windows and Now Playing on macOS, where the WebView supports them.
  const mediaSession = typeof navigator !== "undefined" && "mediaSession" in navigator ? navigator.mediaSession : null;
  const passageCount = session?.chunks.length ?? 0;
  useEffect(() => {
    if (!mediaSession) return;
    if (!listening || !session) {
      mediaSession.metadata = null;
      mediaSession.playbackState = "none";
      return;
    }
    if (typeof MediaMetadata !== "undefined") {
      mediaSession.metadata = new MediaMetadata({
        title: session.sourceName,
        artist: "Sonara",
        album: `Passage ${playerState.segment + 1} of ${Math.max(passageCount, playerState.expectedChunks)}`,
      });
    }
  }, [listening, mediaSession, passageCount, playerState.expectedChunks, playerState.segment, session]);

  useEffect(() => {
    if (!mediaSession || !listening) return;
    mediaSession.playbackState = playing ? "playing" : "paused";
  }, [listening, mediaSession, playing]);

  const wholeSecond = Math.floor(playerState.globalPosition);
  useEffect(() => {
    if (!mediaSession?.setPositionState || !listening) return;
    const duration = playerState.estimatedDuration || playerState.totalDuration;
    if (!(duration > 0)) return;
    try {
      mediaSession.setPositionState({
        duration,
        position: Math.min(duration, Math.max(0, playerState.globalPosition)),
        playbackRate: playerState.playbackRate,
      });
    } catch {
      /* rejected position state; the controls still work */
    }
    // Once a second is enough; the OS extrapolates from the rate.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [listening, mediaSession, wholeSecond, playerState.playbackRate, playerState.totalDuration, playerState.estimatedDuration]);

  useEffect(() => {
    if (!mediaSession || !listening) return;
    const handlers: Array<[MediaSessionAction, MediaSessionActionHandler]> = [
      ["play", () => void latest.current.sonara.startPlayback()],
      ["pause", () => latest.current.sonara.pausePlayback()],
      ["nexttrack", () => passageStep(1)],
      ["previoustrack", () => passageStep(-1)],
      ["seekforward", (details) => latest.current.sonara.seekRelative(details.seekOffset ?? 10)],
      ["seekbackward", (details) => latest.current.sonara.seekRelative(-(details.seekOffset ?? 10))],
      ["seekto", (details) => {
        if (typeof details.seekTime === "number") latest.current.sonara.seekTo(details.seekTime);
      }],
    ];
    for (const [action, handler] of handlers) {
      try {
        mediaSession.setActionHandler(action, handler);
      } catch {
        /* this WebView does not support the action */
      }
    }
    return () => {
      for (const [action] of handlers) {
        try {
          mediaSession.setActionHandler(action, null);
        } catch {
          /* unsupported */
        }
      }
    };
    // passageStep reads `latest`; the handlers need registering only once per session.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [listening, mediaSession]);

  return { dragging };
}
