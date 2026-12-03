import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { EngineSettingsSection } from "./EngineSettingsSection";
import * as tauri from "../lib/tauri";

vi.mock("../lib/tauri", async () => {
  const actual = await vi.importActual<typeof import("../lib/tauri")>("../lib/tauri");
  return { ...actual, engineControls: vi.fn() };
});

const piperControls: tauri.EngineControls = {
  engine: "piper",
  voice: "en_US-john-medium",
  controls: [
    { name: "noise_w", label: "Rhythm variation (noise width)", kind: "number", default: 0.8, minimum: 0, maximum: 1, choices: [], description: "" },
    { name: "sentence_pauses", label: "Sentence pause style", kind: "choice", default: "fixed", minimum: null, maximum: null, choices: ["fixed", "punctuation"], description: "" },
  ],
};

describe("EngineSettingsSection", () => {
  beforeEach(() => {
    vi.mocked(tauri.engineControls).mockReset().mockResolvedValue(piperControls);
  });

  it("lists the controls the engine reports, at the voice's defaults", async () => {
    render(<EngineSettingsSection engine="piper" voice="en_US-john-medium" values={{}} onChange={vi.fn()} />);
    expect(await screen.findByLabelText(/Rhythm variation \(noise width\): 0.8 \(voice default\)/)).toBeInTheDocument();
    expect(tauri.engineControls).toHaveBeenCalledWith("piper", "en_US-john-medium");
    expect(screen.queryByText("Reset to voice defaults")).not.toBeInTheDocument();
  });

  it("stores a change, and a return to the default as no setting", async () => {
    const onChange = vi.fn();
    render(<EngineSettingsSection engine="piper" voice="en_US-john-medium" values={{ noise_w: 0.4 }} onChange={onChange} />);
    const slider = await screen.findByLabelText(/Rhythm variation \(noise width\): 0.4$/);
    fireEvent.change(slider, { target: { value: "0.5" } });
    expect(onChange).toHaveBeenLastCalledWith("noise_w", 0.5);
    fireEvent.change(slider, { target: { value: "0.8" } });
    expect(onChange).toHaveBeenLastCalledWith("noise_w", null);
    fireEvent.change(screen.getByLabelText("Sentence pause style"), { target: { value: "punctuation" } });
    expect(onChange).toHaveBeenLastCalledWith("sentence_pauses", "punctuation");
    fireEvent.click(screen.getByText("Reset to voice defaults"));
    expect(onChange).toHaveBeenLastCalledWith("noise_w", null);
  });

  it("explains when the engine cannot report its settings", async () => {
    vi.mocked(tauri.engineControls).mockRejectedValue("Could not read the Piper voice configuration");
    render(<EngineSettingsSection engine="piper" voice="x" values={{}} onChange={vi.fn()} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not read the Piper voice configuration");
  });
});
