import { describe, expect, it } from "vitest";
import { type WordTiming, wordAt } from "./readAlong";

describe("wordAt", () => {
  const words: WordTiming[] = [[0, 5, 0.1, 0.4], [6, 9, 0.5, 0.7], [10, 14, 1.0, 1.4]];

  it("finds the last word that has started", () => {
    expect(wordAt(words, 0)).toBe(-1);
    expect(wordAt(words, 0.1)).toBe(0);
    expect(wordAt(words, 0.45)).toBe(0);
    expect(wordAt(words, 0.6)).toBe(1);
    expect(wordAt(words, 9)).toBe(2);
    expect(wordAt([], 1)).toBe(-1);
  });
});
