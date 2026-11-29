import { type KeyboardEvent, useEffect, useState } from "react";
import { acceleratorFromEvent, formatAccelerator } from "../lib/accelerators";
import {
  type DesktopAction,
  type DesktopSettings,
  type DesktopStatus,
  SHORTCUT_ACTIONS,
  SHORTCUT_LABELS,
  desktopSetAutostart,
  desktopSettings,
  desktopUpdateSettings,
  onDesktopEvent,
} from "../lib/tauri";

/** Settings → Desktop: the tray, launch at login, notifications and OS-wide shortcuts. */
export function DesktopSection() {
  const [status, setStatus] = useState<DesktopStatus | null>(null);
  const [error, setError] = useState("");
  const [recording, setRecording] = useState<DesktopAction | null>(null);

  useEffect(() => {
    let active = true;
    const refresh = () => desktopSettings()
      .then((next) => { if (active) setStatus(next); })
      .catch((cause) => { if (active) setError(String(cause)); });
    void refresh();
    // On Wayland the desktop answers later, after its own dialog.
    let unlisten: (() => void) | null = null;
    onDesktopEvent<null>("shortcut-status", () => void refresh())
      .then((stop) => { if (active) unlisten = stop; else stop(); })
      .catch(() => undefined);
    return () => { active = false; unlisten?.(); };
  }, []);

  if (!status) {
    return (
      <div className="settings-section">
        <h3 className="settings-section-title">Desktop</h3>
        {error ? <p className="llm-hint api-key-error" role="alert">{error}</p> : <p className="settings-section-desc">Loading…</p>}
      </div>
    );
  }

  const { settings } = status;
  const update = async (patch: Partial<DesktopSettings>) => {
    setError("");
    try {
      setStatus(await desktopUpdateSettings({ ...settings, ...patch }));
    } catch (cause) {
      setError(String(cause));
    }
  };
  const setShortcut = (action: DesktopAction, accelerator: string) =>
    update({ shortcuts: { ...settings.shortcuts, [action]: accelerator } });
  const setAutostart = async (enabled: boolean) => {
    setError("");
    try {
      setStatus(await desktopSetAutostart(enabled));
    } catch (cause) {
      setError(String(cause));
    }
  };

  const record = (action: DesktopAction) => (event: KeyboardEvent<HTMLButtonElement>) => {
    if (recording !== action) return;
    if (event.key === "Escape" || event.key === "Tab") {
      // Escape stops recording without closing Settings.
      if (event.key === "Escape") event.stopPropagation();
      setRecording(null);
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    const accelerator = acceleratorFromEvent(event);
    if (!accelerator) return;
    setRecording(null);
    void setShortcut(action, accelerator);
  };

  const portal = status.shortcutBackend === "portal";
  const byAction = new Map(status.shortcuts.map((shortcut) => [shortcut.action, shortcut]));

  return (
    <div className="settings-section" aria-labelledby="desktop-settings-title">
      <h3 className="settings-section-title" id="desktop-settings-title">Desktop</h3>

      <label className="llm-toggle-label">
        <input type="checkbox" className="llm-checkbox" checked={settings.closeToTray} disabled={!status.trayAvailable} onChange={(event) => void update({ closeToTray: event.target.checked })} />
        <span className="llm-toggle-text"><strong>Keep running in the tray when the window is closed</strong><span className="llm-toggle-sub">{status.trayAvailable ? "Reading continues; quit from the tray icon." : "This desktop has no system tray, so closing the window quits Sonara."}</span></span>
      </label>

      <label className="llm-toggle-label">
        <input type="checkbox" className="llm-checkbox" checked={status.autostart === true} disabled={status.autostart === null} onChange={(event) => void setAutostart(event.target.checked)} />
        <span className="llm-toggle-text"><strong>Open Sonara when you log in</strong><span className="llm-toggle-sub">{status.autostartError ?? "Your last document is restored, paused."}</span></span>
      </label>

      <label className="llm-toggle-label">
        <input type="checkbox" className="llm-checkbox" checked={settings.startHiddenAtLogin} disabled={status.autostart !== true || !status.trayAvailable} onChange={(event) => void update({ startHiddenAtLogin: event.target.checked })} />
        <span className="llm-toggle-text"><strong>Start in the tray at login</strong><span className="llm-toggle-sub">The window stays closed until you open it from the tray.</span></span>
      </label>

      <label className="llm-toggle-label">
        <input type="checkbox" className="llm-checkbox" checked={settings.notifications} onChange={(event) => void update({ notifications: event.target.checked })} />
        <span className="llm-toggle-text"><strong>Notify me when long tasks finish</strong><span className="llm-toggle-sub">Speech ready, a model downloaded, or a document read to the end, and only while Sonara is in the background.</span></span>
      </label>

      <label className="llm-toggle-label">
        <input type="checkbox" className="llm-checkbox" checked={settings.globalShortcuts} onChange={(event) => void update({ globalShortcuts: event.target.checked })} />
        <span className="llm-toggle-text"><strong>Shortcuts that work in other apps</strong><span className="llm-toggle-sub">{portal
          ? "Your desktop asks you to confirm these and may choose other keys. Change them later in your desktop's keyboard settings."
          : "They take these keys away from every other app while Sonara runs."}</span></span>
      </label>

      {settings.globalShortcuts && (
        <ul className="desktop-shortcuts" aria-label="Shortcuts that work in other apps">
          {SHORTCUT_ACTIONS.map((action) => {
            const shortcut = byAction.get(action);
            const accelerator = settings.shortcuts[action] ?? "";
            const description = SHORTCUT_LABELS[action];
            // On Wayland, show the keys the desktop bound, in its own words.
            const shown = portal && shortcut?.registered ? shortcut.accelerator : formatAccelerator(accelerator);
            return (
              <li key={action} className="desktop-shortcut">
                <span className="desktop-shortcut-name">{description}</span>
                <button
                  type="button"
                  className={`shortcut-recorder mono ${recording === action ? "is-recording" : ""}`}
                  aria-label={`Shortcut for ${description}: ${shown}. Press to change.`}
                  onClick={() => setRecording(recording === action ? null : action)}
                  onKeyDown={record(action)}
                  onBlur={() => setRecording((current) => (current === action ? null : current))}
                >
                  {recording === action ? "Press keys…" : shown}
                </button>
                <button type="button" className="text-button" disabled={!accelerator} onClick={() => void setShortcut(action, "")} aria-label={`Remove the shortcut for ${description}`}>Clear</button>
                <span className={`desktop-shortcut-state ${shortcut?.registered ? "is-active" : shortcut?.error ? "is-problem" : ""}`} role="status">
                  {shortcut?.registered ? "Active" : shortcut?.error ?? (accelerator ? "" : "Off")}
                </span>
              </li>
            );
          })}
        </ul>
      )}

      {error && <p className="llm-hint api-key-error" role="alert">{error}</p>}
    </div>
  );
}
