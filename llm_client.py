"""Sonara LLM client for embedded llama.cpp, local HTTP, and cloud providers.

HTTP providers use standard-library urllib/json. The optional llama-cpp-python native
runtime is imported lazily only when an embedded GGUF request needs it.
"""

from __future__ import annotations

import json
import ipaddress
import os
import re
import sys
import time
import urllib.parse
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from retrieval import (
    Bm25Index,
    Passage,
    VectorIndex,
    chunk_blocks,
    chunk_document,
    format_passages,
    fuse_rankings,
    select_passages,
)


DEFAULT_OLLAMA_ENDPOINT = "http://localhost:11434/v1"
DEFAULT_OPENAI_ENDPOINT = "https://api.openai.com/v1"
DEFAULT_GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/openai"
DEFAULT_LLAMA_CPP_ENDPOINT = "http://127.0.0.1:9931/v1"
DEFAULT_EMBEDDED_MODEL_DIRECTORY = Path.home() / ".cache" / "sonara" / "models"


@dataclass(frozen=True)
class LlmConfig:
    provider: str = "ollama"  # embedded_llama_cpp is direct inference; llama_cpp is legacy HTTP.
    endpoint: str = DEFAULT_OLLAMA_ENDPOINT  # e.g. "http://localhost:11434/v1"
    model: str = "llama3.2"  # e.g. "llama3.2", "gpt-4o-mini", "gemini-1.5-flash"
    api_key: str = ""
    temperature: float = 0.7
    max_tokens: int = 1024
    embedding_model: str = ""
    embedding_endpoint: str = ""
    model_path: str = ""
    model_directory: str = ""
    context_size: int = 4096
    threads: int = 0
    batch_size: int = 512
    idle_timeout_seconds: int = 300
    # Set by the desktop app while speech is being prepared: the reason not
    # to load the embedded model now (src-tauri/src/memory.rs). A model that
    # is already loaded is used as usual.
    load_refusal: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LlmConfig:
        provider = str(data.get("provider", "ollama")).lower()
        default_endpoint = DEFAULT_OLLAMA_ENDPOINT
        default_model = "llama3.2"

        if provider == "openai":
            default_endpoint = DEFAULT_OPENAI_ENDPOINT
            default_model = "gpt-4o-mini"
        elif provider == "gemini":
            default_endpoint = DEFAULT_GEMINI_ENDPOINT
            default_model = "gemini-1.5-flash"
        elif provider == "llama_cpp":
            default_endpoint = DEFAULT_LLAMA_CPP_ENDPOINT
            default_model = "local-model"
        elif provider == "embedded_llama_cpp":
            default_endpoint = ""
            default_model = "GGUF model"

        endpoint = str(data.get("endpoint") or default_endpoint).rstrip("/")
        model = str(data.get("model") or default_model)
        api_key = str(data.get("apiKey") or data.get("api_key") or "")
        temperature = float(data.get("temperature", 0.7))
        max_tokens = int(data.get("maxTokens") or data.get("max_tokens") or 1024)
        embedding_model = str(data.get("embeddingModel") or data.get("embedding_model") or "")
        embedding_endpoint = str(data.get("embeddingEndpoint") or data.get("embedding_endpoint") or "")
        model_path = str(data.get("modelPath") or data.get("model_path") or "").strip()
        model_directory = str(data.get("modelDirectory") or data.get("model_directory") or "").strip()
        context_size = _bounded_int(data.get("contextSize", data.get("context_size", 4096)), 4096, 512, 131072)
        threads = _bounded_int(data.get("threads", data.get("nThreads", 0)), 0, 0, 256)
        batch_size = _bounded_int(data.get("batchSize", data.get("batch_size", 512)), 512, 32, 8192)
        idle_timeout_seconds = _bounded_int(data.get("idleTimeoutSeconds", data.get("idle_timeout_seconds", 300)), 300, 0, 86400)
        load_refusal = str(data.get("loadRefusal") or "")[:1000]

        return cls(
            provider=provider,
            endpoint=endpoint,
            model=model,
            api_key=api_key,
            temperature=temperature,
            max_tokens=max_tokens,
            embedding_model=embedding_model,
            embedding_endpoint=embedding_endpoint,
            model_path=model_path,
            model_directory=model_directory,
            context_size=context_size,
            threads=threads,
            batch_size=batch_size,
            idle_timeout_seconds=idle_timeout_seconds,
            load_refusal=load_refusal,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "endpoint": self.endpoint,
            "model": self.model,
            "apiKey": self.api_key,
            "temperature": self.temperature,
            "maxTokens": self.max_tokens,
            "modelPath": self.model_path,
            "modelDirectory": self.model_directory,
            "contextSize": self.context_size,
            "threads": self.threads,
            "batchSize": self.batch_size,
            "idleTimeoutSeconds": self.idle_timeout_seconds,
        }


