import { useCallback, useEffect, useState } from "react";
import { formatBytes } from "../lib/format";
import { type MemoryRole, type MemoryUsage, memoryUsage } from "../lib/tauri";

const ROLES: Record<MemoryRole, { label: string; hint: string }> = {
  app: { label: "Sonara", hint: "The app itself, its audio server and page cache." },
  window: { label: "Window", hint: "The web view that draws Sonara." },
  speech: { label: "Speech preparation", hint: "Reads the document and plans passages; Kokoro runs here too." },
  voice: { label: "Piper voice", hint: "The loaded voice model, while speech is being prepared." },
  assistant: { label: "Assistant", hint: "Includes an embedded GGUF model while it is loaded." },
  "llama-server": { label: "llama-server", hint: "The local model server Sonara started." },
  other: { label: "Other helpers", hint: "Programs Sonara started for this session." },
};

const ORDER = Object.keys(ROLES) as MemoryRole[];

/** What Sonara's processes hold in memory now, read when asked. */
export function MemorySection() {
  const [usage, setUsage] = useState<MemoryUsage | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(() => {
    memoryUsage()
      .then((next) => {
        setUsage(next);
        setError("");
      })
      .catch((cause) => setError(cause instanceof Error ? cause.message : String(cause)));
  }, []);

  useEffect(load, [load]);

  const roles = usage ? [...usage.roles].sort((a, b) => ORDER.indexOf(a.role) - ORDER.indexOf(b.role)) : [];
  const total = roles.reduce((sum, role) => sum + role.bytes, 0);
  return (
    <div className="settings-section">
      <div className="settings-section-head">
        <h3 className="settings-section-title">Memory</h3>
        <button type="button" className="text-button" onClick={load}>Refresh</button>
      </div>
      <p className="settings-section-desc">
        Resident memory of Sonara and the programs it started. While speech is being prepared, Sonara does not load a
        local language model that would not fit in the memory that is free.
      </p>
      {usage && roles.length === 0 && <p className="llm-hint">Memory use is not available on this system.</p>}
      {roles.length > 0 && (
        <dl className="storage-list" aria-label="Memory in use">
          {roles.map((entry) => (
            <div className="storage-row" key={entry.role}>
              <dt>
                <span className="storage-label">{ROLES[entry.role].label}</span>
                <span className="llm-hint">{ROLES[entry.role].hint}</span>
              </dt>
              <dd><span className="storage-size mono">{formatBytes(entry.bytes)}</span></dd>
            </div>
          ))}
          <div className="storage-row">
            <dt><span className="storage-label">In all</span></dt>
            <dd><span className="storage-size mono">{formatBytes(total)}</span></dd>
          </div>
        </dl>
      )}
      {usage?.availableBytes != null && (
        <p className="llm-hint">
          Free on this system: {formatBytes(usage.availableBytes)}
          {usage.totalBytes != null && ` of ${formatBytes(usage.totalBytes)}`}
        </p>
      )}
      {error && <p className="llm-hint api-key-error" role="alert">{error}</p>}
    </div>
  );
}
