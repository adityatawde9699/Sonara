import { type FC, useEffect, useState } from "react";
import { type PronunciationEntry, getPronunciations, savePronunciations } from "../lib/tauri";

const newId = () => `w${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;

/**
 * The user's pronunciation dictionary: names and unusual words, and how to
 * say them. Entries change only the spoken text; the narration preview
 * shows where each one applies. Saved to the app's data folder.
 */
export const PronunciationSection: FC = () => {
  const [entries, setEntries] = useState<PronunciationEntry[]>([]);
  const [saved, setSaved] = useState<PronunciationEntry[]>([]);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let cancelled = false;
    getPronunciations()
      .then((loaded) => {
        if (cancelled) return;
        setEntries(loaded);
        setSaved(loaded);
      })
      .catch((reason) => {
        if (!cancelled) setError(String(reason));
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const dirty = JSON.stringify(entries) !== JSON.stringify(saved);

  const update = (index: number, change: Partial<PronunciationEntry>) => {
    setMessage("");
    setEntries((current) => current.map((entry, position) => (position === index ? { ...entry, ...change } : entry)));
  };

  const save = async () => {
    setSaving(true);
    setError("");
    setMessage("");
    try {
      // Rows left completely empty are dropped rather than refused.
      const kept = entries.filter((entry) => entry.source.trim() || entry.spoken.trim());
      const result = await savePronunciations(kept);
      setEntries(result);
      setSaved(result);
      setMessage(result.length ? "Saved. It applies the next time you prepare speech." : "Dictionary cleared.");
    } catch (reason) {
      setError(String(reason));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="settings-section">
      <div className="settings-section-head">
        <h3 className="settings-section-title">Pronunciation</h3>
      </div>
      <p className="settings-section-desc">
        Teach the voice names and unusual words. Write how a word should sound, for example “Siobhan” as “shiv-AWN”. Language is optional: “en” for every English voice, “en_GB” for one, empty for all. Your documents stay unchanged; the narration preview shows each word it replaces.
      </p>
      {entries.length > 0 && (
        <table className="pronunciation-table">
          <thead>
            <tr>
              <th scope="col">Word</th>
              <th scope="col">Say it as</th>
              <th scope="col">Language</th>
              <th scope="col"><span className="visually-hidden">Remove</span></th>
            </tr>
          </thead>
          <tbody>
            {entries.map((entry, index) => (
              <tr key={entry.id}>
                <td>
                  <input className="llm-input" aria-label={`Word ${index + 1}`} value={entry.source} maxLength={200}
                    onChange={(event) => update(index, { source: event.target.value })} />
                </td>
                <td>
                  <input className="llm-input" aria-label={`Pronunciation ${index + 1}`} value={entry.spoken} maxLength={200}
                    onChange={(event) => update(index, { spoken: event.target.value })} />
                </td>
                <td>
                  <input className="llm-input pronunciation-language" aria-label={`Language ${index + 1}`} value={entry.language}
                    placeholder="any" maxLength={5} onChange={(event) => update(index, { language: event.target.value })} />
                </td>
                <td>
                  <button type="button" className="text-button" aria-label={`Remove ${entry.source || "entry"}`}
                    onClick={() => {
                      setMessage("");
                      setEntries((current) => current.filter((_, position) => position !== index));
                    }}>
                    Remove
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <div className="pronunciation-actions">
        <button type="button" className="button button-secondary"
          onClick={() => {
            setMessage("");
            setEntries((current) => [...current, { id: newId(), source: "", spoken: "", language: "", case_sensitive: false }]);
          }}>
          Add a word
        </button>
        <button type="button" className="button button-primary" disabled={!dirty || saving} onClick={() => void save()}>
          {saving ? "Saving…" : "Save dictionary"}
        </button>
      </div>
      {error && <p className="settings-section-desc" role="alert">{error}</p>}
      {message && <p className="settings-section-desc" role="status">{message}</p>}
    </div>
  );
};