def _bounded_int(value: Any, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return max(minimum, min(maximum, parsed))


def strip_thinking_tags(text: str) -> str:
    """Strip <think>...</think> reasoning blocks, unclosed thinking tags, and stray artifacts."""
    if not text:
        return ""
    import re

    cleaned = re.sub(r"<think>[\s\S]*?</think>", "", text).strip()
    if "<think>" in cleaned:
        before = cleaned.split("<think>", 1)[0].strip()
        cleaned = before if before else re.sub(r"</?think>", "", cleaned).strip()
    return re.sub(r"</?think>", "", cleaned).strip()


class ThinkFilter:
    """Pass streamed text through, minus ``<think>...</think>`` blocks.

    Text that might be the start of a tag is held back until the next piece
    shows whether it is one, so a tag split across tokens never leaks.
    """

    _OPEN, _CLOSE = "<think>", "</think>"

    def __init__(self) -> None:
        self._held = ""
        self._thinking = False

    def feed(self, text: str) -> str:
        self._held += text
        out: list[str] = []
        while self._held:
            tag = self._CLOSE if self._thinking else self._OPEN
            index = self._held.find(tag)
            if index >= 0:
                if not self._thinking:
                    out.append(self._held[:index])
                self._held = self._held[index + len(tag):]
                self._thinking = not self._thinking
                continue
            # Keep a tail that could still grow into the tag.
            keep = next((n for n in range(min(len(tag) - 1, len(self._held)), 0, -1) if tag.startswith(self._held[-n:])), 0)
            if not self._thinking:
                out.append(self._held[: len(self._held) - keep])
            self._held = self._held[len(self._held) - keep:]
            break
        return "".join(out)

    def flush(self) -> str:
        held, self._held = self._held, ""
        return "" if self._thinking else held


class TokenSink:
    """Collects streamed answer text and emits it in batches.

    ``emit`` gets the text since the last batch, at most every
    ``interval`` seconds or when ``size`` characters are waiting, so a fast
    model does not send one message per token.
    """

    def __init__(self, emit: Callable[[str], None], *, interval: float = 0.05, size: int = 96,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._emit, self._interval, self._size, self._clock = emit, interval, size, clock
        self._filter = ThinkFilter()
        self._pending = ""
        self._last = clock()
        self._started = False

    def __call__(self, text: str) -> None:
        visible = self._filter.feed(text)
        if not self._started:
            # Answers often start with blank lines after a think block.
            visible = visible.lstrip()
            self._started = bool(visible)
        self._pending += visible
        now = self._clock()
        if self._pending and (len(self._pending) >= self._size or now - self._last >= self._interval):
            self._emit(self._pending)
            self._pending, self._last = "", now

    def close(self) -> None:
        tail = self._filter.flush()
        self._pending += tail if self._started else tail.lstrip()
        if self._pending:
            self._emit(self._pending)
            self._pending = ""


class EmbeddedModelManager:
    """Own one lazily-loaded llama-cpp-python model and serialize its use."""

    def __init__(self, model_factory: Any = None):
        import threading
        self._lock = threading.RLock()
        self._model: Any = None
        self._signature: tuple[Any, ...] | None = None
        self._state = "UNLOADED"
        self._last_error = ""
        self._last_used = 0.0
        self._timer: Any = None
        self._model_factory = model_factory

    def _validated_path(self, config: LlmConfig) -> Path:
        if not config.model_path:
            raise RuntimeError("Choose a local GGUF model file in Settings to use embedded llama.cpp.")
        path = Path(config.model_path).expanduser()
        try:
            path = path.resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise RuntimeError(f"GGUF model file was not found or is inaccessible: {config.model_path}") from exc
        if not path.is_file() or path.suffix.lower() != ".gguf":
            raise RuntimeError("The selected model must be a readable .gguf file.")
        if not os.access(path, os.R_OK):
            raise RuntimeError(f"GGUF model file is not readable: {path}")
        try:
            with path.open("rb") as model_file:
                if model_file.read(4) != b"GGUF":
                    raise RuntimeError("The selected file does not have a GGUF model header.")
        except OSError as exc:
            raise RuntimeError(f"GGUF model file could not be read: {path}") from exc
        return path

    def _factory(self) -> Any:
        if self._model_factory is not None:
            return self._model_factory
        try:
            from llama_runtime import import_llama

            Llama = import_llama()
        except ImportError as exc:
            raise RuntimeError(
                "Embedded llama.cpp runtime is unavailable. Install Sonara's optional llama-cpp-python dependency."
            ) from exc
        return Llama

    def _signature_for(self, config: LlmConfig, path: Path) -> tuple[Any, ...]:
        return (str(path), config.context_size, config.threads, config.batch_size)

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _unload_locked(self) -> None:
        model, self._model = self._model, None
        self._signature = None
        if model is None:
            self._state = "UNLOADED"
            return
        self._state = "UNLOADING"
        try:
            close = getattr(model, "close", None)
            if callable(close):
                close()
            del model
            import gc
            gc.collect()
            self._state = "UNLOADED"
            self._last_error = ""
        except Exception as exc:
            self._state = "UNLOADED"
            self._last_error = f"Model release failed ({type(exc).__name__})."
            self._log_event("release_failed", type(exc).__name__)

    def _schedule_unload_locked(self, timeout: int) -> None:
        self._cancel_timer()
        if timeout <= 0 or self._model is None:
            self._state = "IDLE" if self._model is not None else "UNLOADED"
            return
        self._state = "IDLE"
        import threading
        self._timer = threading.Timer(timeout, self._expire)
        self._timer.daemon = True
        self._timer.start()

    def _expire(self) -> None:
        with self._lock:
            if self._model is not None and self._state == "IDLE":
                self._unload_locked()

    def _ensure_loaded_locked(self, config: LlmConfig) -> Any:
        path = self._validated_path(config)
        signature = self._signature_for(config, path)
        if self._model is not None and self._signature != signature:
            self._unload_locked()
        if self._model is None and config.load_refusal:
            raise RuntimeError(config.load_refusal)
        if self._model is None:
            self._state = "LOADING"
            self._last_error = ""
            try:
                factory = self._factory()
                kwargs: dict[str, Any] = {
                    "model_path": str(path), "n_ctx": config.context_size,
                    "n_batch": config.batch_size, "use_mmap": True,
                    "use_mlock": False, "verbose": False,
                    "n_gpu_layers": -1,
                }
                if config.threads > 0:
                    kwargs["n_threads"] = config.threads
                    kwargs["n_threads_batch"] = config.threads
                self._model = factory(**kwargs)
                self._signature = signature
                self._state = "READY"
            except Exception as exc:
                self._model = None
                self._signature = None
                self._state = "FAILED"
                message = str(exc).strip()
                self._last_error = message[:500] if message else type(exc).__name__
                self._log_event("load_failed", type(exc).__name__)
                if isinstance(exc, RuntimeError) and "llama-cpp-python" in str(exc):
                    raise
                raise RuntimeError(f"Could not load GGUF model {path.name}: {self._last_error}") from exc
        return self._model

    def complete(
        self,
        config: LlmConfig,
        messages: list[dict[str, str]],
        *,
        max_tokens: int | None = None,
        on_token: Callable[[str], None] | None = None,
    ) -> str:
        with self._lock:
            self._cancel_timer()
            model = self._ensure_loaded_locked(config)
            self._state = "IN_USE"
            try:
                if on_token is not None:
                    pieces: list[str] = []
                    for chunk in model.create_chat_completion(
                        messages=messages,
                        temperature=config.temperature,
                        max_tokens=max_tokens or config.max_tokens,
                        stream=True,
                    ):
                        choices = chunk.get("choices") or []
                        text = str((choices[0].get("delta") or {}).get("content") or "") if choices else ""
                        if text:
                            pieces.append(text)
                            on_token(text)
                    return strip_thinking_tags("".join(pieces))
                result = model.create_chat_completion(
                    messages=messages,
                    temperature=config.temperature,
                    max_tokens=max_tokens or config.max_tokens,
                )
                choices = result.get("choices") or []
                if not choices:
                    raise RuntimeError("Embedded llama.cpp returned no completion choices.")
                content = str(choices[0].get("message", {}).get("content", ""))
                return strip_thinking_tags(content)
            except Exception as exc:
                self._last_error = f"Inference failed ({type(exc).__name__})."
                self._log_event("inference_failed", type(exc).__name__)
                if isinstance(exc, RuntimeError):
                    raise
                raise RuntimeError(f"Embedded llama.cpp inference failed: {type(exc).__name__}.") from exc
            finally:
                self._last_used = time.monotonic()
                self._schedule_unload_locked(config.idle_timeout_seconds)

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {"state": self._state, "model": Path(self._signature[0]).name if self._signature else "",
                    "lastError": self._last_error}

    @staticmethod
    def _log_event(event: str, error_type: str) -> None:
        """Write only event and exception type; never record prompts, keys, or model output."""
        try:
            root = Path(os.environ.get("SONARA_CACHE_DIR", Path.home() / ".cache" / "sonara"))
            root.mkdir(parents=True, exist_ok=True)
            with (root / "llm-worker.log").open("a", encoding="utf-8") as log_file:
                log_file.write(f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} {event} {error_type}\n")
        except OSError:
            pass

    def shutdown(self) -> None:
        with self._lock:
            self._cancel_timer()
            self._unload_locked()


_embedded_model_manager = EmbeddedModelManager()


def discover_gguf_models(config: LlmConfig) -> list[str]:
    """List only direct .gguf children in explicitly configured and standard Sonara model directories."""
    roots: list[Path] = []
    if config.model_directory:
        roots.append(Path(config.model_directory).expanduser())
    roots.extend([DEFAULT_EMBEDDED_MODEL_DIRECTORY, Path.home() / ".local" / "share" / "sonara" / "models", Path.home() / "Sonara" / "models"])
    found: set[str] = set()
    for root in roots:
        try:
            resolved = root.resolve(strict=True)
            if resolved.is_dir():
                found.update(str(item.resolve()) for item in resolved.glob("*.gguf") if item.is_file() and os.access(item, os.R_OK))
        except (OSError, RuntimeError):
            continue
    if config.model_path:
        try:
            selected = Path(config.model_path).expanduser().resolve(strict=True)
            if selected.is_file() and selected.suffix.lower() == ".gguf" and os.access(selected, os.R_OK):
                found.add(str(selected))
        except (OSError, RuntimeError):
            pass
    return sorted(found)


def chat_completion(
    config: LlmConfig,
    messages: list[dict[str, str]],
    *,
    timeout: float = 60.0,
    max_tokens: int | None = None,
    on_token: Callable[[str], None] | None = None,
) -> str:
    """Complete through the selected provider.

    With ``on_token``, the answer is streamed: each piece of text is passed
    to it as it arrives (thinking blocks included; see ``TokenSink``), and
    the whole answer is still returned. ``timeout`` then bounds each wait
    for more text rather than the whole answer.
    """
    if config.provider == "embedded_llama_cpp":
        return _embedded_model_manager.complete(config, messages, max_tokens=max_tokens, on_token=on_token)
    if config.provider not in HTTP_PROVIDERS:
        raise RuntimeError(f"Unsupported LLM provider: {config.provider!r}.")
    if config.provider in {"llama_cpp", "ollama"} and not _is_loopback_endpoint(config.endpoint):
        raise RuntimeError(f"{config.provider} provider only accepts a local loopback endpoint.")
    _require_safe_endpoint(config.endpoint)
    url = f"{config.endpoint}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "Sonara-Desktop/0.1.0",
    }
    if config.api_key.strip():
        headers["Authorization"] = f"Bearer {config.api_key.strip()}"

    payload = {
        "model": config.model,
        "messages": messages,
        "temperature": config.temperature,
        "max_tokens": max_tokens or config.max_tokens,
    }
    if on_token is not None:
        payload["stream"] = True

    req_data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=req_data, headers=headers, method="POST")

    try:
        with _NO_REDIRECT_OPENER.open(req, timeout=timeout) as resp:
            streamed = "text/event-stream" in (resp.headers.get("Content-Type") or "")
            if on_token is not None and streamed:
                return strip_thinking_tags(_read_event_stream(resp, on_token))
            raw_body = resp.read().decode("utf-8")
            result = json.loads(raw_body)
            choices = result.get("choices")
            if not choices or not isinstance(choices, list):
                raise ValueError("LLM response did not contain choices")
            content = choices[0].get("message", {}).get("content", "")
            return strip_thinking_tags(content)
    except urllib.error.HTTPError as exc:
        err_msg = ""
        try:
            err_json = json.loads(exc.read().decode("utf-8"))
            err_msg = (
                err_json.get("error", {}).get("message")
                or err_json.get("message")
                or str(err_json)
            )
        except Exception:
            pass
        if exc.code == 401:
            raise RuntimeError(
                f"Authentication failed (HTTP 401). Verify your API key for {config.provider}."
            ) from exc
        if exc.code == 404:
            raise RuntimeError(
                f"Model or endpoint not found (HTTP 404). Check model name '{config.model}' and endpoint '{config.endpoint}'."
            ) from exc
        detail = f": {err_msg}" if err_msg else ""
        raise RuntimeError(f"LLM request failed with HTTP {exc.code}{detail}") from exc
    except urllib.error.URLError as exc:
        reason_str = str(exc.reason)
        if "Connection refused" in reason_str or "refused" in reason_str.lower():
            if "11434" in config.endpoint or "localhost" in config.endpoint:
                raise RuntimeError(
                    f"Could not connect to local LLM at {config.endpoint}. "
                    "Make sure Ollama is running ('ollama serve') or check Settings."
                ) from exc
        raise RuntimeError(f"Could not connect to {config.endpoint}: {reason_str}") from exc
    except TimeoutError as exc:
        raise RuntimeError(f"LLM request timed out after {timeout:g} seconds.") from exc


