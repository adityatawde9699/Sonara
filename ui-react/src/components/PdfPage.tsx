import { useEffect, useRef, useState } from "react";
import { renderPdfPage } from "../lib/tauri";

export interface PageRegion {
  index: number;
  text: string;
  region: [number, number, number, number];
  firstChunk?: number;
}

interface Props {
  page: number;
  regions: PageRegion[];
  /** Blocks to mark, by index. */
  speaking: number;
  cited: number;
  matches: Set<number>;
  /** Width relative to the reading column. */
  zoom: number;
  follow: boolean;
  onPlayFrom?: (chunk: number) => void;
  onShowText: () => void;
}

/** Pixel widths are rounded up to steps, so small resizes reuse a drawn page. */
const STEP = 200;

/**
 * A page of the original PDF, drawn by Poppler on this device, with the
 * passage being read outlined. Blocks that start a passage can be clicked
 * to listen from there.
 */
export function PdfPage({ page, regions, speaking, cited, matches, zoom, follow, onPlayFrom, onShowText }: Props) {
  const frameRef = useRef<HTMLDivElement | null>(null);
  const speakingRef = useRef<HTMLElement | null>(null);
  const [columnWidth, setColumnWidth] = useState(0);
  const [image, setImage] = useState<{ page: number; width: number; url: string } | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    const frame = frameRef.current;
    if (!frame) return;
    const measure = () => setColumnWidth(frame.clientWidth);
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(frame);
    return () => observer.disconnect();
  }, []);

  const scale = typeof window === "undefined" ? 1 : window.devicePixelRatio || 1;
  const pixels = Math.min(2400, Math.max(320, Math.ceil(((columnWidth || 800) * zoom * scale) / STEP) * STEP));

  useEffect(() => {
    let cancelled = false;
    let url = "";
    renderPdfPage(page, pixels)
      .then((bytes) => {
        if (cancelled) return;
        url = URL.createObjectURL(new Blob([bytes], { type: "image/png" }));
        setImage({ page, width: pixels, url });
        setError("");
      })
      .catch((cause: unknown) => {
        if (!cancelled) setError(cause instanceof Error ? cause.message : String(cause));
      });
    return () => {
      cancelled = true;
      if (url) URL.revokeObjectURL(url);
    };
  }, [page, pixels]);

  useEffect(() => {
    if (!follow || speaking < 0) return;
    const reduceMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    speakingRef.current?.scrollIntoView?.({ block: "center", behavior: reduceMotion ? "auto" : "smooth" });
  }, [follow, speaking, image?.url]);

  const shown = image?.page === page ? image : null;

  return (
    <div className="pdf-page-frame" ref={frameRef}>
      {error ? (
        <div className="reader-state reader-error" role="alert">
          <p>{error}</p>
          <button type="button" className="button button-secondary" onClick={onShowText}>Show the text instead</button>
        </div>
      ) : (
        <div className="pdf-page" style={{ width: `${zoom * 100}%` }} aria-busy={!shown}>
          {shown ? (
            <img src={shown.url} alt={`Page ${page} of the original PDF`} draggable={false} />
          ) : (
            <div className="pdf-page-loading" role="status"><span className="reader-loader" />Drawing page {page}…</div>
          )}
          {shown && regions.map(({ index, text, region, firstChunk }) => {
            const [left, top, right, bottom] = region;
            const className = ["pdf-region", index === speaking ? "is-speaking" : "", index === cited ? "is-cited" : "", matches.has(index) ? "is-search-match" : ""].filter(Boolean).join(" ");
            const style = { left: `${left * 100}%`, top: `${top * 100}%`, width: `${(right - left) * 100}%`, height: `${(bottom - top) * 100}%` };
            const ref = index === speaking ? (element: HTMLElement | null) => { speakingRef.current = element; } : undefined;
            if (firstChunk !== undefined && onPlayFrom) {
              const excerpt = text.length > 60 ? `${text.slice(0, 57)}…` : text;
              return (
                <button
                  key={index}
                  type="button"
                  ref={ref}
                  className={className}
                  style={style}
                  aria-label={`Listen from “${excerpt}”`}
                  title="Listen from here"
                  onClick={() => onPlayFrom(firstChunk)}
                />
              );
            }
            return <span key={index} ref={ref} className={className} style={style} aria-hidden="true" />;
          })}
        </div>
      )}
    </div>
  );
}
