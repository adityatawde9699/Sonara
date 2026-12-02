import { describe, expect, it } from "vitest";
import { remoteHost } from "./providerReach";

describe("remoteHost", () => {
  it("keeps local providers on this device", () => {
    expect(remoteHost({ provider: "embedded_llama_cpp", modelPath: "/m.gguf" })).toBeNull();
    expect(remoteHost({ provider: "ollama", endpoint: "http://localhost:11434/v1" })).toBeNull();
    expect(remoteHost({ provider: "llama_cpp", managedServer: true })).toBeNull();
    expect(remoteHost({ provider: "custom", endpoint: "https://127.0.0.1:8443/v1" })).toBeNull();
  });

  it("names the server a cloud or custom provider sends text to", () => {
    expect(remoteHost({ provider: "openai" })).toBe("api.openai.com");
    expect(remoteHost({ provider: "gemini", endpoint: "" })).toBe("generativelanguage.googleapis.com");
    expect(remoteHost({ provider: "custom", endpoint: "https://llm.example.org/v1" })).toBe("llm.example.org");
    expect(remoteHost({ provider: "custom", endpoint: "https://127.0.0.1.example.org/v1" })).toBe("127.0.0.1.example.org");
    expect(remoteHost({ provider: "custom", endpoint: "" })).toBe("a remote provider");
  });
});