# A streamed answer larger than this is cut off; the RPC reply is capped too.
MAX_STREAMED_ANSWER_CHARS = 1_000_000


def _read_event_stream(resp: Any, on_token: Callable[[str], None]) -> str:
    """Text of an OpenAI-style server-sent event stream of chat chunks."""
    pieces: list[str] = []
    size = 0
    for raw in resp:
        line = raw.decode("utf-8", errors="replace").strip()
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            break
        try:
            event = json.loads(data)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("error"):
            error = event["error"]
            message = error.get("message") if isinstance(error, dict) else str(error)
            raise RuntimeError(f"LLM request failed: {message}")
        choices = event.get("choices") if isinstance(event, dict) else None
        if not choices or not isinstance(choices, list) or not isinstance(choices[0], dict):
            continue
        text = (choices[0].get("delta") or {}).get("content")
        if isinstance(text, str) and text:
            pieces.append(text)
            size += len(text)
            on_token(text)
            if size > MAX_STREAMED_ANSWER_CHARS:
                break
    return "".join(pieces)


def test_connection(config: LlmConfig) -> dict[str, Any]:
    """Test connectivity and measure response latency."""
    started = time.monotonic()
    try:
        response = chat_completion(
            config,
            messages=[{"role": "user", "content": "Ping. Answer with single word: Pong."}],
            timeout=10.0,
            max_tokens=10,
        )
        latency_ms = int((time.monotonic() - started) * 1000)
        return {
            "ok": True,
            "model": config.model,
            "provider": config.provider,
            "latencyMs": latency_ms,
            "response": response,
            "modelState": _embedded_model_manager.status()["state"] if config.provider == "embedded_llama_cpp" else None,
        }
    except Exception as exc:
        return {
            "ok": False,
            "error": str(exc),
            "model": config.model,
            "provider": config.provider,
            "modelState": _embedded_model_manager.status()["state"] if config.provider == "embedded_llama_cpp" else None,
        }


