import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { ReaderPanel } from "./ReaderPanel";
import { headingLabel } from "../lib/outline";
import { type FrontendChunk, getDocumentText, getReaderDocument, renderPdfPage } from "../lib/tauri";
import { splitAtCodePoints } from "../lib/readAlong";

vi.mock("../lib/tauri", () => ({ getDocumentText: vi.fn(), getReaderDocument: vi.fn(), renderPdfPage: vi.fn() }));

const documentText = Array.from({ length: 35 }, (_, index) =>
  index === 30 ? "A later paragraph about narration." : `Paragraph ${index + 1}.`
).join("\n\n");

describe("ReaderPanel", () => {
  beforeEach(() => {
    vi.mocked(getDocumentText).mockReset();
    vi.mocked(getDocumentText).mockResolvedValue(documentText);
  });

  it("loads locally extracted text and pages long documents", async () => {
    render(<ReaderPanel sourceName="report.pdf" sourceSha256="hash-1" />);

    expect(await screen.findByText("Paragraph 1.")).toBeInTheDocument();
    expect(screen.getByText("35 paragraphs")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Next" }));

    expect(await screen.findByText("A later paragraph about narration.")).toBeInTheDocument();
    expect(screen.getByText("Section 2 of 2")).toBeInTheDocument();
    expect(screen.getByText("Locally extracted text · prepare speech again to highlight along with the audio")).toBeInTheDocument();
  });

  it("searches the extracted text and reports no matches", async () => {
    render(<ReaderPanel sourceName="report.pdf" sourceSha256="hash-2" />);
    await screen.findByText("Paragraph 1.");
    const search = screen.getByRole("textbox", { name: "Search in document" });
    fireEvent.change(search, { target: { value: "narration" } });

    expect(await screen.findByText("A later paragraph about narration.")).toBeInTheDocument();
    expect(screen.getByText("1", { selector: ".reader-match-count" })).toBeInTheDocument();

    fireEvent.change(search, { target: { value: "not present" } });
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("No matches in this document."));
  });

  it("offers retry when text extraction fails", async () => {
    vi.mocked(getDocumentText).mockRejectedValueOnce(new Error("Text extraction failed."));
    render(<ReaderPanel sourceName="report.pdf" sourceSha256="hash-3" />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Text extraction failed.");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(getDocumentText).toHaveBeenCalledTimes(2));
    expect(await screen.findByText("Paragraph 1.")).toBeInTheDocument();
  });
});

describe("ReaderPanel read-along", () => {
  const blocks = Array.from({ length: 40 }, (_, index) => ({
    id: `b-${index}`,
    kind: "paragraph",
    text: index === 33 ? "First sentence here. Second sentence is spoken now." : `Block ${index + 1}.`,
  }));
  const chunks: FrontendChunk[] = [
    { durationSeconds: 2, pauseAfterMs: 0, source: { blockId: "b-0", start: 0, end: 8 } },
    { durationSeconds: 2, pauseAfterMs: 0, source: { blockId: "b-33", start: 0, end: 21 } },
    { durationSeconds: 2, pauseAfterMs: 0, source: { blockId: "b-33", start: 21, end: 51 } },
  ];

  beforeEach(() => {
    vi.mocked(getReaderDocument).mockReset();
    vi.mocked(getReaderDocument).mockResolvedValue({ sourceSha256: "h", blocks });
    vi.mocked(getDocumentText).mockReset();
  });

  it("highlights the spoken passage and follows it to its page", async () => {
    const { rerender } = render(<ReaderPanel sourceName="r.pdf" sourceSha256="h" chunks={chunks} activeChunk={0} />);
    expect(await screen.findByText("Block 1.", { selector: "mark" })).toBeInTheDocument();
    expect(getDocumentText).not.toHaveBeenCalled();

    rerender(<ReaderPanel sourceName="r.pdf" sourceSha256="h" chunks={chunks} activeChunk={2} />);
    const spoken = await screen.findByText("Second sentence is spoken now.", { selector: "mark" });
    expect(spoken).toHaveAttribute("aria-current", "true");
    expect(spoken.closest("p")).toHaveClass("is-speaking");
    expect(screen.getByText("Section 2 of 2")).toBeInTheDocument();
  });

  it("highlights words timed by the engine unless turned off", async () => {
    const timed: FrontendChunk[] = chunks.map((chunk, index) => index === 2
      ? { ...chunk, words: [[21, 27, 0.1, 0.5], [28, 36, 0.6, 1.0], [37, 39, 1.1, 1.3]], wordTiming: "engine" }
      : chunk);
    render(<ReaderPanel sourceName="r.pdf" sourceSha256="h" chunks={timed} activeChunk={2} getPassageTime={() => 0.7} position={0.7} />);
    expect(await screen.findByTestId("spoken-word")).toHaveTextContent("sentence");
    expect(screen.getByRole("button", { name: "Highlight words" })).toHaveAttribute("aria-pressed", "true");
  });

  it("highlights estimated word timing only when asked, and says it is estimated", async () => {
    const timed: FrontendChunk[] = chunks.map((chunk, index) => index === 2
      ? { ...chunk, words: [[21, 27, 0.1, 0.5], [28, 36, 0.6, 1.0], [37, 39, 1.1, 1.3]], wordTiming: "estimate" }
      : chunk);
    let time = 0.7;
    const { rerender } = render(<ReaderPanel sourceName="r.pdf" sourceSha256="h" chunks={timed} activeChunk={2} getPassageTime={() => time} position={0.7} />);
    const toggle = await screen.findByRole("button", { name: "Highlight words estimated" });
    expect(toggle).toHaveAttribute("aria-pressed", "false");
    expect(screen.queryByTestId("spoken-word")).not.toBeInTheDocument();
    fireEvent.click(toggle);
    expect(await screen.findByTestId("spoken-word")).toHaveTextContent("sentence");
    expect(screen.getByTestId("spoken-word").closest("mark")).toHaveTextContent("Second sentence is spoken now.");

    time = 1.2;
    rerender(<ReaderPanel sourceName="r.pdf" sourceSha256="h" chunks={timed} activeChunk={2} getPassageTime={() => time} position={1.2} />);
    await waitFor(() => expect(screen.getByTestId("spoken-word")).toHaveTextContent("is"));

    expect(toggle).toHaveAttribute("title", expect.stringContaining("estimates it"));
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-pressed", "false");
    await waitFor(() => expect(screen.queryByTestId("spoken-word")).not.toBeInTheDocument());
    expect(screen.getByText("Second sentence is spoken now.", { selector: "mark" })).toBeInTheDocument();
    window.localStorage.removeItem("sonara.reader.highlightEstimatedWords");
  });

  it("offers no word toggle for sessions without word timings", async () => {
    render(<ReaderPanel sourceName="r.pdf" sourceSha256="h" chunks={chunks} activeChunk={0} />);
    await screen.findByText("Block 1.", { selector: "mark" });
    expect(screen.queryByRole("button", { name: "Highlight words" })).not.toBeInTheDocument();
  });

  it("stops following after a manual page turn until re-enabled", async () => {
    const { rerender } = render(<ReaderPanel sourceName="r.pdf" sourceSha256="h" chunks={chunks} activeChunk={0} />);
    await screen.findByText("Block 1.", { selector: "mark" });
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.click(screen.getByRole("button", { name: "Previous" }));
    rerender(<ReaderPanel sourceName="r.pdf" sourceSha256="h" chunks={chunks} activeChunk={1} />);
    expect(screen.getByText("Section 1 of 2")).toBeInTheDocument();
    const follow = screen.getByRole("button", { name: "Follow along" });
    expect(follow).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(follow);
    expect(await screen.findByText("Section 2 of 2")).toBeInTheDocument();
  });

  it("starts listening from a paragraph's first passage", async () => {
    const onPlay = vi.fn();
    render(<ReaderPanel sourceName="r.pdf" sourceSha256="h" chunks={chunks} activeChunk={0} onPlayFromChunk={onPlay} />);
    await screen.findByText("Block 1.", { selector: "mark" });
    // Following the player turns to the spoken passage's section once the
    // text loads. On a slow runner that can land after the click and undo
    // it, so click until the next section shows; Next stops at the last one.
    await waitFor(() => {
      fireEvent.click(screen.getByRole("button", { name: "Next" }));
      expect(screen.getByText("Section 2 of 2")).toBeInTheDocument();
    });
    fireEvent.click(await screen.findByRole("button", { name: "Listen from paragraph 34" }));
    expect(onPlay).toHaveBeenCalledWith(1);
    // Paragraphs without a passage have no play button.
    expect(screen.queryByRole("button", { name: "Listen from paragraph 35" })).not.toBeInTheDocument();
  });

  it("shows a cited span on its page and offers to listen from it", async () => {
    vi.mocked(getReaderDocument).mockResolvedValue({
      sourceSha256: "h",
      pageLabel: "page",
      blocks: blocks.map((block, index) => ({ ...block, page: index < 30 ? 1 : 2 })),
    });
    const onPlay = vi.fn();
    render(
      <ReaderPanel
        sourceName="r.pdf" sourceSha256="h" chunks={chunks} activeChunk={0} onPlayFromChunk={onPlay}
        jumpTarget={{ blockId: "b-33", start: 21, end: 51, key: 1 }}
      />
    );
    const cited = await screen.findByText("Second sentence is spoken now.", { selector: "mark.reader-cited" });
    expect(cited.closest("p")).toHaveClass("is-cited");
    // A PDF is shown by its real pages.
    expect(screen.getByRole("spinbutton", { name: "Go to page" })).toHaveValue(2);
    expect(screen.getByRole("status")).toHaveTextContent("Showing the cited passage · page 2");
    expect(screen.getByText("Page 2")).toHaveClass("reader-page-marker");
    // The passage that speaks offset 21 of block 34 is passage 3.
    fireEvent.click(screen.getByRole("button", { name: "Listen from here" }));
    expect(onPlay).toHaveBeenCalledWith(2);
    expect(screen.queryByText("Showing the cited passage", { exact: false })).not.toBeInTheDocument();
  });

  it("says so when a cited block is not in the document", async () => {
    render(<ReaderPanel sourceName="r.pdf" sourceSha256="h" chunks={chunks} jumpTarget={{ blockId: "gone", start: 0, end: 1, key: 1 }} />);
    expect(await screen.findByText(/cited passage is not in this document/)).toBeInTheDocument();
  });

  it("falls back to plain text when the extracted blocks are unavailable", async () => {
    vi.mocked(getReaderDocument).mockRejectedValueOnce(new Error("missing"));
    vi.mocked(getDocumentText).mockResolvedValueOnce("Plain one.\n\nPlain two.");
    render(<ReaderPanel sourceName="r.pdf" sourceSha256="h" chunks={chunks} activeChunk={0} />);
    expect(await screen.findByText("Plain one.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Follow along" })).not.toBeInTheDocument();
  });

  it("slices offsets by code point, not UTF-16 unit", () => {
    expect(splitAtCodePoints("ab😀cd", 2, 3)).toEqual(["ab", "😀", "cd"]);
    expect(splitAtCodePoints("abcd", 1, 3)).toEqual(["a", "bc", "d"]);
  });
});

