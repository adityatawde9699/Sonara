import type { LlmConfig } from "./tauri";

/** The endpoints llm_client.py uses when none is set. */
const DEFAULT_ENDPOINTS: Partial<Record<LlmConfig["provider"], string>> = {
  openai: "https://api.openai.com/v1",
  gemini: "https://generativelanguage.googleapis.com/v1beta/openai",
};

const isLoopback = (host: string) =>
  host === "localhost" || host === "[::1]" || /^127(\.\d{1,3}){3}$/.test(host);

/**
 * Where the assistant's requests, with passages of the open document, go:
 * `null` when they stay on this device, otherwise the server's host name.
 * Ollama and llama.cpp servers are held to loopback by the worker.
 */
export function remoteHost(config: LlmConfig): string | null {
  if (["embedded_llama_cpp", "ollama", "llama_cpp"].includes(config.provider)) return null;
  const endpoint = config.endpoint?.trim() || DEFAULT_ENDPOINTS[config.provider] || "";
  try {
    const host = new URL(endpoint).hostname;
    return isLoopback(host) ? null : host;
  } catch {
    // No usable address: the worker will refuse it; say it is not local.
    return endpoint || "a remote provider";
  }
}
