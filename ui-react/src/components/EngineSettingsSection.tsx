import { type FC, useEffect, useState } from "react";
import { type EngineControl, type EngineSettingValues, type SpeechEngine, engineControls } from "../lib/tauri";

interface Props {
  engine: SpeechEngine;
  voice: string;
  values: EngineSettingValues;
  onChange: (name: string, value: number | string | null) => void;
}

const formatNumber = (value: number) => (Math.round(value * 100) / 100).toString();

/**
 * Settings that belong to one engine, listed as the engine reports them for
 * the selected voice. Piper and Kokoro controls mean different things, so
 * each engine keeps its own values; an unchanged control uses the voice's
 * own value and sends nothing.
 */
export const EngineSettingsSection: FC<Props> = ({ engine, voice, values, onChange }) => {
  const [controls, setControls] = useState<EngineControl[]>([]);
  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;
    engineControls(engine, voice)
      .then((result) => {
        if (cancelled) return;
        setControls(result.controls);
        setError("");
      })
      .catch((reason) => {
        if (!cancelled) {
          setControls([]);
          setError(String(reason));
        }
      });
    return () => {
      cancelled = true;
    };
  }, [engine, voice]);

  const changed = controls.filter((control) => values[control.name] !== undefined);

  return (
    <div className="settings-section">
      <div className="settings-section-head">
        <h3 className="settings-section-title">{engine === "kokoro" ? "Kokoro settings" : "Piper settings"}</h3>
        {changed.length > 0 && (
          <button type="button" className="text-button" onClick={() => changed.forEach((control) => onChange(control.name, null))}>
            Reset to voice defaults
          </button>
        )}
      </div>
      <p className="settings-section-desc">
        These apply only to {engine === "kokoro" ? "Kokoro" : "Piper"} and take effect the next time you prepare speech. The defaults come from the voice; changing them is an experiment, so compare with the defaults before keeping a change.
      </p>
      {error && <p className="settings-section-desc" role="alert">{error}</p>}
      {controls.map((control) => {
        const id = `engine-control-${control.name}`;
        const current = values[control.name] ?? control.default;
        if (control.kind === "choice") {
          return (
            <div className="llm-field" key={control.name}>
              <label htmlFor={id} className="llm-label">{control.label}</label>
              <select
                id={id}
                className="llm-input"
                value={String(current ?? "")}
                onChange={(event) => onChange(control.name, event.target.value === control.default ? null : event.target.value)}
              >
                {control.choices.map((choice) => (
                  <option key={choice} value={choice}>{choice}{choice === control.default ? " (default)" : ""}</option>
                ))}
              </select>
              {control.description && <span className="llm-toggle-sub">{control.description}</span>}
            </div>
          );
        }
        const value = typeof current === "number" ? current : Number(current ?? 0);
        return (
          <div className="llm-field" key={control.name}>
            <label htmlFor={id} className="llm-label">
              {control.label}: {formatNumber(value)}
              {values[control.name] === undefined ? " (voice default)" : ""}
            </label>
            <input
              id={id}
              type="range"
              min={control.minimum ?? 0}
              max={control.maximum ?? 1}
              step={0.01}
              value={value}
              onChange={(event) => {
                const next = Number(event.target.value);
                onChange(control.name, typeof control.default === "number" && Math.abs(next - control.default) < 0.005 ? null : next);
              }}
            />
            {control.description && <span className="llm-toggle-sub">{control.description}</span>}
          </div>
        );
      })}
    </div>
  );
};
