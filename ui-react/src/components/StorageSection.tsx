import { useEffect, useState } from "react";
import { formatBytes } from "../lib/format";
import { type CacheKind, type DirUsage, type StorageUsage, clearCache, storageUsage } from "../lib/tauri";

const describe = (usage: DirUsage) =>
  usage.files
    ? `${formatBytes(usage.bytes)} · ${usage.files.toLocaleString()} ${usage.files === 1 ? "file" : "files"}`
    : "Empty";

interface Row {
  key: CacheKind | null;
  label: string;
  hint: string;
  usage: (all: StorageUsage) => DirUsage;
  /** Shown only when it holds something. */
  optional?: boolean;
}

const ROWS: Row[] = [
  {
    key: "audio",
    label: "Audio cache",
    hint: "Synthesized passages, reused when a document is prepared again.",
    usage: (all) => all.audioCache,
  },
  {
    key: "embeddings",
    label: "Assistant embeddings",
    hint: "Search vectors from a local embedding server; rebuilt on the next question.",
    usage: (all) => all.embeddingCache,
  },
  {
    key: "legacy-embeddings",
    label: "Old assistant embeddings",
    hint: "Left in ~/.cache/sonara by Sonara 1.x. The desktop app no longer uses them; the command-line tool still can.",
    usage: (all) => all.legacyEmbeddings,
    optional: true,
  },
  {
    key: null,
    label: "Current session",
    hint: "The document you are listening to. Replaced when you prepare another.",
    usage: (all) => all.sessions,
  },
];

const shortSha = (sha: string) => `${sha.slice(0, 8)}…`;

/** Sizes of Sonara's local data, with controls to clear the caches. */
export function StorageSection() {
  const [usage, setUsage] = useState<StorageUsage | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    storageUsage()
      .then((next) => { if (active) setUsage(next); })
      .catch((cause) => { if (active) setError(cause instanceof Error ? cause.message : String(cause)); });
    return () => { active = false; };
  }, []);

  const clear = async (kind: CacheKind, document?: string) => {
    setBusy(document ? `${kind}:${document}` : kind);
    setError("");
    try {
      setUsage(await clearCache(kind, document));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(null);
    }
  };

  const rows = ROWS.filter((row) => !row.optional || (usage && row.usage(usage).files > 0));
  return (
    <div className="settings-section">
      <h3 className="settings-section-title">Storage</h3>
      <p className="settings-section-desc">Everything here stays on this device. Clearing a cache does not affect the session you have open.</p>
      <dl className="storage-list">
        {rows.map((row) => (
          <div className="storage-row" key={row.label}>
            <dt>
              <span className="storage-label">{row.label}</span>
              <span className="llm-hint">{row.hint}</span>
            </dt>
            <dd>
              <span className="storage-size mono">{usage ? describe(row.usage(usage)) : "…"}</span>
              {row.key && (
                <button
                  type="button"
                  className="button button-secondary"
                  disabled={!usage || busy !== null || row.usage(usage).files === 0}
                  onClick={() => void clear(row.key!)}
                  aria-label={`Clear ${row.label.toLowerCase()}`}
                >
                  {busy === row.key ? "Clearing…" : "Clear"}
                </button>
              )}
            </dd>
            {row.key === "embeddings" && usage && usage.embeddingDocuments.length > 1 && (
              <ul className="storage-documents" aria-label="Assistant embeddings by document">
                {usage.embeddingDocuments.map((doc) => {
                  const id = doc.sha256 ?? "unassigned";
                  const label = doc.sha256 ? doc.name ?? `Document ${shortSha(doc.sha256)}` : "Not linked to a document";
                  return (
                    <li key={id}>
                      <span className="storage-document-name" title={doc.sha256 ?? undefined}>{label}</span>
                      <span className="storage-size mono">{describe(doc)}</span>
                      <button
                        type="button"
                        className="text-button"
                        disabled={busy !== null}
                        onClick={() => void clear("embeddings", id)}
                        aria-label={`Clear embeddings for ${label}`}
                      >{busy === `embeddings:${id}` ? "Clearing…" : "Clear"}</button>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        ))}
      </dl>
      {error && <p className="llm-hint api-key-error" role="alert">{error}</p>}
    </div>
  );
}
