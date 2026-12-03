# Configuration

Sonara's settings are split between command-line arguments, environment variables used by the desktop shell/worker, the UI's local WebView storage, and per-user application data. Paths and behavior below are taken from the current source. The `SONARA_*` variables are for running from a source checkout. Installed builds find their bundled runtime themselves and need none of them.

## Desktop runtime environment

| Variable | Purpose | Default / behavior |
|---|---|---|
| `SONARA_PROJECT_ROOT` | Select the checkout containing `sonara.py` and runtime assets. | Application's discovered project root. |
| `SONARA_PYTHON` | Select the Python executable for the primary engine. | `<project root>/.venv/bin/python` (`.venv\Scripts\python.exe` on Windows). Installed builds use the bundled `sonara-runtime`. |
| `SONARA_KOKORO_PYTHON` | Select a separate Python executable for Kokoro. | `<project root>/.cache/kokoro-venv/bin/python`; see [KOKORO_SETUP.md](KOKORO_SETUP.md). Installed builds use the bundled runtime, which includes Kokoro. |
| `SONARA_MODEL_DIR` | Override the Piper voice directory. | `<project root>/models/piper`; installed builds use `models/piper` in the data directory. |
| `SONARA_CACHE_DIR` | Override the local LLM/embedding cache root; embeddings go to `$SONARA_CACHE_DIR/embeddings`. | The desktop app's data directory (so `embeddings/` there). The CLI and a bare `llm_client.py` use `~/.cache/sonara`. |
| `SONARA_EMBEDDING_CACHE_MAX_BYTES` | Set the embedding cache byte budget. | 268435456 bytes (256 MiB); invalid values fall back to the default and values below one byte are clamped to one byte. |

The shell also has CLI defaults and engine-specific flags. Run `.venv/bin/python sonara.py read --help` for the exact options available in the current checkout. Important arguments include document path, `--engine`, `--voice`, `--data-dir`, `--output-dir`, resource profile, and Kokoro model directory.

## Models and storage

