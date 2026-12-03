import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { PronunciationSection } from "./PronunciationSection";
import * as tauri from "../lib/tauri";

vi.mock("../lib/tauri", async () => {
  const actual = await vi.importActual<typeof import("../lib/tauri")>("../lib/tauri");
  return { ...actual, getPronunciations: vi.fn(), savePronunciations: vi.fn() };
});

const siobhan: tauri.PronunciationEntry = { id: "a", source: "Siobhan", spoken: "shiv-AWN", language: "en", case_sensitive: false };

describe("PronunciationSection", () => {
  beforeEach(() => {
    vi.mocked(tauri.getPronunciations).mockReset().mockResolvedValue([siobhan]);
    vi.mocked(tauri.savePronunciations).mockReset().mockImplementation(async (entries) => entries);
  });

  it("edits, adds and saves entries, dropping empty rows", async () => {
    render(<PronunciationSection />);
    expect(await screen.findByDisplayValue("Siobhan")).toBeInTheDocument();
    const save = screen.getByRole("button", { name: "Save dictionary" });
    expect(save).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Pronunciation 1"), { target: { value: "shi-VAWN" } });
    fireEvent.click(screen.getByRole("button", { name: "Add a word" }));
    fireEvent.click(screen.getByRole("button", { name: "Add a word" }));
    fireEvent.change(screen.getByLabelText("Word 2"), { target: { value: "Wrocław" } });
    fireEvent.change(screen.getByLabelText("Pronunciation 2"), { target: { value: "VROTS-wahf" } });
    fireEvent.click(save);
    await waitFor(() => expect(tauri.savePronunciations).toHaveBeenCalled());
    const saved = vi.mocked(tauri.savePronunciations).mock.calls[0][0];
    expect(saved.map((entry) => [entry.source, entry.spoken])).toEqual([["Siobhan", "shi-VAWN"], ["Wrocław", "VROTS-wahf"]]);
    expect(await screen.findByRole("status")).toHaveTextContent("Saved");
  });

  it("shows why a dictionary could not be saved", async () => {
    vi.mocked(tauri.savePronunciations).mockRejectedValue("\"Siobhan\" is listed twice for the same language.");
    render(<PronunciationSection />);
    fireEvent.click(await screen.findByRole("button", { name: "Remove Siobhan" }));
    fireEvent.click(screen.getByRole("button", { name: "Save dictionary" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("listed twice");
  });
});
