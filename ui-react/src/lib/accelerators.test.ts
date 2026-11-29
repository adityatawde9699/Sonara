import { describe, expect, it } from "vitest";
import { acceleratorFromEvent, formatAccelerator } from "./accelerators";

const press = (code: string, mods: { ctrlKey?: boolean; altKey?: boolean; shiftKey?: boolean; metaKey?: boolean } = {}) => ({
  code,
  ctrlKey: false,
  altKey: false,
  shiftKey: false,
  metaKey: false,
  ...mods,
});

describe("accelerators", () => {
  it("builds an accelerator from the physical key, independent of layout", () => {
    expect(acceleratorFromEvent(press("KeyP", { ctrlKey: true, altKey: true }))).toBe("Control+Alt+KeyP");
    expect(acceleratorFromEvent(press("Period", { metaKey: true, shiftKey: true }))).toBe("Shift+Super+Period");
    expect(acceleratorFromEvent(press("MediaPlayPause"))).toBe("MediaPlayPause");
    expect(acceleratorFromEvent(press("AltLeft", { altKey: true }))).toBeNull();
    expect(acceleratorFromEvent(press(""))).toBeNull();
  });

  it("formats accelerators for people", () => {
    expect(formatAccelerator("CommandOrControl+Alt+Period")).toBe("Ctrl + Alt + .");
    expect(formatAccelerator("Control+Shift+KeyR")).toBe("Ctrl + Shift + R");
    expect(formatAccelerator("Alt+Digit1")).toBe("Alt + 1");
    expect(formatAccelerator("")).toBe("Not set");
  });
});
