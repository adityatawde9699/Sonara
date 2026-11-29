import { useEffect, useState } from "react";
import { type WordTiming, splitAtCodePoints, wordAt } from "../lib/readAlong";

interface Props {
  /** The whole block's text. */
  text: string;
  start: number;
  end: number;
  /** Word timings inside [start, end), in block offsets. */
  words: readonly WordTiming[];
  /** Seconds into the passage being played. */
  getTime: () => number;
  playing: boolean;
  /** Changes on a seek or a time update, so a paused passage shows the right word. */
  position: number;
}

/** How often playback time is sampled; words last about 250 ms. */
const SAMPLE_MS = 50;

/**
 * The block being read: the passage marked, and inside it the word being
 * spoken. Playback time is sampled every 50 ms while playing; this
 * re-renders only when the word changes.
 */
export function SpokenPassage({ text, start, end, words, getTime, playing, position }: Props) {
  const [word, setWord] = useState(-1);

  useEffect(() => {
    if (!words.length) return;
    const tick = () => {
      const next = wordAt(words, getTime());
      setWord((current) => (current === next ? current : next));
    };
    // A timer, not animation frames: WebKit throttles those to about one
    // a second when the window is hidden or not composited.
    const first = window.setTimeout(tick, 0);
    const timer = playing ? window.setInterval(tick, SAMPLE_MS) : undefined;
    return () => {
      window.clearTimeout(first);
      window.clearInterval(timer);
    };
  }, [words, getTime, playing, position]);

  const [before, spoken, after] = splitAtCodePoints(text, start, end);
  const current = word >= 0 ? words[word] : undefined;
  let inner: React.ReactNode = spoken;
  if (current && current[0] >= start && current[1] <= end) {
    const [lead, said, rest] = splitAtCodePoints(spoken, current[0] - start, current[1] - start);
    inner = <>{lead}<span className="reader-word" data-testid="spoken-word">{said}</span>{rest}</>;
  }
  return <>{before}<mark className="reader-spoken" aria-current="true">{inner}</mark>{after}</>;
}