describe("ReaderPanel structure and outline", () => {
  const structured = [
    { id: "s-0", kind: "heading", level: 1, text: "# Field guide", page: 1 },
    { id: "s-1", kind: "paragraph", text: "An opening paragraph.", page: 1 },
    { id: "s-2", kind: "heading", level: 2, text: "## Birds", page: 1 },
    { id: "s-3", kind: "list_item", text: "- Wren", page: 1 },
    { id: "s-4", kind: "quote", text: "“A quoted line.”", page: 2 },
    { id: "s-5", kind: "table_row", text: "Name | Wingspan", page: 2 },
    ...Array.from({ length: 30 }, (_, index) => ({ id: `s-${index + 6}`, kind: "paragraph", text: `Filler ${index + 1}.`, page: 3 })),
    { id: "s-36", kind: "heading", level: 2, text: "## Trees", page: 4 },
    { id: "s-37", kind: "paragraph", text: "Oak and ash.", page: 4 },
  ];

  beforeEach(() => {
    vi.mocked(getDocumentText).mockReset();
    vi.mocked(getReaderDocument).mockReset();
  });

  it("shows headings, quotes and table rows as such, and offers no outline without headings", async () => {
    vi.mocked(getReaderDocument).mockResolvedValue({ sourceSha256: "s", pageLabel: "section", blocks: structured.slice(0, 6).map(({ page: _page, ...block }) => block) });
    render(<ReaderPanel sourceName="guide.md" sourceSha256="s" />);
    const title = await screen.findByRole("heading", { name: "Field guide" });
    expect(title.tagName).toBe("H3");
    expect(screen.getByRole("heading", { name: "Birds" }).tagName).toBe("H4");
    expect(title.querySelector(".reader-markup")).toHaveTextContent("#");
    expect(screen.getByText("“A quoted line.”").tagName).toBe("BLOCKQUOTE");
    expect(screen.getByText("Wingspan", { selector: ".reader-cell" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Contents" })).toBeInTheDocument();
    // "- Wren" has its own marker; no second bullet.
    expect(screen.getByText("- Wren")).not.toHaveClass("has-bullet");

    vi.mocked(getReaderDocument).mockResolvedValue({ sourceSha256: "t", pageLabel: "section", blocks: [{ id: "p", kind: "paragraph", text: "Only text." }] });
    render(<ReaderPanel sourceName="plain.txt" sourceSha256="t" />);
    await screen.findByText("Only text.");
    expect(screen.getAllByRole("button", { name: "Contents" })).toHaveLength(1);
  });

  it("goes to a heading from the outline and marks the section being read", async () => {
    vi.mocked(getReaderDocument).mockResolvedValue({ sourceSha256: "s", pageLabel: "page", blocks: structured });
    render(<ReaderPanel sourceName="guide.pdf" sourceSha256="s" />);
    fireEvent.click(await screen.findByRole("button", { name: "Contents" }));
    const outline = screen.getByRole("navigation", { name: "Contents" });
    expect(within(outline).getAllByRole("button").map((button) => button.textContent)).toEqual(["Field guide1", "Birds1", "Trees4"]);
    expect(within(outline).getByRole("button", { name: /^Field guide/ })).toHaveAttribute("aria-current", "location");

    fireEvent.click(within(outline).getByRole("button", { name: /^Trees/ }));
    expect(await screen.findByText("Oak and ash.")).toBeInTheDocument();
    expect(screen.getByRole("spinbutton", { name: "Go to page" })).toHaveValue(4);
    expect(within(outline).getByRole("button", { name: /^Trees/ })).toHaveAttribute("aria-current", "location");
    await waitFor(() => expect(screen.getByRole("heading", { name: "Trees" })).toHaveFocus());
  });

  it("moves between headings with Alt+arrows and jumps to a typed page", async () => {
    vi.mocked(getReaderDocument).mockResolvedValue({ sourceSha256: "s", pageLabel: "page", blocks: structured });
    render(<ReaderPanel sourceName="guide.pdf" sourceSha256="s" />);
    await screen.findByText("An opening paragraph.");
    fireEvent.keyDown(window, { key: "ArrowDown", altKey: true });
    await waitFor(() => expect(screen.getByRole("heading", { name: "Birds" })).toHaveFocus());
    fireEvent.keyDown(window, { key: "ArrowDown", altKey: true });
    expect(await screen.findByText("Oak and ash.")).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "ArrowUp", altKey: true });
    expect(await screen.findByText("An opening paragraph.")).toBeInTheDocument();

    const pageBox = screen.getByRole("spinbutton", { name: "Go to page" });
    fireEvent.change(pageBox, { target: { value: "3" } });
    fireEvent.keyDown(pageBox, { key: "Enter" });
    expect(await screen.findByText("Filler 1.")).toBeInTheDocument();
    expect(screen.getByText("Page 3", { selector: ".reader-page-marker" })).toBeInTheDocument();
  });

  it("labels outline entries without Markdown markers", () => {
    expect(headingLabel("## Birds ##")).toBe("Birds");
    expect(headingLabel("Results\n=======")).toBe("Results");
    expect(headingLabel("INTRODUCTION")).toBe("INTRODUCTION");
  });
});

describe("ReaderPanel original PDF pages", () => {
  const pdfBlocks = [
    { id: "p-0", kind: "heading", level: 1, text: "Quiet places", page: 1, region: [0.1, 0.1, 0.9, 0.15] as [number, number, number, number] },
    { id: "p-1", kind: "paragraph", text: "Woodlands absorb sound.", page: 1, region: [0.1, 0.2, 0.9, 0.3] as [number, number, number, number] },
    { id: "p-2", kind: "paragraph", text: "Shores have a rhythm.", page: 2, region: [0.1, 0.1, 0.9, 0.2] as [number, number, number, number] },
  ];
  const pdfChunks: FrontendChunk[] = pdfBlocks.map((block, index) => ({
    durationSeconds: 2, pauseAfterMs: 0, unitId: `u-${index}`, source: { blockId: block.id, start: 0, end: block.text.length },
  }));

  beforeEach(() => {
    localStorage.clear();
    vi.mocked(getReaderDocument).mockReset();
    vi.mocked(renderPdfPage).mockReset();
    vi.mocked(renderPdfPage).mockResolvedValue(new Uint8Array([137, 80, 78, 71]).buffer);
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:page"), revokeObjectURL: vi.fn() }));
  });

  it("shows the original page with the spoken passage outlined, and listens from a clicked block", async () => {
    vi.mocked(getReaderDocument).mockResolvedValue({ sourceSha256: "p", pageLabel: "page", blocks: pdfBlocks });
    const onPlay = vi.fn();
    render(<ReaderPanel sourceName="quiet.pdf" sourceSha256="p" chunks={pdfChunks} activeChunk={1} onPlayFromChunk={onPlay} />);
    fireEvent.click(await screen.findByRole("button", { name: "Page" }));
    const page = await screen.findByRole("img", { name: "Page 1 of the original PDF" });
    expect(page).toHaveAttribute("src", "blob:page");
    expect(renderPdfPage).toHaveBeenCalledWith(1, expect.any(Number));
    expect(screen.getByRole("button", { name: "Listen from “Woodlands absorb sound.”" })).toHaveClass("is-speaking");
    expect(screen.getByText(/The original page, drawn on this device/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Listen from “Quiet places”" }));
    expect(onPlay).toHaveBeenCalledWith(0);
    // The choice is kept for next time.
    expect(localStorage.getItem("sonara.reader.view")).toBe("page");
  });

  it("offers the text when a page cannot be drawn", async () => {
    vi.mocked(getReaderDocument).mockResolvedValue({ sourceSha256: "p", pageLabel: "page", blocks: pdfBlocks });
    vi.mocked(renderPdfPage).mockRejectedValue(new Error("The original PDF is no longer at /gone.pdf."));
    localStorage.setItem("sonara.reader.view", "page");
    render(<ReaderPanel sourceName="quiet.pdf" sourceSha256="p" />);
    expect(await screen.findByRole("alert")).toHaveTextContent("no longer at /gone.pdf");
    fireEvent.click(screen.getByRole("button", { name: "Show the text instead" }));
    expect(await screen.findByText("Woodlands absorb sound.")).toBeInTheDocument();
  });

  it("offers no page view for documents without real pages", async () => {
    vi.mocked(getReaderDocument).mockResolvedValue({ sourceSha256: "q", pageLabel: "section", blocks: [{ id: "x", kind: "paragraph", text: "Plain." }] });
    render(<ReaderPanel sourceName="plain.docx" sourceSha256="q" />);
    await screen.findByText("Plain.");
    expect(screen.queryByRole("button", { name: "Page" })).not.toBeInTheDocument();
  });
});