def _ask_messages(question: str, context: str, history: Iterable[dict[str, str]]) -> list[dict[str, str]]:
    system_prompt = (
        "You are Sonara's AI Reading Assistant. You help users understand, explore, "
        "and discuss documents while they listen to the audiobook.\n"
        "Instructions:\n"
        "- Answer directly and concisely in 2 to 4 bullet points or short paragraphs.\n"
        "- Do NOT output internal thinking monologue, chain-of-thought, or <think> tags.\n"
        "- Ground your answer strictly in the provided document context.\n"
        "- Cite the excerpts you rely on by their labels, such as [Passage 2]. Do not invent citations.\n"
        "- If the excerpts do not contain the answer, say so instead of guessing."
    )

    messages = [{"role": "system", "content": system_prompt}]
    for msg in history:
        role = msg.get("role", "user")
        content = msg.get("content", "")
        if content.strip() and role in ("user", "assistant"):
            messages.append({"role": role, "content": content})

    user_content = question
    if context.strip():
        user_content = (
            f"--- DOCUMENT CONTEXT ---\n"
            f"{context}\n"
            f"--- END DOCUMENT CONTEXT ---\n\n"
            f"User Question: {question}"
        )
    messages.append({"role": "user", "content": user_content})
    return messages


def ask_document(
    config: LlmConfig,
    question: str,
    context_text: str = "",
    history: Iterable[dict[str, str]] = (),
    *,
    on_token: Callable[[str], None] | None = None,
) -> str:
    """Answer a user question grounded in the open document text."""
    # Retrieval picks the passages that fit the context budget, for every
    # provider; a short document fits whole.
    context = retrieve_relevant_context(config, question, context_text) if context_text.strip() else ""
    messages = _ask_messages(question, context, history)
    return chat_completion(config, messages, max_tokens=max(config.max_tokens, 1024), on_token=on_token)


_PASSAGE_LABEL = re.compile(r"\[Passages?\s+(\d+(?:\s*(?:,|and|&|-|–)\s*\d+)*)\]", re.IGNORECASE)
CITATION_EXCERPT_CHARS = 240


def cited_passage_numbers(answer: str) -> list[int]:
    """One-based passage numbers cited in ``answer``, in first-cited order.

    Accepts ``[Passage 3]`` and the grouped forms models also write:
    ``[Passages 2, 5]``, ``[Passage 2 and 4]``. Ranges are not expanded.
    """
    numbers: list[int] = []
    for match in _PASSAGE_LABEL.finditer(answer):
        for number in re.findall(r"\d+", match.group(1)):
            value = int(number)
            if value not in numbers:
                numbers.append(value)
    return numbers


