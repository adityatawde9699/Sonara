/**
 * Offsets come from Python, which counts code points; JavaScript strings
 * count UTF-16 units. Convert only when the text has astral characters.
 */
export function splitAtCodePoints(text: string, start: number, end: number): [string, string, string] {
  if (!/[\uD800-\uDFFF]/.test(text)) {
    return [text.slice(0, start), text.slice(start, end), text.slice(end)];
  }
  const points = Array.from(text);
  return [points.slice(0, start).join(""), points.slice(start, end).join(""), points.slice(end).join("")];
}

/** One word's span in its source block and its time in the passage: [start, end, t0, t1]. */
export type WordTiming = [number, number, number, number];

/**
 * Index of the word being spoken at `seconds` into a passage: the last
 * word that has started. -1 before the first word.
 */
export function wordAt(words: readonly WordTiming[], seconds: number): number {
  let low = 0;
  let high = words.length - 1;
  let found = -1;
  while (low <= high) {
    const middle = (low + high) >> 1;
    if (words[middle][2] <= seconds) {
      found = middle;
      low = middle + 1;
    } else {
      high = middle - 1;
    }
  }
  return found;
}
