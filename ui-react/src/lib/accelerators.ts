import type { KeyboardEvent } from "react";

const isMac = typeof navigator !== "undefined" && /Mac/i.test(navigator.platform || navigator.userAgent);

const MODIFIER_CODES = new Set(["ControlLeft", "ControlRight", "AltLeft", "AltRight", "ShiftLeft", "ShiftRight", "MetaLeft", "MetaRight", "OSLeft", "OSRight"]);

/** The accelerator for a key press, or null while only modifiers are held. */
export function acceleratorFromEvent(event: Pick<KeyboardEvent, "code" | "ctrlKey" | "altKey" | "shiftKey" | "metaKey">): string | null {
  if (!event.code || MODIFIER_CODES.has(event.code)) return null;
  const parts: string[] = [];
  if (event.ctrlKey) parts.push("Control");
  if (event.altKey) parts.push("Alt");
  if (event.shiftKey) parts.push("Shift");
  if (event.metaKey) parts.push("Super");
  parts.push(event.code);
  return parts.join("+");
}

/** "CommandOrControl+Alt+Period" → "Ctrl + Alt + ." (⌘ on a Mac). */
export function formatAccelerator(accelerator: string): string {
  if (!accelerator) return "Not set";
  const names: Record<string, string> = {
    commandorcontrol: isMac ? "⌘" : "Ctrl",
    cmdorctrl: isMac ? "⌘" : "Ctrl",
    control: "Ctrl",
    ctrl: "Ctrl",
    alt: isMac ? "⌥" : "Alt",
    option: "⌥",
    shift: "Shift",
    super: isMac ? "⌘" : "Super",
    command: "⌘",
    cmd: "⌘",
    period: ".",
    comma: ",",
    slash: "/",
    space: "Space",
    arrowleft: "←",
    arrowright: "→",
    arrowup: "↑",
    arrowdown: "↓",
    mediaplaypause: "Play/Pause key",
    mediatracknext: "Next track key",
    mediatrackprevious: "Previous track key",
  };
  return accelerator
    .split("+")
    .map((part) => {
      const key = part.trim();
      const lower = key.toLowerCase();
      if (names[lower]) return names[lower];
      if (/^key[a-z]$/i.test(key)) return key.slice(3).toUpperCase();
      if (/^digit\d$/i.test(key)) return key.slice(5);
      return key.length === 1 ? key.toUpperCase() : key;
    })
    .join(" + ");
}
