import { describe, it, expect, beforeEach, vi } from "vitest";
import {
  isTauriAvailable,
  pickDocument,
  currentSession,
  startReading,
  previewNarration,
  cancelReading,
  loadProgress,
  saveProgress,
  onSynthesisFinished,
  onSynthesisProgress,
  listLibrary,
  openLibraryDocument,
  removeLibraryDocument,
  clearLibrary,
} from "./tauri";

describe("Tauri bindings", () => {
  beforeEach(() => {
    // Reset window mock
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    delete (window as any).__TAURI__;
  });

  it("reports Tauri unavailable when __TAURI__ is missing", () => {
    expect(isTauriAvailable()).toBe(false);
  });

  it("throws clear error when invoking command outside Tauri", async () => {
    await expect(pickDocument()).rejects.toThrow("Tauri APIs are unavailable");
  });

  it("invokes commands correctly when Tauri is present", async () => {
    const mockInvoke = vi.fn().mockResolvedValue({ displayName: "report.docx" });
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    (window as any).__TAURI__ = {
      core: { invoke: mockInvoke },
      event: { listen: vi.fn() },
    };

    expect(isTauriAvailable()).toBe(true);

    const result = await pickDocument();
    expect(mockInvoke).toHaveBeenCalledWith("pick_document", undefined);
    expect(result).toEqual({ displayName: "report.docx" });
  });

  it("names library documents by hash only", async () => {
    const mockInvoke = vi.fn().mockResolvedValue(undefined);
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    (window as any).__TAURI__ = { core: { invoke: mockInvoke }, event: { listen: vi.fn() } };
    const sha = "ab".repeat(32);
    await listLibrary();
    await openLibraryDocument(sha);
    await removeLibraryDocument(sha);
    await clearLibrary();
    expect(mockInvoke.mock.calls).toEqual([
      ["list_library", undefined],
      ["open_library_document", { sourceSha256: sha }],
      ["remove_library_document", { sourceSha256: sha }],
      ["clear_library", undefined],
    ]);
  });

  it("supports startReading, cancelReading, currentSession, loadProgress, saveProgress, listVoices", async () => {
    const mockInvoke = vi.fn().mockImplementation((cmd, args) => {
      if (cmd === "start_reading") return Promise.resolve(`job-123-${args?.voice || "default"}`);
      if (cmd === "cancel_reading") return Promise.resolve(true);
      if (cmd === "current_session") return Promise.resolve(null);
      if (cmd === "load_progress") return Promise.resolve({ segment: 2, offsetSeconds: 5 });
      if (cmd === "save_progress") return Promise.resolve();
      if (cmd === "list_voices") return Promise.resolve([{ id: "en_US-ryan-medium", name: "Ryan", quality: "medium", language: "en_US", isDefault: true }]);
      if (cmd === "preview_narration") return Promise.resolve({ units: [], notes: [] });
      return Promise.reject(new Error(`Unknown cmd ${cmd}`));
    });

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    (window as any).__TAURI__ = {
      core: { invoke: mockInvoke },
      event: { listen: vi.fn() },
    };

    const { listVoices } = await import("./tauri");
    expect(await listVoices()).toEqual([{ id: "en_US-ryan-medium", name: "Ryan", quality: "medium", language: "en_US", isDefault: true }]);
    expect(await startReading("en_US-ryan-medium")).toBe("job-123-en_US-ryan-medium");
    expect(mockInvoke).toHaveBeenCalledWith("start_reading", {
      voice: "en_US-ryan-medium",
      variation: undefined,
      expandDates: false,
      expandCitations: false,
      resourceProfile: "standard",
    });
    await previewNarration("en_US-ryan-medium", true, false);
    expect(mockInvoke).toHaveBeenCalledWith("preview_narration", {
      voice: "en_US-ryan-medium",
      engine: "piper",
      expandDates: true,
      expandCitations: false,
    });
    // Engine settings travel only for their own engine, under their IPC names.
    await startReading("af_heart", undefined, false, false, "kokoro", "standard", { sentence_pause: 0.4, noise_w: 0.3 });
    expect(mockInvoke).toHaveBeenCalledWith("start_reading", expect.objectContaining({
      engine: "kokoro",
      engineSettings: { kokoroSentencePause: 0.4 },
    }));
    expect(await cancelReading()).toBe(true);
    expect(await currentSession()).toBeNull();
    expect(await loadProgress("hash123")).toEqual({ segment: 2, offsetSeconds: 5 });
    await expect(saveProgress({
      version: 2,
      sourceSha256: "hash123",
      segment: 2,
      offsetSeconds: 5,
      playbackRate: 1.0,
    })).resolves.toBeUndefined();
  });

  it("registers synthesis-finished event handler", async () => {
    const unlisten = vi.fn();
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    let registeredCallback: any = null;
    const mockListen = vi.fn().mockImplementation((_event, cb) => {
      registeredCallback = cb;
      return Promise.resolve(unlisten);
    });

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    (window as any).__TAURI__ = {
      core: { invoke: vi.fn() },
      event: { listen: mockListen },
    };

    const handler = vi.fn();
    const cleanup = await onSynthesisFinished(handler);
    expect(mockListen).toHaveBeenCalledWith("synthesis-finished", expect.any(Function));

    // Simulate event payload
    if (typeof registeredCallback === "function") {
      registeredCallback({
        payload: {
          jobId: "123",
          result: { Err: "Missing Piper voice" },
        },
      });
    }

    expect(handler).toHaveBeenCalledWith({
      jobId: "123",
      result: { Err: "Missing Piper voice" },
    });

    cleanup();
    expect(unlisten).toHaveBeenCalled();
  });

  it("registers and calls onSynthesisProgress listener", async () => {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    let registeredCallback: any = null;
    const unlisten = vi.fn();
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    (window as any).__TAURI__ = {
      event: {
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        listen: vi.fn().mockImplementation((event: string, cb: any) => {
          if (event === "synthesis-progress") registeredCallback = cb;
          return Promise.resolve(unlisten);
        }),
      },
    };

    const handler = vi.fn();
    const cleanup = await onSynthesisProgress(handler);

    if (typeof registeredCallback === "function") {
      registeredCallback({
        payload: {
          jobId: "123",
          completedChunks: 3,
          totalChunks: 10,
        },
      });
    }

    expect(handler).toHaveBeenCalledWith({
      jobId: "123",
      completedChunks: 3,
      totalChunks: 10,
    });

    cleanup();
    expect(unlisten).toHaveBeenCalled();
  });

  it("supports LLM commands and storage helpers", async () => {
    const {
      loadStoredLlmConfig,
      saveStoredLlmConfig,
      llmTestConnection,
      llmChat,
      llmSummarize,
      getDocumentText,
    } = await import("./tauri");

    // Local storage persistence
    localStorage.clear();
    const defaultCfg = loadStoredLlmConfig();
    expect(defaultCfg.provider).toBe("ollama");
    expect(defaultCfg.model).toBe("llama3.2");

    saveStoredLlmConfig({
      provider: "openai",
      endpoint: "https://api.openai.com/v1",
      model: "gpt-4o-mini",
      apiKey: "sk-test",
    });
    const loadedCfg = loadStoredLlmConfig();
    expect(loadedCfg.provider).toBe("openai");
    // Keys stay in Rust: neither storage nor the loaded config holds one.
    expect(loadedCfg.apiKey).toBeUndefined();
    expect(localStorage.getItem("sonara-llm-config-v1")).not.toContain("sk-test");
    // A key an older build left in storage is removed on load.
    localStorage.setItem("sonara-llm-config-v1", JSON.stringify({ provider: "gemini", apiKey: "old-key" }));
    expect(loadStoredLlmConfig().apiKey).toBeUndefined();
    expect(localStorage.getItem("sonara-llm-config-v1")).not.toContain("old-key");
    saveStoredLlmConfig({ provider: "openai", endpoint: "https://api.openai.com/v1", model: "gpt-4o-mini" });

    // Invoke mock
    const mockInvoke = vi.fn().mockImplementation((cmd, args) => {
      if (cmd === "llm_test_connection") return Promise.resolve({ ok: true, latencyMs: 30 });
      if (cmd === "llm_chat") return Promise.resolve({ ok: true, answer: "Answer for " + args?.question });
      if (cmd === "llm_summarize") return Promise.resolve({ ok: true, summary: "Summary of document" });
      if (cmd === "get_document_text") return Promise.resolve("Full document text here");
      return Promise.reject(new Error(`Unknown cmd: ${cmd}`));
    });

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    (window as any).__TAURI__ = {
      core: { invoke: mockInvoke },
      event: { listen: vi.fn() },
    };

    const testRes = await llmTestConnection(loadedCfg);
    expect(testRes.ok).toBe(true);
    expect(mockInvoke).toHaveBeenCalledWith("llm_test_connection", { config: loadedCfg });

    const chatRes = await llmChat(loadedCfg, "What is this doc?");
    expect(chatRes.ok).toBe(true);
    expect(chatRes.answer).toBe("Answer for What is this doc?");

    const sumRes = await llmSummarize(loadedCfg, "summary");
    expect(sumRes.ok).toBe(true);
    // The backend reads the open document; the webview sends no text.
    expect(mockInvoke).toHaveBeenCalledWith("llm_summarize", { config: loadedCfg, text: undefined, mode: "summary" });
    expect(sumRes.summary).toBe("Summary of document");

    const docText = await getDocumentText();
    expect(docText).toBe("Full document text here");
  });
});

