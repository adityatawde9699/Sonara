/** Markdown heading markers are kept in the text (offsets point into it); the reader dims them. */
export const MARKDOWN_HEADING = /^(#{1,6}\s+)/;

/** A heading as the outline shows it, without Markdown or setext markers. */
export function headingLabel(text: string): string {
  const firstLine = text.split("\n")[0];
  return firstLine.replace(MARKDOWN_HEADING, "").replace(/\s+#+\s*$/, "").trim() || firstLine.trim();
}
