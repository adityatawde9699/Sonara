import { useEffect, useMemo, useRef, useState } from "react";
import { type FrontendChunk, type PageLabel, getDocumentText, getReaderDocument } from "../lib/tauri";
import { splitAtCodePoints } from "../lib/readAlong";
import { MARKDOWN_HEADING, headingLabel } from "../lib/outline";
import { AArrowDown, AArrowUp, ListTree, Play, Search, ZoomIn, ZoomOut } from "lucide-react";
import { SpokenPassage } from "./SpokenPassage";
import { PdfPage } from "./PdfPage";

const BLOCKS_PER_PAGE = 28;
const LIST_MARKER = /^\s*(?:[-*+•●▪◦‣⁃]|\d{1,3}[.)]|[A-Za-z][.)])\s/;
const EMPTY_WORDS: [] = [];

interface Props {
  sourceName: string;
  sourceSha256: string;
  /** The session's passages; each may carry its source span. */
  chunks?: FrontendChunk[];
  /** Index of the passage the player is on. */
  activeChunk?: number;
  /** Start listening from a passage. */
  onPlayFromChunk?: (index: number) => void;
  /** A span to show, such as a passage the assistant cited. A new `key` shows it again. */
  jumpTarget?: JumpTarget | null;
  /** Seconds into the active passage, for highlighting the spoken word. */
  getPassageTime?: () => number;
  isPlaying?: boolean;
  /** The player's position; changes on seeks and time updates. */
  position?: number;
}

const WORDS_KEY = "sonara.reader.highlightWords";
const VIEW_KEY = "sonara.reader.view";

function savedView(): "text" | "page" {
  try {
    return window.localStorage.getItem(VIEW_KEY) === "page" ? "page" : "text";
  } catch {
    return "text";
  }
}
const NO_TIME = () => 0;

/**
 * Word timing from the engine (a voice exported with alignments) is shown
 * unless turned off. Timing Sonara estimates from word length is shown only
 * when asked for, and says it is an estimate.
 */
const ESTIMATED_WORDS_KEY = "sonara.reader.highlightEstimatedWords";

function savedWordSetting(key: string, fallback: boolean): boolean {
  try {
    const saved = window.localStorage.getItem(key);
    return saved === null ? fallback : saved === "on";
  } catch {
    return fallback;
  }
}

export interface JumpTarget {
  blockId: string;
  start: number;
  end: number;
  key: number;
}

interface Block {
  id: string | null;
  /** heading, paragraph, list_item, quote, footnote or table_row. */
  kind: string;
  level: number | null;
  text: string;
  page: number | null;
  region: [number, number, number, number] | null;
}

/** A run of blocks shown together: one source page (PDF) or a section. */
interface View {
  start: number;
  end: number;
  page: number | null;
}


/** Real pages for documents that have them, else groups of BLOCKS_PER_PAGE. */
function buildViews(blocks: Block[], byPage: boolean): View[] {
  const views: View[] = [];
  if (byPage && blocks.length && blocks.every((block) => block.page)) {
    blocks.forEach((block, index) => {
      const last = views[views.length - 1];
      if (last && last.page === block.page) last.end = index + 1;
      else views.push({ start: index, end: index + 1, page: block.page });
    });
    return views;
  }
  for (let start = 0; start < Math.max(1, blocks.length); start += BLOCKS_PER_PAGE) {
    views.push({ start, end: Math.min(blocks.length, start + BLOCKS_PER_PAGE), page: null });
  }
  return views;
}