- Piper model weights and adjacent `.onnx.json` files are read from the selected model directory. Nothing is downloaded by itself: Settings → Speech models downloads a voice or Kokoro when you press Download, into `models/piper` or `models/kokoro` in the data directory (or the checkout's `models/` when running from source).
- The desktop app keeps its data in Tauri's per-user app-local data directory: `~/.local/share/com.sonara.reader/` on Linux, `~/Library/Application Support/com.sonara.reader/` on macOS, `%LOCALAPPDATA%\com.sonara.reader\` on Windows. On Linux and macOS it is made private to your account (`0700`) at every launch. Installing a new version and uninstalling leave it in place. See [Desktop data layout](#desktop-data-layout).
- The CLI writes generated WAV chunks, the combined `speech.wav` (unless `--no-combined-audio`), and the `audio_chunks.json` manifest under `--output-dir`. The cache directory defaults to `.sonara-audio-cache` inside `--output-dir`; `--cache-dir` overrides it.
- UI preferences and favorites are stored in WebView `localStorage`. Desktop options (tray, notifications, shortcuts, launch at login) are in `desktop-settings.json`. API keys are in neither: see [Assistant API keys](#assistant-api-keys).
- The document library is `library.json` in the app-local data directory. It records up to 50 prepared documents: name, hash, voice, duration, last-prepared time, and the document's absolute path, so the document can be reopened. The path stays in the backend and is never sent to the WebView. Clear history removes the file. Treat the library and local progress as local application data.

## Desktop data layout

Sonara 2.0 and later store desktop data as data version 2:

| Path | Contents |
|---|---|
| `data-version` | `2`. Written last by the one-time upgrade from 1.x. |
| `library.json` | Library, version 2: adds `createdAt`, `pageCount`, `language` and `complete` to each entry. |
| `progress/<sha256>.json` | Reading position, version 2: adds `unitId`, the narration unit of the saved passage, so a position survives a re-synthesis that renumbers passages. Version 1 files are still read. |
| `audio-cache/` | Content-addressed synthesis cache shared by every run, pruned to the resource profile's budget. Settings → Storage clears it (not while speech is being prepared). |
| `embeddings/` | The assistant's cached passage vectors, from a local embedding server: `<document sha256>-<digest>.json` (2.1 and later) or `<digest>.json` (2.0); pruned to `SONARA_EMBEDDING_CACHE_MAX_BYTES`. Settings → Storage lists them per document and clears one document's or all. |
| `llama-server.pids` | The `llama-server` processes Sonara is running, so a launch after a crash can stop them. |
| `llama-server.json` | The `llama-server` program chosen in Settings, for the managed llama.cpp mode. |
| `sessions/<run-id>/` | One directory per synthesis run: `audio_chunks.json` (manifest schema 2), `audio_chunks.progress.jsonl` (passages appended while the run is in progress), `chunks/`, `extracted_document.json`, `document_text.txt` and `session.json` (version 2). The desktop app does not write the combined `speech.wav`. |
| `current-session` | The run id of the session reopened at launch. |
| `worker.log` | Output of the most recent synthesis run. |
| `interrupted-job.json` | The document being prepared, while it is. If Sonara closes mid-run, the next launch offers it again and reuses the finished passages. |
| `models/piper/`, `models/kokoro/` | Voices and Kokoro downloaded from Settings (installed builds). |
| `desktop-settings.json` | Close to tray, start in the tray at login, notifications, global shortcuts and their keys. |
| `pronunciations.json` | The pronunciation dictionary edited in Settings → Pronunciation (see [Narration settings](#narration-settings)). Absent while the dictionary is empty. |
| `window-state.json` | Window size, maximized and full-screen state, and position where the platform reports one. |
| `page-render/` | Scratch space for the PDF page view: each rendered page is deleted once it has been read, and pages are cached in memory. |

Each run writes only inside its own directory. A cancelled or failed run is deleted whole, and the session that was open before it is left alone. When a run finishes, it becomes the current session and every other run directory is deleted; launch removes any left by a crash.

**Upgrading from 1.x** happens once, at the first launch of 2.0:
- `library.json` is converted to version 2, and the original is kept as `library.json.v1.bak`.
- `reader-output/.sonara-audio-cache` moves to `audio-cache/`.
- The last session moves to `sessions/migrated-v1/` if all of its passages are present; otherwise it is dropped, and reopening the document re-synthesizes it, mostly from the cache.
- `reader-output/` is then removed.

Every step can be repeated, so an upgrade interrupted by a crash finishes on the next launch. The upgrade is one-way: Sonara 1.x reading version 2 data shows an empty library, and `library.json.v1.bak` restores it by hand. A library, progress file or `data-version` from a newer Sonara is refused rather than overwritten.

## Narration settings

### Pronunciation dictionary

Settings → Pronunciation, or `sonara.py read --pronunciations FILE`. The file is JSON:

```json
{
  "version": 1,
  "entries": [
    {"id": "siobhan", "source": "Siobhan", "spoken": "shiv-AWN", "language": "en", "case_sensitive": false},
    {"id": "wroclaw", "source": "Wrocław", "spoken": "VROTS-wahf", "language": ""}
  ]
}
```

- `source` is matched as a whole word or phrase, ignoring case unless `case_sensitive` is true. `spoken` is what the voice is given instead. Only the spoken text changes: the reading view, read-along and saved positions keep the document's own text.
- `language` scopes an entry. Empty applies to every voice, `en` to every English voice, `en_GB` to that locale only. When several entries match the same word, the most specific scope wins; when entries overlap ("Joaquín" and "Joaquín Okonkwo"), the longer one wins.
- An entry that does not occur in a document is fine. Up to 2,000 entries of up to 200 characters each; `id` is up to 64 letters, digits, `.`, `-` or `_`, and each word may appear once per language.
- Precedence: built-in rules < dictionary < pronunciation overrides passed by code. The narration preview marks each word the dictionary replaced.

### Engine settings

Each engine has its own settings. Piper's and Kokoro's controls mean different things and are never applied to the other engine. Settings → Piper settings / Kokoro settings lists what the selected voice reports (`sonara.py controls --engine piper|kokoro --voice VOICE` prints the same list as JSON). An unchanged setting keeps the voice's own value and sends nothing.

| Engine | CLI flag | Range | Default | What it changes |
|---|---|---|---|---|
| Piper | `--piper-length-scale` | 0.5–2.0 | the voice's `length_scale` (1.0 for the bundled voices) | Phoneme length before the reading speed is applied; higher is slower |
| Piper | `--piper-noise-scale` | 0–1 | the voice's (0.667) | Waveform variation. Replaces the `--variation` preset's value |
| Piper | `--piper-noise-w` | 0–1 | the voice's (0.8) | Phoneme timing variation. Replaces the `--variation` preset's value |
| Piper | `--piper-speaker` | name or number | first speaker | Multi-speaker voices only; refused for single-speaker voices |
| Both | `--sentence-pauses` | `fixed`, `punctuation` | `fixed` | Pause between sentences of a passage; `punctuation` lengthens it after "?" and "!" |
| Kokoro | `--kokoro-sentence-pause` | 0–1.5 s | 0.25 | Silence after a sentence inside a passage, placed with Kokoro's phoneme timings |
| Kokoro | `--kokoro-clause-pause` | 0–1 s | 0.1 | Silence after a comma, semicolon or colon |
| Kokoro | `--kokoro-joins` | `batch`, `continuous` | `batch` | How text over 510 phonemes is split: separately, or in overlapping windows that carry intonation across the join (about 1.4 times the work) |
| Kokoro | `--kokoro-grouping` | `off`, `on` | `off` | Speak short neighbouring passages (under 20 words, up to 60 together) in one request and cut the audio apart at the silences between them. Experimental |

Measured effects are in docs/BENCHMARKS.md section 8. In short, a lower `noise_w` makes takes more alike and speech slightly faster, and a higher one makes them less alike; `noise_scale` made no consistent difference to timing. None of these is a quality improvement until listeners say so.

## AI providers

The optional assistant can use the embedded llama.cpp binding with a user-selected GGUF or configured OpenAI-compatible endpoints. Remote endpoints may receive the prompts and bounded document context used for a request. Do not configure an external endpoint if you do not want that data sent to it. See [privacy notes](PRIVACY.md).

## Secrets

Do not put API keys in source code, `.env` files committed to Git, screenshots, logs, or issue reports.

### Assistant API keys

Settings hands a key to the Rust process, which saves it in the OS credential store under the service `com.sonara.reader.assistant`, one entry per provider (`openai`, `gemini`, `custom`, …). Rust adds the key to each assistant request; the webview never reads it back. Where no credential store is available (for example a headless Linux session without a Secret Service), the key is kept in memory until Sonara closes, and Settings says so. Keys left in WebView storage by older builds are removed at load.

### Managed llama-server

With the llama.cpp provider and "Let Sonara run llama-server", Sonara runs `llama-server --host 127.0.0.1 --port <free port> -m <chat GGUF>` (plus `-c` and `-t` from the context and thread settings), and a second instance with `--embeddings` when an embedding GGUF is chosen. The program is the one chosen in Settings (remembered in `llama-server.json`), else the first `llama-server` on PATH; the webview can choose a model file but never the program. A server counts as ready when `GET /health` answers 200, within 60 seconds. A server that exits is restarted at most twice a minute; after that Settings shows the failure and the server's last output. Both stop when Sonara closes. If Sonara crashes, Linux stops them with it (a parent-death signal), and on every platform the next launch stops any recorded in `llama-server.pids` that still run the recorded program.