def citations_for(answer: str, passages: list[Passage], sent: Iterable[int], *, page_label: str = "page") -> list[dict[str, Any]]:
    """Citations for the labels in ``answer`` that name a passage that was sent.

    A label for a passage the model never saw is dropped: it is invented.
    """
    sent_set = set(sent)
    citations: list[dict[str, Any]] = []
    for number in cited_passage_numbers(answer):
        index = number - 1
        if index not in sent_set or not 0 <= index < len(passages):
            continue
        passage = passages[index]
        excerpt = passage.text if len(passage.text) <= CITATION_EXCERPT_CHARS else passage.text[:CITATION_EXCERPT_CHARS].rsplit(" ", 1)[0] + "…"
        citations.append({
            "label": f"Passage {number}",
            "passageIndex": index,
            "page": passage.page,
            "pageLabel": page_label,
            "spans": [{"blockId": piece.block_id, "start": piece.start, "end": piece.end} for piece in passage.pieces],
            "excerpt": excerpt,
        })
    return citations


def ask_with_citations(
    config: LlmConfig,
    question: str,
    passages: list[Passage],
    history: Iterable[dict[str, str]] = (),
    *,
    page_label: str = "page",
    embed: Callable[[str], list[float]] | None = None,
    document_sha: str | None = None,
    on_token: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Answer from document passages; return the answer and what it cites."""
    sent = select_context_passages(
        config, question, [passage.text for passage in passages], embed=embed, document_sha=document_sha
    )
    context = format_passages([passage.text for passage in passages], sent)
    messages = _ask_messages(question, context, history)
    answer = chat_completion(config, messages, max_tokens=max(config.max_tokens, 1024), on_token=on_token)
    return {"answer": answer, "citations": citations_for(answer, passages, sent, page_label=page_label)}


HTTP_PROVIDERS = frozenset({"ollama", "llama_cpp", "openai", "gemini", "custom"})


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse redirects so a credentialed request cannot be bounced to another host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        raise urllib.error.HTTPError(req.full_url, code, "Redirects are not followed", headers, fp)


# build_opener keeps only http(s) handlers we name; file:/ftp: handlers are omitted.
_NO_REDIRECT_OPENER = urllib.request.build_opener(
    _NoRedirect, urllib.request.HTTPHandler, urllib.request.HTTPSHandler
)


def _require_safe_endpoint(endpoint: str) -> None:
    """Allow https anywhere, but plain http only to loopback, so keys and text never cross the network in clear."""
    try:
        parsed = urllib.parse.urlparse(endpoint)
    except ValueError as exc:
        raise RuntimeError("LLM endpoint is not a valid URL.") from exc
    if parsed.scheme == "https" and parsed.hostname:
        return
    if parsed.scheme == "http" and _is_loopback_endpoint(endpoint):
        return
    raise RuntimeError("LLM endpoint must use https, or http only for localhost/loopback addresses.")


def _is_loopback_endpoint(endpoint: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(endpoint)
        host = parsed.hostname or ""
        return parsed.scheme in {"http", "https"} and (
            host.lower() == "localhost" or ipaddress.ip_address(host).is_loopback
        )
    except (ValueError, TypeError):
        return False


def _embedding(config: LlmConfig, text: str) -> list[float]:
    endpoint = config.embedding_endpoint or config.endpoint
    if not _is_loopback_endpoint(endpoint):
        raise RuntimeError("llama.cpp embedding endpoint must use localhost or a loopback IP address.")
    data = json.dumps({"model": config.embedding_model or config.model, "input": text}).encode("utf-8")
    req = urllib.request.Request(
        f"{endpoint}/embeddings", data=data,
        headers={"Content-Type": "application/json", "User-Agent": "Sonara-Desktop/0.1.0"},
        method="POST",
    )
    try:
        with _NO_REDIRECT_OPENER.open(req, timeout=60) as response:
            payload = json.loads(response.read().decode("utf-8"))
        vector = payload["data"][0]["embedding"]
        if not isinstance(vector, list) or not vector:
            raise ValueError("empty embedding vector")
        return [float(value) for value in vector]
    except Exception as exc:
        raise RuntimeError(
            f"Local embeddings unavailable at {endpoint}. This is the legacy HTTP llama.cpp provider; "
            f"it requires a running server started with --embedding and a configured embedding model. "
            f"For direct inference without a server, select 'llama.cpp embedded' in Sonara Settings "
            f"(embedded chat currently uses bounded document context without vector embeddings). Details: {exc}"
        ) from exc


# Characters of document context per request. Larger prompts raise prefill
# latency sharply on CPU; small embedded contexts get less (see below).
CONTEXT_BUDGET_CHARS = 6000


def context_budget_chars(config: LlmConfig) -> int:
    """Context characters that fit the request, about 3 characters per token.

    An embedded model's window holds the prompt and the answer, so its budget
    shrinks with ``context_size``. Remote providers have large windows; the
    fixed budget there limits latency and how much text is sent.
    """
    if config.provider != "embedded_llama_cpp":
        return CONTEXT_BUDGET_CHARS
    answer_tokens = min(max(config.max_tokens, 256), config.context_size // 2)
    available = config.context_size - answer_tokens - 400  # instructions and history
    return max(1000, min(CONTEXT_BUDGET_CHARS, available * 3))


def _embedding_cache_dir() -> Path:
    return Path(os.environ.get("SONARA_CACHE_DIR", Path.home() / ".cache" / "sonara")) / "embeddings"


def _embedding_cache_budget() -> int:
    try:
        return max(1, int(os.environ.get("SONARA_EMBEDDING_CACHE_MAX_BYTES", 256 * 1024 * 1024)))
    except ValueError:
        return 256 * 1024 * 1024


def rank_passages(
    config: LlmConfig,
    question: str,
    passages: list[str],
    *,
    embed: Callable[[str], list[float]] | None = None,
    document_sha: str | None = None,
) -> list[int]:
    """All passage indexes, best first.

    BM25 runs for every provider. With a local embedding server (the HTTP
    llama.cpp provider), the vector ranking is fused with it; if embeddings
    fail, BM25 alone is used and the reason goes to stderr. Passages that
    match nothing follow in document order, so a vague question ("what is
    this about?") still gets the opening passages.
    """
    rankings = [Bm25Index(passages).rank(question)]
    if config.provider == "llama_cpp":
        embed = embed or (lambda text: _embedding(config, text))
        model = config.embedding_model or config.model
        nomic = "nomic-embed-text" in model.lower()
        try:
            index = VectorIndex.build(
                passages, embed,
                cache_dir=_embedding_cache_dir(),
                cache_key="\0".join((config.embedding_endpoint or config.endpoint, model, "nomic-task-prefixes-v1" if nomic else "plain-text-v1")),
                document_prefix="search_document: " if nomic else "",
                max_cache_bytes=_embedding_cache_budget(),
                document_sha=document_sha,
            )
            rankings.append(index.rank(embed(f"search_query: {question}" if nomic else question)))
        except RuntimeError as exc:
            print(f"Sonara retrieval: using keyword ranking only. {exc}", file=sys.stderr)
    ranked = fuse_rankings(rankings) if len(rankings) > 1 else rankings[0]
    seen = set(ranked)
    return ranked + [index for index in range(len(passages)) if index not in seen]


def retrieve_relevant_context(
    config: LlmConfig,
    question: str,
    document_text: str,
    *,
    top_k: int = 6,
    budget_chars: int | None = None,
    embed: Callable[[str], list[float]] | None = None,
) -> str:
    """Labelled passages for the prompt: the whole document if it fits, else the best matches."""
    passages = chunk_document(document_text)
    if not passages:
        return ""
    chosen = select_context_passages(config, question, passages, top_k=top_k, budget_chars=budget_chars, embed=embed)
    return format_passages(passages, chosen)


def select_context_passages(
    config: LlmConfig,
    question: str,
    passages: list[str],
    *,
    top_k: int = 6,
    budget_chars: int | None = None,
    embed: Callable[[str], list[float]] | None = None,
    document_sha: str | None = None,
) -> list[int]:
    """Indexes of the passages to send: all of them if they fit, else the best matches."""
    budget = budget_chars or context_budget_chars(config)
    if not passages:
        return []
    if sum(len(passage) + 20 for passage in passages) <= budget:
        return list(range(len(passages)))
    ranking = rank_passages(config, question, passages, embed=embed, document_sha=document_sha)
    return select_passages(passages, ranking, budget, top_k=top_k)


# Long documents are summarised map-reduce: each window of the document is
# summarised, then the partial summaries are combined. Both limits keep a
# summary inside the 300-second desktop RPC timeout on a local CPU model.
SUMMARY_MAX_SECTIONS = 8
SUMMARY_TIME_BUDGET_SECONDS = 240.0
SECTION_SUMMARY_TOKENS = 300

_SUMMARY_SYSTEM = (
    "You are Sonara's executive document summarizer. "
    "Be direct, accurate, and concise. Never output internal chain-of-thought or <think> tags."
)


def _final_summary_prompt(mode: str, text: str, *, from_sections: bool, cite_note: str = "") -> str:
    source = "the following section summaries of one document, in order" if from_sections else "the following document"
    if mode == "takeaways":
        task = (
            f"Extract exactly 3 to 5 key takeaways from {source}. "
            "Format as concise Markdown bullets with bold titles. "
            "Do NOT output <think> tags or preface — start directly with the bullet points:"
        )
    elif mode == "explain_passage":
        task = (
            f"Explain the central concepts of {source} in 2 concise paragraphs. "
            "Do NOT output <think> tags or preface — provide only the clear explanation:"
        )
    else:
        task = (
            f"Provide a concise executive summary of {source} in under 150 words. "
            "Include: 1) Brief Overview (2 sentences), 2) Top 3 Takeaways (bullet points). "
            "Do NOT output <think> tags or preface — start directly with the summary:"
        )
    return f"{task}{cite_note}\n\n{text}"


def _passage_windows(sizes: list[int], budget: int) -> list[list[int]]:
    """Consecutive groups of passage indexes whose sizes fit ``budget``."""
    windows: list[list[int]] = []
    current: list[int] = []
    used = 0
    for index, size in enumerate(sizes):
        if current and used + size > budget:
            windows.append(current)
            current, used = [], 0
        current.append(index)
        used += size
    if current:
        windows.append(current)
    return windows


def _spread(items: list, count: int) -> list[int]:
    """``count`` indexes spread evenly over ``items``, first and last included."""
    if len(items) <= count:
        return list(range(len(items)))
    if count == 1:
        return [0]
    return sorted({round(i * (len(items) - 1) / (count - 1)) for i in range(count)})


_CITE_INSTRUCTION = (
    " Cite the passages each point comes from by their labels, such as [Passage 2]."
    " Do not invent labels."
)


def summarize_document(
    config: LlmConfig,
    doc_text: str,
    mode: str = "summary",
    *,
    clock: Callable[[], float] = time.monotonic,
    on_token: Callable[[str], None] | None = None,
) -> str:
    """Executive summary, key takeaways, or an explanation of plain text.

    See ``_summarize`` for how a long text is covered. No citations: used
    for text without locations, such as a selected passage.
    """
    summary, _ = _summarize(config, chunk_document(doc_text.strip()), mode, cite=False, clock=clock, on_token=on_token)
    return summary


def summarize_with_citations(
    config: LlmConfig,
    passages: list[Passage],
    mode: str = "summary",
    *,
    page_label: str = "page",
    clock: Callable[[], float] = time.monotonic,
    on_token: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Summary of a document's passages, and the passages it cites."""
    summary, sent = _summarize(
        config, [passage.text for passage in passages], mode, cite=True, clock=clock, on_token=on_token,
    )
    return {"summary": summary, "citations": citations_for(summary, passages, sent, page_label=page_label)}


def _summarize(
    config: LlmConfig,
    texts: list[str],
    mode: str,
    *,
    cite: bool,
    clock: Callable[[], float],
    on_token: Callable[[str], None] | None = None,
) -> tuple[str, list[int]]:
    """The summary and the indexes of the passages the model was given.

    Passages that fit the context budget are summarised in one request.
    More are split into consecutive windows; up to ``SUMMARY_MAX_SECTIONS``
    windows, spread across the document, are summarised and then combined.
    When windows had to be skipped, or the time budget ran out, the result
    says how much of the document it covers. With ``cite``, passages carry
    ``[Passage n]`` labels (their position in the whole document), section
    summaries keep them, and so the final summary can cite them.
    """
    budget = context_budget_chars(config)
    token_budget = max(config.max_tokens, 1024)
    label_cost = 20 if cite else 2

    def complete(prompt: str, max_tokens: int, timeout: float, stream: bool = False) -> str:
        # Only the request whose text is the summary is streamed.
        messages = [{"role": "system", "content": _SUMMARY_SYSTEM}, {"role": "user", "content": prompt}]
        return chat_completion(
            config, messages, max_tokens=max_tokens, timeout=timeout, on_token=on_token if stream else None,
        )

    def render(indexes: list[int]) -> str:
        if cite:
            return format_passages(texts, indexes)
        return "\n\n".join(texts[index] for index in indexes)

    cite_note = _CITE_INSTRUCTION if cite else ""
    sizes = [len(text) + label_cost for text in texts]
    if sum(sizes) <= budget:
        everything = list(range(len(texts)))
        prompt = _final_summary_prompt(mode, render(everything), from_sections=False, cite_note=cite_note)
        return complete(prompt, token_budget, 60.0, stream=True), everything

    windows = _passage_windows(sizes, budget)
    chosen = _spread(windows, SUMMARY_MAX_SECTIONS)
    deadline = clock() + SUMMARY_TIME_BUDGET_SECONDS
    # Keep time for the combining request.
    reserve = SUMMARY_TIME_BUDGET_SECONDS / (len(chosen) + 1)
    partials: list[str] = []
    sent: list[int] = []
    covered = 0
    keep_labels = " Keep the [Passage n] label after each point it comes from." if cite else ""
    for position, index in enumerate(chosen, start=1):
        remaining = deadline - clock() - reserve
        if partials and remaining < 5:
            break
        prompt = (
            f"This is section {position} of {len(chosen)} of a longer document. "
            "Summarise its main points in at most 120 words as plain sentences. "
            f"Keep names, numbers and conclusions.{keep_labels} No preface:\n\n"
            f"{render(windows[index])}"
        )
        partials.append(f"Section {position}: " + complete(prompt, SECTION_SUMMARY_TOKENS, max(5.0, min(60.0, remaining))))
        sent.extend(windows[index])
        covered += sum(len(texts[i]) for i in windows[index])

    combined = "\n\n".join(partials)
    while len(combined) > budget and len(partials) > 1:
        # Rare: very verbose partials. Merge neighbours until they fit.
        partials = ["\n\n".join(partials[i:i + 2]) for i in range(0, len(partials), 2)]
        partials = [p[: budget // len(partials)] for p in partials]
        combined = "\n\n".join(partials)
    remaining = max(5.0, min(60.0, deadline - clock()))
    final_note = " Keep the [Passage n] labels from the section summaries next to the points they support." if cite else ""
    summary = complete(
        _final_summary_prompt(mode, combined[:budget], from_sections=True, cite_note=final_note),
        token_budget,
        remaining,
        stream=True,
    )
    share = covered / max(1, sum(len(text) for text in texts))
    if share < 0.995:
        summary += (
            f"\n\n_Summary based on {len(partials)} of {len(windows)} sections "
            f"(about {share:.0%} of the text), spread across the document._"
        )
    return summary, sent


# Rust caps RPC responses at 16 MiB; refuse larger text files before reading them.
MAX_DOCUMENT_TEXT_BYTES = 16 * 1024 * 1024


def _read_bounded_text(path: Path) -> str:
    size = path.stat().st_size
    if size > MAX_DOCUMENT_TEXT_BYTES:
        raise ValueError(f"{path.name} is {size} bytes, above the {MAX_DOCUMENT_TEXT_BYTES}-byte limit.")
    return path.read_text(encoding="utf-8", errors="replace")


# Extractors whose block pages are real source pages; the rest use virtual
# pages of about 300 words, which the assistant calls sections.
_PAGED_EXTRACTORS = ("Poppler", "tesseract")


def page_label_for(extractor: str) -> str:
    return "page" if extractor.startswith(_PAGED_EXTRACTORS) else "section"


@dataclass(frozen=True)
class LoadedDocument:
    blocks: list[dict[str, Any]]
    extractor: str
    source_sha256: str | None


def load_document_blocks(target_path: str) -> LoadedDocument:
    """Blocks, extractor and hash for a session directory or a document file.

    A session directory's ``extracted_document.json`` is read; any other file
    is extracted. Raises ``ValueError`` with a user-facing message.
    """
    p = Path(target_path).expanduser().resolve()
    if p.is_dir():
        json_path = p / "extracted_document.json"
        if not json_path.is_file():
            raise ValueError("This session has no extracted document.")
        try:
            data = json.loads(_read_bounded_text(json_path))
        except (OSError, ValueError) as exc:
            raise ValueError(f"Failed reading extracted_document.json: {exc}") from exc
        blocks = data.get("blocks") if isinstance(data, dict) else None
        if not isinstance(blocks, list):
            raise ValueError("extracted_document.json has no blocks.")
        sha = data.get("source_sha256")
        return LoadedDocument(
            [block for block in blocks if isinstance(block, dict)],
            str(data.get("extractor", "")),
            sha if isinstance(sha, str) else None,
        )
    if p.is_file():
        from sonara import extract_document

        try:
            document = extract_document(p)
        except Exception as exc:
            raise ValueError(f"Failed extracting document text from {p.name}: {exc}") from exc
        return LoadedDocument(document.to_dict()["blocks"], document.extractor, document.source_sha256)
    raise ValueError(f"Path not found: {target_path}")


@dataclass(frozen=True)
class DocumentPassages:
    passages: list[Passage]
    page_label: str
    source_sha256: str | None


def document_passages(target_path: str) -> DocumentPassages:
    """Retrieval passages with provenance, how to label their pages, and the hash."""
    loaded = load_document_blocks(target_path)
    return DocumentPassages(chunk_blocks(loaded.blocks), page_label_for(loaded.extractor), loaded.source_sha256)


def extract_text_from_target(target_path: str) -> dict[str, Any]:
    """Read plain text from reader-output directory or directly extract from a document file."""
    from pathlib import Path

    p = Path(target_path).expanduser().resolve()
    if p.is_dir():
        txt_path = p / "document_text.txt"
        if txt_path.is_file():
            try:
                return {"ok": True, "text": _read_bounded_text(txt_path), "source": str(txt_path)}
            except (OSError, ValueError) as exc:
                return {"ok": False, "error": f"Failed reading {txt_path.name}: {exc}"}
        json_path = p / "extracted_document.json"
        if json_path.is_file():
            try:
                data = json.loads(_read_bounded_text(json_path))
                blocks = data.get("blocks", [])
                text = "\n\n".join(b.get("text", "") for b in blocks if b.get("text"))
                return {"ok": True, "text": text, "source": str(json_path)}
            except Exception as exc:
                return {
                    "ok": False,
                    "error": f"Failed reading extracted_document.json: {exc}",
                }
        return {"ok": False, "error": f"No document text found in directory {p}"}
    if p.is_file():
        if p.name == "document_text.txt" or p.suffix.lower() in (".txt", ".text", ".md"):
            try:
                return {"ok": True, "text": _read_bounded_text(p), "source": str(p)}
            except (OSError, ValueError) as exc:
                return {"ok": False, "error": f"Failed reading {p.name}: {exc}"}
        try:
            from sonara import extract_document

            doc = extract_document(p)
            return {"ok": True, "text": doc.text, "source": str(p)}
        except Exception as exc:
            return {
                "ok": False,
                "error": f"Failed extracting document text from {p}: {exc}",
            }
    return {"ok": False, "error": f"Path not found: {target_path}"}


def rpc_handler(request: dict[str, Any], emit: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    """Handle one request. With ``emit`` and ``"stream": true``, answer text
    is also sent as ``{"event": "token", "text": ...}`` messages as it is
    written, before the reply."""
    sink = TokenSink(lambda text: emit({"event": "token", "text": text})) if emit and request.get("stream") is True else None
    try:
        return _handle(request, sink)
    finally:
        if sink is not None:
            sink.close()


def _handle(request: dict[str, Any], sink: TokenSink | None) -> dict[str, Any]:
    """Process a single JSON-RPC style request dictionary and return a result dictionary."""
    action = request.get("action", "")
    config_data = request.get("config", {})
    config = LlmConfig.from_dict(config_data)

    if action == "test_connection":
        return test_connection(config)

    if action == "chat":
        question = str(request.get("question", ""))
        history = request.get("history", [])
        document = request.get("document")
        if isinstance(document, str) and document:
            # The backend names the open document; passages keep their
            # location so the answer's citations can point into it.
            try:
                loaded = document_passages(document)
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            answer = ask_with_citations(
                config, question, loaded.passages, history,
                page_label=loaded.page_label, document_sha=loaded.source_sha256, on_token=sink,
            )
            return {"ok": True, **answer}
        context = str(request.get("context", ""))
        answer = ask_document(config, question, context, history, on_token=sink)
        return {"ok": True, "answer": answer, "citations": []}

    if action == "summarize":
        text = str(request.get("text", ""))
        mode = str(request.get("mode", "summary"))
        document = request.get("document")
        if isinstance(document, str) and document:
            # The open document: a summary that cites its passages.
            try:
                loaded = document_passages(document)
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            summary = summarize_with_citations(config, loaded.passages, mode, page_label=loaded.page_label, on_token=sink)
            return {"ok": True, **summary}
        summary = summarize_document(config, text, mode, on_token=sink)
        return {"ok": True, "summary": summary, "citations": []}

    if action == "get_document_text":
        path = str(request.get("path", ""))
        return extract_text_from_target(path)

    if action == "model_status":
        if config.provider != "embedded_llama_cpp":
            return {"ok": True, "state": "NOT_APPLICABLE", "model": "", "lastError": ""}
        return {"ok": True, **_embedded_model_manager.status()}

    if action == "discover_models":
        return {"ok": True, "models": discover_gguf_models(config)}

    if action == "shutdown":
        _embedded_model_manager.shutdown()
        return {"ok": True, "state": "UNLOADED"}

    return {"ok": False, "error": f"Unknown LLM action: {action}"}


def _write_message(message: dict[str, Any]) -> None:
    """One JSON line to the worker's stdout: an event, or a reply."""
    sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> int:
    """CLI entrypoint for testing and Tauri child-process RPC."""
    import sys

    if len(sys.argv) > 1 and sys.argv[1] == "worker":
        # One owned child per Tauri application. Requests and responses are bounded JSON lines.
        # Stdin EOF also ends the loop, but only once an in-flight request returns.
        from parent_watch import start_parent_watch

        start_parent_watch()
        try:
            for line in sys.stdin:
                payload: Any = None
                if len(line) > 4 * 1024 * 1024:
                    result = {"ok": False, "error": "LLM worker request exceeded the 4 MiB limit."}
                else:
                    try:
                        payload = json.loads(line)
                        result = rpc_handler(payload, emit=_write_message)
                    except Exception as exc:
                        result = {"ok": False, "error": str(exc)[:1000]}
                _write_message(result)
                if isinstance(payload, dict) and payload.get("action") == "shutdown":
                    break
        finally:
            _embedded_model_manager.shutdown()
        return 0

    if len(sys.argv) > 1 and sys.argv[1] == "rpc":
        # Read JSON from stdin, write JSON to stdout
        try:
            payload = json.loads(sys.stdin.read())
            result = rpc_handler(payload)
            sys.stdout.write(json.dumps(result, ensure_ascii=False) + "\n")
            return 0
        except Exception as exc:
            sys.stdout.write(json.dumps({"ok": False, "error": str(exc)}) + "\n")
            return 1

    print("Sonara LLM Client module. Use 'python -m llm_client rpc' or import as library.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