export function ReaderPanel({
  sourceName,
  sourceSha256,
  chunks = [],
  activeChunk = 0,
  onPlayFromChunk,
  jumpTarget = null,
  getPassageTime = NO_TIME,
  isPlaying = false,
  position = 0,
}: Props) {
  const [blocks, setBlocks] = useState<Block[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(0);
  const [fontScale, setFontScale] = useState(1);
  const [followAlong, setFollowAlong] = useState(true);
  const [engineWords, setEngineWords] = useState(() => savedWordSetting(WORDS_KEY, true));
  const [estimatedWords, setEstimatedWords] = useState(() => savedWordSetting(ESTIMATED_WORDS_KEY, false));
  const estimated = chunks.some((chunk) => chunk.wordTiming === "estimate");
  const highlightWords = estimated ? estimatedWords : engineWords;
  const activeRef = useRef<HTMLElement | null>(null);
  const citedRef = useRef<HTMLElement | null>(null);
  const targetRef = useRef<HTMLElement | null>(null);
  const [showOutline, setShowOutline] = useState(false);
  const [viewMode, setViewMode] = useState(savedView);
  const [pageZoom, setPageZoom] = useState(1);
  // A heading chosen in the outline, to scroll to.
  const [target, setTarget] = useState<{ block: number; key: number } | null>(null);
  const [pageLabel, setPageLabel] = useState<PageLabel>("section");
  // The jump being shown; cleared when the reader follows the player again.
  const [shownJump, setShownJump] = useState<JumpTarget | null>(null);

  const loadText = async () => {
    setLoading(true);
    setError("");
    try {
      let loaded: Block[] | null = null;
      // The block-level document carries structure, pages and the ids that
      // passages and citations point at; older runs may not have it.
      try {
        const document = await getReaderDocument();
        loaded = document.blocks.map((block) => ({
          id: block.id,
          kind: block.kind || "paragraph",
          level: block.kind === "heading" ? block.level ?? 1 : null,
          text: block.text,
          page: block.page ?? null,
          region: block.region ?? null,
        }));
        setPageLabel(document.pageLabel === "page" ? "page" : "section");
      } catch {
        loaded = null; // fall back to plain text without highlighting
      }
      if (!loaded) {
        const result = await getDocumentText();
        loaded = result.split(/\n\s*\n/).map((block) => block.trim()).filter(Boolean)
          .map((text) => ({ id: null, kind: "paragraph", level: null, text, page: null, region: null }));
      }
      if (!loaded.some((block) => block.text.trim())) throw new Error("No readable text was returned for this document.");
      setBlocks(loaded);
      setPage(0);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not load the extracted document text.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadText();
    // The backend exposes the text for the current desktop session.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sourceSha256]);

  const blockIndexById = useMemo(() => {
    const map = new Map<string, number>();
    blocks.forEach((block, index) => {
      if (block.id) map.set(block.id, index);
    });
    return map;
  }, [blocks]);

  // The first passage of each block, for "listen from here".
  const firstChunkByBlock = useMemo(() => {
    const map = new Map<number, number>();
    chunks.forEach((chunk, index) => {
      const blockIndex = chunk.source ? blockIndexById.get(chunk.source.blockId) : undefined;
      if (blockIndex !== undefined && !map.has(blockIndex)) map.set(blockIndex, index);
    });
    return map;
  }, [blockIndexById, chunks]);

  const activeSource = chunks[activeChunk]?.source ?? null;
  const activeWords = chunks[activeChunk]?.words;
  const hasWords = chunks.some((chunk) => (chunk.words?.length ?? 0) > 0);
  const activeBlock = activeSource ? blockIndexById.get(activeSource.blockId) ?? -1 : -1;
  const synced = firstChunkByBlock.size > 0;

  const views = useMemo(() => buildViews(blocks, pageLabel === "page"), [blocks, pageLabel]);
  const viewOf = useMemo(() => {
    const map = new Array<number>(blocks.length);
    views.forEach((view, index) => map.fill(index, view.start, view.end));
    return map;
  }, [blocks.length, views]);
  const pages = views.length;
  // The original page can be shown for documents with real pages and boxes (PDF).
  const canShowPages = pageLabel === "page" && blocks.some((block) => block.region);
  const showingPage = canShowPages && viewMode === "page";
  const chooseView = (mode: "text" | "page") => {
    setViewMode(mode);
    try {
      window.localStorage.setItem(VIEW_KEY, mode);
    } catch {
      // Not saved; the choice lasts until the reader closes.
    }
  };
  const view = views[Math.min(page, pages - 1)];
  const pageBlocks = blocks.slice(view.start, view.end);
  const byPage = view.page !== null;
  const lastPage = byPage ? views[pages - 1].page : null;

  const outline = useMemo(() => {
    const headings = blocks.flatMap((block, index) => (block.kind === "heading" ? [{ index, level: block.level ?? 1, label: headingLabel(block.text), page: block.page }] : []));
    const top = Math.min(...headings.map((heading) => heading.level));
    return headings.map((heading) => ({ ...heading, depth: heading.level - top }));
  }, [blocks]);
  // The section being read (following) or shown.
  const here = followAlong && activeBlock >= 0 ? activeBlock : view.start;
  let currentHeading = -1;
  for (const heading of outline) {
    if (heading.index <= here) currentHeading = heading.index;
    else break;
  }
  const needle = query.trim().toLocaleLowerCase();
  const matchCount = needle ? blocks.reduce((count, block) => count + (block.text.toLocaleLowerCase().includes(needle) ? 1 : 0), 0) : 0;

  useEffect(() => {
    if (!needle) return;
    const firstMatch = blocks.findIndex((block) => block.text.toLocaleLowerCase().includes(needle));
    if (firstMatch >= 0) {
      setFollowAlong(false);
      setPage(viewOf[firstMatch] ?? 0);
    }
  }, [blocks, needle, viewOf]);

  // Follow the spoken passage across pages.
  useEffect(() => {
    if (!followAlong || activeBlock < 0) return;
    setPage(viewOf[activeBlock] ?? 0);
  }, [activeBlock, followAlong, viewOf]);

  useEffect(() => {
    if (!followAlong || activeBlock < 0) return;
    const reduceMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    activeRef.current?.scrollIntoView?.({ block: "center", behavior: reduceMotion ? "auto" : "smooth" });
  }, [activeBlock, activeSource?.start, followAlong, page]);

  // Show a cited span: stop following the player and turn to its block.
  const jumpBlock = shownJump ? blockIndexById.get(shownJump.blockId) ?? -1 : -1;
  useEffect(() => {
    if (!jumpTarget) return;
    setShownJump(jumpTarget);
  }, [jumpTarget]);
  useEffect(() => {
    if (jumpBlock < 0) return;
    setFollowAlong(false);
    setPage(viewOf[jumpBlock] ?? 0);
  }, [jumpBlock, shownJump?.key, viewOf]);
  useEffect(() => {
    if (jumpBlock < 0) return;
    const reduceMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    citedRef.current?.scrollIntoView?.({ block: "center", behavior: reduceMotion ? "auto" : "smooth" });
  }, [jumpBlock, page, shownJump?.key]);

  // The passage that speaks the cited span, for "Listen from here".
  const jumpChunk = shownJump
    ? chunks.findIndex((chunk) => chunk.source?.blockId === shownJump.blockId
      && chunk.source.start <= shownJump.start && shownJump.start < chunk.source.end)
    : -1;

  const turnPage = (next: number) => {
    setFollowAlong(false);
    setPage(Math.min(pages - 1, Math.max(0, next)));
  };

  /** Show a block (a heading from the outline) without changing playback. */
  const goToBlock = (index: number) => {
    setShownJump(null);
    setFollowAlong(false);
    setPage(viewOf[index] ?? 0);
    setTarget((previous) => ({ block: index, key: (previous?.key ?? 0) + 1 }));
  };

  useEffect(() => {
    if (!target) return;
    const reduceMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    targetRef.current?.scrollIntoView?.({ block: "start", behavior: reduceMotion ? "auto" : "smooth" });
    targetRef.current?.focus({ preventScroll: true });
  }, [target, page]);

  // Alt+↓ / Alt+↑: the next or previous heading.
  const stepHeading = useRef<(direction: 1 | -1) => void>(() => {});
  useEffect(() => {
    stepHeading.current = (direction) => {
      const from = target && viewOf[target.block] === page ? target.block : here;
      const next = direction > 0
        ? outline.find((heading) => heading.index > from)
        : [...outline].reverse().find((heading) => heading.index < from);
      if (next) goToBlock(next.index);
    };
  });
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (!event.altKey || event.ctrlKey || event.metaKey || (event.key !== "ArrowDown" && event.key !== "ArrowUp")) return;
      const field = event.target instanceof HTMLElement && /^(INPUT|TEXTAREA|SELECT)$/.test(event.target.tagName);
      if (field) return;
      event.preventDefault();
      stepHeading.current(event.key === "ArrowDown" ? 1 : -1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <section className="reader-panel" aria-labelledby="reader-title">
      <header className="reader-header">
        <div className="reader-heading-copy">
          <h2 id="reader-title" title={sourceName}>{sourceName}</h2>
          <p>
            {showingPage
              ? "The original page, drawn on this device · the passage being read is outlined"
              : synced
                ? "Locally extracted text · the passage being read is highlighted"
                : "Locally extracted text · prepare speech again to highlight along with the audio"}
          </p>
        </div>
        <div className="reader-tools" aria-label="Reading controls">
          {canShowPages && (
            <div className="reader-view-switch" role="group" aria-label="Show">
              <button type="button" aria-pressed={!showingPage} onClick={() => chooseView("text")}>Text</button>
              <button type="button" aria-pressed={showingPage} onClick={() => chooseView("page")}>Page</button>
            </div>
          )}
          {outline.length > 0 && (
            <button
              type="button"
              className={`button button-secondary reader-follow ${showOutline ? "is-on" : ""}`}
              aria-pressed={showOutline}
              aria-controls="reader-outline"
              title="Contents (Alt+↑ and Alt+↓ move between headings)"
              onClick={() => setShowOutline((value) => !value)}
            >
              <ListTree size={16} aria-hidden="true" />Contents
            </button>
          )}
          {synced && (
            <button
              type="button"
              className={`button button-secondary reader-follow ${followAlong ? "is-on" : ""}`}
              aria-pressed={followAlong}
              onClick={() => {
                setShownJump(null);
                setFollowAlong((value) => !value);
              }}
            >
              Follow along
            </button>
          )}
          {synced && hasWords && !showingPage && (
            <button
              type="button"
              className={`button button-secondary reader-follow ${highlightWords ? "is-on" : ""}`}
              aria-pressed={highlightWords}
              title={estimated ? "This voice does not report when each word is spoken; Sonara estimates it from word length and punctuation." : undefined}
              onClick={() => {
                const next = !highlightWords;
                (estimated ? setEstimatedWords : setEngineWords)(next);
                try {
                  window.localStorage.setItem(estimated ? ESTIMATED_WORDS_KEY : WORDS_KEY, next ? "on" : "off");
                } catch {
                  // Not saved; the choice lasts until the reader closes.
                }
              }}
            >
              Highlight words{estimated && <>{" "}<span className="reader-follow-note">estimated</span></>}
            </button>
          )}
          <label className="reader-search" aria-label="Search in document">
            <Search size={16} aria-hidden="true" />
            <input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Find in document" />
            {query && <span className="reader-match-count" aria-live="polite">{matchCount}</span>}
          </label>
          {showingPage ? (
            <div className="reader-type-controls" aria-label="Page zoom">
              <button type="button" onClick={() => setPageZoom((value) => Math.max(0.6, Number((value - 0.2).toFixed(1))))} aria-label="Zoom out" disabled={pageZoom <= 0.6}><ZoomOut size={16} aria-hidden="true" /></button>
              <button type="button" onClick={() => setPageZoom((value) => Math.min(2, Number((value + 0.2).toFixed(1))))} aria-label="Zoom in" disabled={pageZoom >= 2}><ZoomIn size={16} aria-hidden="true" /></button>
            </div>
          ) : (
            <div className="reader-type-controls" aria-label="Text size">
              <button type="button" onClick={() => setFontScale((value) => Math.max(0.9, Number((value - 0.1).toFixed(1))))} aria-label="Decrease text size" disabled={fontScale <= 0.9}><AArrowDown size={16} aria-hidden="true" /></button>
              <button type="button" onClick={() => setFontScale((value) => Math.min(1.4, Number((value + 0.1).toFixed(1))))} aria-label="Increase text size" disabled={fontScale >= 1.4}><AArrowUp size={16} aria-hidden="true" /></button>
            </div>
          )}
        </div>
      </header>

      {loading ? (
        <div className="reader-state" role="status"><span className="reader-loader" />Loading extracted text…</div>
      ) : error ? (
        <div className="reader-state reader-error" role="alert"><p>{error}</p><button className="button button-secondary" type="button" onClick={() => void loadText()}>Try again</button></div>
      ) : (
        <>
          {query && matchCount === 0 && <p className="reader-search-empty" role="status">No matches in this document.</p>}
          {shownJump && (
            <div className="reader-cited-bar" role="status">
              <span>
                {jumpBlock < 0
                  ? "The cited passage is not in this document's extracted text."
                  : `Showing the cited passage${blocks[jumpBlock]?.page ? ` · ${pageLabel} ${blocks[jumpBlock].page}` : ""}`}
              </span>
              {jumpChunk >= 0 && onPlayFromChunk && (
                <button
                  type="button"
                  className="button button-secondary"
                  onClick={() => {
                    setShownJump(null);
                    setFollowAlong(true);
                    onPlayFromChunk(jumpChunk);
                  }}
                ><Play size={16} fill="currentColor" aria-hidden="true" />Listen from here</button>
              )}
              <button type="button" className="text-button" onClick={() => setShownJump(null)}>Dismiss</button>
            </div>
          )}
          <div className={`reader-body ${showOutline && outline.length ? "has-outline" : ""}`}>
          {showOutline && outline.length > 0 && (
            <nav id="reader-outline" className="reader-outline" aria-label="Contents">
              <ol>
                {outline.map((heading) => (
                  <li key={heading.index} style={{ "--outline-depth": Math.min(heading.depth, 4) } as React.CSSProperties}>
                    <button
                      type="button"
                      aria-current={heading.index === currentHeading ? "location" : undefined}
                      onClick={() => goToBlock(heading.index)}
                    >
                      <span className="reader-outline-label">{heading.label}</span>
                      {pageLabel === "page" && heading.page && <span className="reader-outline-page">{heading.page}</span>}
                    </button>
                  </li>
                ))}
              </ol>
            </nav>
          )}
          {showingPage && view.page !== null ? (
            <PdfPage
              page={view.page}
              regions={pageBlocks.flatMap((block, index) => (block.region
                ? [{ index: view.start + index, text: block.text, region: block.region, firstChunk: firstChunkByBlock.get(view.start + index) }]
                : []))}
              speaking={activeSource ? activeBlock : -1}
              cited={shownJump ? jumpBlock : -1}
              matches={new Set(needle ? pageBlocks.flatMap((block, index) => (block.text.toLocaleLowerCase().includes(needle) ? [view.start + index] : [])) : [])}
              zoom={pageZoom}
              follow={followAlong}
              onPlayFrom={onPlayFromChunk ? (chunk) => { setFollowAlong(true); onPlayFromChunk(chunk); } : undefined}
              onShowText={() => chooseView("text")}
            />
          ) : (
          <article className="reader-content" style={{ "--reader-scale": fontScale } as React.CSSProperties} aria-label="Extracted document text">
            {byPage && <p className="reader-page-marker" aria-hidden="true">Page {view.page}</p>}
            {pageBlocks.map((block, index) => {
              const blockIndex = view.start + index;
              const matched = needle && block.text.toLocaleLowerCase().includes(needle);
              const speaking = blockIndex === activeBlock && activeSource;
              const cited = blockIndex === jumpBlock && shownJump;
              const firstChunk = firstChunkByBlock.get(blockIndex);
              const targeted = target?.block === blockIndex;
              // DOCX and EPUB list items carry no marker of their own; Markdown keeps "- ".
              const bullet = block.kind === "list_item" && !LIST_MARKER.test(block.text);
              const className = ["reader-paragraph", `is-${block.kind.replace("_", "-")}`, bullet ? "has-bullet" : "", matched ? "is-search-match" : "", speaking ? "is-speaking" : "", cited ? "is-cited" : ""].filter(Boolean).join(" ");
              let content: React.ReactNode = block.text;
              const marker = block.kind === "heading" ? MARKDOWN_HEADING.exec(block.text)?.[1] : undefined;
              if (marker) {
                content = <><span className="reader-markup" aria-hidden="true">{marker}</span>{block.text.slice(marker.length)}</>;
              } else if (block.kind === "table_row") {
                content = block.text.split(" | ").map((cell, cellIndex) => <span className="reader-cell" key={cellIndex}>{cell}</span>);
              }
              if (cited) {
                const [before, quoted, after] = splitAtCodePoints(block.text, shownJump.start, shownJump.end);
                content = <>{before}<mark className="reader-cited">{quoted}</mark>{after}</>;
              } else if (speaking) {
                content = (
                  <SpokenPassage
                    text={block.text}
                    start={activeSource.start}
                    end={activeSource.end}
                    words={highlightWords && activeWords ? activeWords : EMPTY_WORDS}
                    getTime={getPassageTime}
                    playing={isPlaying}
                    position={position}
                  />
                );
              }
              // Page markers inside a view, for documents with pages that are
              // shown in sections (a PDF with blocks that lack a page).
              const previousPage = blockIndex > view.start ? blocks[blockIndex - 1].page : null;
              const pageMarker = !byPage && pageLabel === "page" && block.page && block.page !== previousPage
                ? <p className="reader-page-marker" key={`page-${block.page}-${blockIndex}`} aria-hidden="true">Page {block.page}</p>
                : null;
              const Tag = block.kind === "heading"
                ? (`h${Math.min(6, (block.level ?? 1) + 2)}` as "h3")
                : block.kind === "quote" ? "blockquote" : "p";
              return [pageMarker,
                <Tag
                  className={className}
                  key={block.id ?? `${blockIndex}-${block.text.slice(0, 24)}`}
                  ref={(element: HTMLElement | null) => {
                    if (cited) citedRef.current = element;
                    else if (speaking) activeRef.current = element;
                    else if (targeted) targetRef.current = element;
                  }}
                  tabIndex={targeted ? -1 : undefined}
                >
                  {firstChunk !== undefined && onPlayFromChunk && (
                    <button
                      type="button"
                      className="reader-play-from"
                      aria-label={`Listen from paragraph ${blockIndex + 1}`}
                      title="Listen from here"
                      onClick={() => {
                        setFollowAlong(true);
                        onPlayFromChunk(firstChunk);
                      }}
                    ><Play size={16} fill="currentColor" aria-hidden="true" /></button>
                  )}
                  {content}
                </Tag>,
              ];
            })}
          </article>
          )}
          </div>
          <footer className="reader-footer">
            <span>{blocks.length.toLocaleString()} paragraphs</span>
            <nav className="reader-pagination" aria-label="Document pages">
              <button className="button button-secondary" type="button" onClick={() => turnPage(page - 1)} disabled={page === 0}>Previous</button>
              {byPage ? (
                <label className="reader-page-jump">
                  Page
                  <input
                    key={view.page}
                    type="number"
                    min={1}
                    max={lastPage ?? 1}
                    defaultValue={view.page ?? 1}
                    aria-label="Go to page"
                    onKeyDown={(event) => {
                      if (event.key !== "Enter") return;
                      const wanted = Number(event.currentTarget.value);
                      // The view holding that page, or the nearest one after it.
                      const index = views.findIndex((candidate) => (candidate.page ?? 0) >= wanted);
                      turnPage(index < 0 ? pages - 1 : index);
                    }}
                  />
                  of {lastPage}
                </label>
              ) : (
                <span>Section {page + 1} of {pages}</span>
              )}
              <button className="button button-secondary" type="button" onClick={() => turnPage(page + 1)} disabled={page >= pages - 1}>Next</button>
            </nav>
          </footer>
        </>
      )}
    </section>
  );
}
