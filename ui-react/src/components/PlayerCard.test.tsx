import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { PlayerCard } from "./PlayerCard";
import type { FrontendSession } from "../lib/tauri";
import type { PlayerState } from "../hooks/useSonara";

const mockSession: FrontendSession = {
  sourceName: "sample_article.pdf",
  sourceSha256: "sha256-abcdef",
  narrationRulesetVersion: "1",
  voice: "en_US-john-medium",
  sampleRate: 22050,
  channels: 1,
  sampleWidthBytes: 2,
  audioBaseUrl: "http://127.0.0.1:5432/audio",
  chunks: [
    { durationSeconds: 10, pauseAfterMs: 300 },
    { durationSeconds: 15, pauseAfterMs: 400 },
    { durationSeconds: 12, pauseAfterMs: 0 },
  ],
};

const defaultPlayerState: PlayerState = {
  isPlaying: false,
  segment: 0,
  globalPosition: 5,
  totalDuration: 37,
  playbackRate: 1.0,
  hasError: false,
  errorMessage: "",
  statusMessage: "Ready to play.",
  canRetry: false,
  canSkip: false,
  expectedChunks: 3,
  isComplete: true,
  isBuffering: false,
  estimatedDuration: 37,
  reachedEnd: false,
};

describe("PlayerCard component", () => {
  it("renders document title, voice and transport buttons", () => {
    const audioRef = { current: document.createElement("audio") };
    render(
      <PlayerCard
        session={mockSession}
        state={defaultPlayerState}
        audioRef={audioRef}
        chunkStarts={[0, 10, 25]}
        onPlay={vi.fn()}
        onPause={vi.fn()}
        onSeek={vi.fn()}
        onSeekChunk={vi.fn()}
        onSpeedChange={vi.fn()}
        onRetry={vi.fn()}
        onSkip={vi.fn()}
        onLoadedMetadata={vi.fn()}
        onTimeUpdate={vi.fn()}
        onError={vi.fn()}
        onPlaying={vi.fn()}
        onEnded={vi.fn()}
        onCanPlay={vi.fn()}
        onWaiting={vi.fn()} onAudioPause={vi.fn()}
      />
    );

    expect(screen.getByText("sample_article.pdf")).toBeInTheDocument();
    expect(screen.getByText("en_US-john-medium")).toBeInTheDocument();

    const playBtn = screen.getByRole("button", { name: /Play audio narration/i });

    expect(playBtn).toBeEnabled();
    expect(screen.queryByRole("button", { name: /Pause audio narration/i })).not.toBeInTheDocument();
  });

  it("shows pause as the primary transport action while playing", () => {
    const onPause = vi.fn();
    const audioRef = { current: document.createElement("audio") };
    render(
      <PlayerCard
        session={mockSession}
        state={{ ...defaultPlayerState, isPlaying: true }}
        audioRef={audioRef}
        chunkStarts={[0, 10, 25]}
        onPlay={vi.fn()}
        onPause={onPause}
        onSeek={vi.fn()}
        onSeekChunk={vi.fn()}
        onSpeedChange={vi.fn()}
        onRetry={vi.fn()}
        onSkip={vi.fn()}
        onLoadedMetadata={vi.fn()}
        onTimeUpdate={vi.fn()}
        onError={vi.fn()}
        onPlaying={vi.fn()}
        onEnded={vi.fn()}
        onCanPlay={vi.fn()}
        onWaiting={vi.fn()} onAudioPause={vi.fn()}
      />
    );
    fireEvent.click(screen.getByRole("button", { name: /Pause audio narration/i }));
    expect(onPause).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("button", { name: /Play audio narration/i })).not.toBeInTheDocument();
  });

  it("calls onPlay when Play button is clicked", () => {
    const onPlay = vi.fn();
    const audioRef = { current: document.createElement("audio") };
    render(
      <PlayerCard
        session={mockSession}
        state={defaultPlayerState}
        audioRef={audioRef}
        chunkStarts={[0, 10, 25]}
        onPlay={onPlay}
        onPause={vi.fn()}
        onSeek={vi.fn()}
        onSeekChunk={vi.fn()}
        onSpeedChange={vi.fn()}
        onRetry={vi.fn()}
        onSkip={vi.fn()}
        onLoadedMetadata={vi.fn()}
        onTimeUpdate={vi.fn()}
        onError={vi.fn()}
        onPlaying={vi.fn()}
        onEnded={vi.fn()}
        onCanPlay={vi.fn()}
        onWaiting={vi.fn()} onAudioPause={vi.fn()}
      />
    );

    fireEvent.click(screen.getByRole("button", { name: /Play audio narration/i }));
    expect(onPlay).toHaveBeenCalledTimes(1);
  });

  it("exposes real passage navigation, relative seeking, and supported speed choices", () => {
    const onSeek = vi.fn();
    const onSeekChunk = vi.fn();
    const onSpeedChange = vi.fn();
    const audioRef = { current: document.createElement("audio") };
    render(
      <PlayerCard
        session={mockSession}
        state={{ ...defaultPlayerState, segment: 1, globalPosition: 15 }}
        audioRef={audioRef}
        chunkStarts={[0, 10, 25]}
        onPlay={vi.fn()}
        onPause={vi.fn()}
        onSeek={onSeek}
        onSeekChunk={onSeekChunk}
        onSpeedChange={onSpeedChange}
        onRetry={vi.fn()}
        onSkip={vi.fn()}
        onLoadedMetadata={vi.fn()}
        onTimeUpdate={vi.fn()}
        onError={vi.fn()}
        onPlaying={vi.fn()}
        onEnded={vi.fn()}
        onCanPlay={vi.fn()}
        onWaiting={vi.fn()} onAudioPause={vi.fn()}
      />
    );

    fireEvent.click(screen.getByRole("button", { name: "Previous passage" }));
    expect(onSeekChunk).toHaveBeenCalledWith(0);
    fireEvent.click(screen.getByRole("button", { name: "Forward 10 seconds" }));
    expect(onSeek).toHaveBeenCalledWith(25);
    fireEvent.click(screen.getByRole("button", { name: "Next passage" }));
    expect(onSeekChunk).toHaveBeenCalledWith(2);
    fireEvent.change(screen.getByRole("combobox", { name: "Adjust playback speed" }), { target: { value: "1.2" } });
    expect(onSpeedChange).toHaveBeenCalledWith(1.2);
  });

  it("renders interactive passage dots and triggers onSeekChunk", () => {
    const onSeekChunk = vi.fn();
    const audioRef = { current: document.createElement("audio") };
    render(
      <PlayerCard
        session={mockSession}
        state={defaultPlayerState}
        audioRef={audioRef}
        chunkStarts={[0, 10, 25]}
        onPlay={vi.fn()}
        onPause={vi.fn()}
        onSeek={vi.fn()}
        onSeekChunk={onSeekChunk}
        onSpeedChange={vi.fn()}
        onRetry={vi.fn()}
        onSkip={vi.fn()}
        onLoadedMetadata={vi.fn()}
        onTimeUpdate={vi.fn()}
        onError={vi.fn()}
        onPlaying={vi.fn()}
        onEnded={vi.fn()}
        onCanPlay={vi.fn()}
        onWaiting={vi.fn()} onAudioPause={vi.fn()}
      />
    );

    const dot2 = screen.getByLabelText("Jump to passage 2 of 3");
    expect(dot2).toBeInTheDocument();
    expect(screen.getByText("Passages")).toBeInTheDocument();
    expect(screen.getByText("Passage 1 of 3")).toBeInTheDocument();

    fireEvent.click(dot2);
    expect(onSeekChunk).toHaveBeenCalledWith(1);
  });

  it("renders retry and skip buttons when errors are reported", () => {
    const onRetry = vi.fn();
    const onSkip = vi.fn();
    const errorState: PlayerState = {
      ...defaultPlayerState,
      hasError: true,
      canRetry: true,
      canSkip: true,
      errorMessage: "Passage 1 failed to decode.",
    };

    const audioRef = { current: document.createElement("audio") };
    render(
      <PlayerCard
        session={mockSession}
        state={errorState}
        audioRef={audioRef}
        chunkStarts={[0, 10, 25]}
        onPlay={vi.fn()}
        onPause={vi.fn()}
        onSeek={vi.fn()}
        onSeekChunk={vi.fn()}
        onSpeedChange={vi.fn()}
        onRetry={onRetry}
        onSkip={onSkip}
        onLoadedMetadata={vi.fn()}
        onTimeUpdate={vi.fn()}
        onError={vi.fn()}
        onPlaying={vi.fn()}
        onEnded={vi.fn()}
        onCanPlay={vi.fn()}
        onWaiting={vi.fn()} onAudioPause={vi.fn()}
      />
    );

    expect(screen.getByText("Passage 1 failed to decode.")).toBeInTheDocument();
    const retryBtn = screen.getByRole("button", { name: /Retry current passage/i });
    const skipBtn = screen.getByRole("button", { name: /Skip to next passage/i });

    expect(retryBtn).toBeInTheDocument();
    expect(skipBtn).toBeInTheDocument();

    fireEvent.click(retryBtn);
    expect(onRetry).toHaveBeenCalledTimes(1);

    fireEvent.click(skipBtn);
    expect(onSkip).toHaveBeenCalledTimes(1);
  });
  it("shows passages still being prepared and an estimated length while streaming", () => {
    const partial = { ...mockSession, chunks: mockSession.chunks.slice(0, 1) };
    const { container } = render(
      <PlayerCard
        session={partial}
        state={{ ...defaultPlayerState, totalDuration: 10, expectedChunks: 3, isComplete: false, estimatedDuration: 30 }}
        audioRef={{ current: document.createElement("audio") }}
        chunkStarts={[0]}
        onPlay={vi.fn()} onPause={vi.fn()} onSeek={vi.fn()} onSeekChunk={vi.fn()}
        onSpeedChange={vi.fn()} onRetry={vi.fn()} onSkip={vi.fn()}
        onLoadedMetadata={vi.fn()} onTimeUpdate={vi.fn()} onError={vi.fn()}
        onPlaying={vi.fn()} onEnded={vi.fn()} onCanPlay={vi.fn()} onWaiting={vi.fn()} onAudioPause={vi.fn()}
      />
    );
    expect(screen.getByText(/Passage 1 of 3 · 1 ready/)).toBeInTheDocument();
    expect(screen.getByText(/about 0:30 in all/)).toBeInTheDocument();
    expect(container.querySelectorAll(".dot.pending")).toHaveLength(2);
    expect(screen.getAllByRole("button", { name: /Jump to passage/ })).toHaveLength(1);
    // The next passage can be asked for; the player waits until it is ready.
    expect(screen.getByRole("button", { name: "Next passage" })).toBeEnabled();
  });
});
