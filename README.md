# Sonara

Sonara reads documents aloud on your own computer. Open a PDF (scanned ones too), EPUB, Word document, Markdown or text file, and Sonara speaks it with a local Piper or Kokoro voice, highlighting the passage and word as it goes. It is a desktop app for Linux, macOS and Windows (Tauri 2, Rust, React and TypeScript) with a Python speech pipeline, and it also has a command-line reader. Documents, speech and your library stay on the device. Only the optional assistant can send text elsewhere, and only to a provider you configure.

> **Status:** the current release is **v2.2.2**. Installers for Linux x86_64 (`.deb` and AppImage) and macOS Apple Silicon (`.dmg`) have been published since v2.0.1. The release workflow also builds an unsigned Windows x86_64 installer, but none has been published yet: the v2.2.0 one failed its automated install check. Sonara is used and verified on Ubuntu (GNOME, Wayland). The macOS build passes its automated install checks, but nobody has yet run the app on macOS: see [the acceptance report](docs/ACCEPTANCE.md). Sonara's own code and documentation are licensed under [GPL-3.0-only](LICENSE); third-party components, voices and models keep their own licences.

## Screenshots

Captured from Sonara v2.2.0 on Linux, reading public-domain texts with the John voice. Nothing here is a mockup.

<p>
  <img src="Screenshots/reader.png" alt="The reading view in the dark theme: The Elements of Style with its Contents outline, the passage being read highlighted in amber, and the player at the bottom" width="800">
</p>
<p><em>The reading view: structure from the document, a Contents outline, and the passage being read.</em></p>

<p>
  <img src="Screenshots/pdf-page.png" alt="A PDF of A Scandal in Bohemia shown as its original page, with the line being read outlined in amber" width="800">
</p>
<p><em>A PDF shown as its original pages, with the passage being read outlined.</em></p>

<p>
  <img src="Screenshots/home-light.png" alt="The home screen in the light theme: library counts, Continue listening for a PDF, and recently prepared documents" width="800">
</p>
<p><em>Home, in the light theme.</em></p>

<p>
  <img src="Screenshots/library.png" alt="The library: four prepared documents (PDF, Word, Word and text) with search, favourites and Listen again" width="400">
  <img src="Screenshots/settings.png" alt="Settings, Speech models: Bryce, John and Kokoro installed, each with its size and terms" width="400">
</p>
<p><em>The library, and downloading voices in Settings → Speech models.</em></p>

## Documentation

- [Documentation index](docs/README.md)
- [Desktop integration and what has been verified](docs/DESKTOP_INTEGRATION.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Development setup](docs/DEVELOPMENT.md)
- [Building and packaging](docs/BUILDING.md)
- [Configuration and data locations](docs/CONFIGURATION.md)
- [Privacy and data handling](docs/PRIVACY.md)
- [Voice and model licences](docs/MODEL_LICENSES.md)
- [Troubleshooting](docs/TROUBLESHOOTING.md)
- [Testing](docs/TESTING.md) and [release process](docs/RELEASE_PROCESS.md)
- [Contribution guide](CONTRIBUTING.md) and [security policy](SECURITY.md)

## Install

Download the installer for your system from the [latest release](https://github.com/adityatawde9699/Sonara/releases/latest):

| System | File | Notes |
|---|---|---|
| Ubuntu 24.04 or newer, Debian-based | `Sonara-linux-x86_64.deb` | Installs its few dependencies (WebKitGTK 4.1, GTK 3, AppIndicator for the tray) through apt. |
| Other Linux x86_64 | `Sonara-linux-x86_64.AppImage` | Make it executable and run it. |
| macOS on Apple Silicon | `Sonara-macos-aarch64.dmg` | Not notarized: macOS blocks the first launch. Open it once from System Settings → Privacy & Security → Open Anyway, or run `xattr -dr com.apple.quarantine /Applications/Sonara.app`. Intel Macs are not built. |
| Windows 10 and 11, x86_64 | `Sonara-windows-x86_64-setup.exe` | Not code-signed: SmartScreen shows "Windows protected your PC". Choose More info → Run anyway. |

Each release includes `SHA256SUMS-*.txt` checksums, a CycloneDX SBOM for each platform, and a build-provenance attestation for every file. To check a download, run `gh attestation verify <file> --repo adityatawde9699/Sonara`.

Installers bundle everything Sonara runs: a frozen Python runtime with Piper, Kokoro's runtime, Poppler and Tesseract (English) for PDFs and scanned pages. They ship **without voices**. On first use, open Settings → Speech models and download a voice: John is the default, and Bryce and Kokoro are also offered. Each file is checked against a pinned SHA-256 before it is installed, and each model's terms are shown before you download it ([model licences](docs/MODEL_LICENSES.md)).

Upgrading over an older version keeps your library, reading positions and settings, and uninstalling leaves them in place. They live in Sonara's data folder: `~/.local/share/com.sonara.reader` on Linux, `~/Library/Application Support/com.sonara.reader` on macOS, and `%LOCALAPPDATA%\com.sonara.reader` on Windows. Sonara has no automatic updater: install a new version over the old one.

## Using Sonara

- **Open a document** with the Open button, by dropping it on the window, with Open With in your file manager, or from the command line (`sonara-desktop file.pdf`). Opening a second document while Sonara runs hands it to the running window.
- **Listening starts after the first passage** while the rest is prepared. Play, pause, seek, skip between passages, and change speed (0.7× to 1.5×). Your place in each document is saved.
- **The reading view** shows headings, lists, quotes and tables, with a Contents outline (Alt+↓ and Alt+↑ move between headings), search, and adjustable text size. PDFs are read page by page, and can be shown as the original pages with the passage being read outlined. Click a paragraph, on the text or the page, to listen from there. Word highlighting uses the voice's own timing where the voice reports it. For the stock Piper voices and Kokoro the timing is estimated, so it is off until you turn it on.
- **Preview narration** shows the original text next to what will be spoken (expanded abbreviations, numbers and units) before you start.
- **The library** keeps prepared documents, with search and favourites, and reopens them.
- **Desktop integration:** a tray icon with playback controls, notifications when speech is ready (only while Sonara is in the background), the system's media controls (MPRIS on Linux), and file associations. Optional, and off by default: close to tray, global shortcuts (Ctrl+Alt+P play/pause, Ctrl+Alt+. and Ctrl+Alt+, next and previous passage, Ctrl+Alt+S show or hide, Ctrl+Alt+O open, Ctrl+Alt+F search; on Wayland the desktop asks you to confirm them), and launch at login. Reading pauses when headphones disconnect or the computer goes to sleep (sleep on Linux only).
- **The assistant** (optional) answers questions about the open document and summarises it, citing the passages it used. It can run on the device (llama.cpp, embedded or as a server Sonara manages, or Ollama) or use a remote OpenAI-compatible provider, and it says which before you ask.
- **Settings** has voices and speech models, speed presets, spoken-text adjustments, resource profiles, storage (clear the audio and assistant caches), memory use (Linux), and the desktop options above.

## System requirements

From the measurements in [docs/BENCHMARKS.md](docs/BENCHMARKS.md) (2026-11-29). Measured on Linux x86_64; macOS on Apple Silicon and Windows have not been measured yet.

| | Minimum | Recommended |
|---|---|---|
| Processor | 2 cores of a recent CPU (Piper) | 4 or more cores (needed for smooth Kokoro) |
| Memory | 4 GB (Piper) | 8 GB for Kokoro; 16 GB with a local 3–4B assistant model |
| Disk | 1 GB: the app (209 MiB), a voice (61 MB) and the audio of an open document (about 270 MB an hour) | 5 GB with Kokoro (338 MB) and a 3B assistant model (about 2 GB) |

On two CPUs' worth of time with 4 GB, Piper makes speech 2.3 times faster than it is read and never makes you wait; Kokoro keeps up only just and pauses briefly now and then. The assistant is optional: a remote provider needs no extra memory, and `llama-server` with a 3B model uses about 4 GB.

## Running from source

### Prerequisites

- Python 3.12 or 3.14 (CI tests both), matching the available `piper-tts` and ONNX Runtime wheels. Release runtimes are frozen with Python 3.12.
- Poppler's `pdftotext` (and `pdftoppm` with Tesseract for scanned PDFs). On Debian/Ubuntu: `sudo apt install poppler-utils tesseract-ocr`.
- A Piper voice and its JSON configuration in `models/piper/`, or one downloaded from Settings → Speech models. See [the model record](models/piper/README.md).
- For the desktop app: Node.js 24, Rust stable, and Tauri's system libraries (on Linux, GTK 3, WebKitGTK 4.1 and `libayatana-appindicator3`; see [BUILDING.md](docs/BUILDING.md)). Linux's file picker uses Zenity or KDialog, and WebKitGTK needs `gstreamer1.0-plugins-bad` to play audio.

### Environment setup

Create an isolated environment and install the declared Python dependencies:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip check
```

Nothing is downloaded without your say. Voices come from Settings → Speech models, or by hand through Piper's voice instructions: check each model card and its terms before using or redistributing a voice.

## Read a Document

Sonara accepts PDF, plain text (`.txt`, `.text`), Markdown (`.md`), Word documents (`.docx`), and e-books (`.epub`):

```sh
.venv/bin/python sonara.py read ./document.pdf \
  --voice en_US-john-medium \
  --data-dir ./models/piper \
  --output-dir ./reading
```

The CLI writes one WAV per passage under `./reading/chunks/`, the combined `./reading/speech.wav` (skip it with `--no-combined-audio`), and `./reading/audio_chunks.json`, which maps each passage to its source text, pause and duration. To listen with read-along highlighting and saved progress, open the document in the desktop app. Sonara 2.0 removed the CLI's standalone browser player. The content-addressed synthesis cache is stored in `./reading/.sonara-audio-cache` (override with `--cache-dir`) and pruned using a 512 MiB inactive-cache budget.

The default `--piper piper` path uses a persistent worker when `piper-tts` is installed in the active Python environment. It loads the selected model once per reading session and keeps document text out of process arguments. An explicit executable override (or PATH fallback when the Python package is absent) retains the compatible one-shot CLI path and passes text through a short-lived UTF-8 input file. Run `.venv/bin/python sonara.py read --help` for all options.

By default, the Python worker leaves Piper's `noise_scale` and `noise_w_scale` unset so each voice uses its own model configuration. `--variation less|more` applies a small experimental adjustment relative to those voice defaults; `voice_default` remains the default. These controls change generator noise and phoneme-width variation, not pitch or emotional acting. Compare them by listening before choosing a different default.

The narration planner preserves source text and source offsets while creating a separate spoken-text layer. English rules fix readings the voice would otherwise get wrong. These cover titles and reference abbreviations ("Dr.", "Fig. 3", "pp. 10–12"), units, currency, years and decades in context, times, fractions, Roman numerals after words such as "Chapter", and a small lexicon of technical terms. ISO dates and numeric bracket citations remain unchanged unless enabled with `--expand-dates` or `--expand-citations`. In the desktop app, use **Preview narration** on a selected document to review the original and spoken versions before starting synthesis.

## Desktop application internals

The desktop app is a Tauri 2 shell (`src-tauri/`) around a React and TypeScript interface (`ui-react/`). Rust owns the window, the native file picker, the Python workers' lifetimes, the library and reading positions, and the desktop integration (tray, notifications, shortcuts, single instance). The interface reaches only Sonara's own commands, and only from Sonara's own pages. It has no filesystem access, and documents are named by hash, never by path. Generated passages are played through a loopback HTTP listener on `127.0.0.1`, guarded by a per-launch token, and limited to the open session's audio. See [Architecture](docs/ARCHITECTURE.md) and [Desktop integration](docs/DESKTOP_INTEGRATION.md).

Piper is the default engine. Kokoro is optional: installers include its runtime and Settings downloads its model, while a source checkout needs the separate setup in [Kokoro setup](docs/KOKORO_SETUP.md). Kokoro voices cover US and British English, Spanish, French, Hindi, Italian, Brazilian Portuguese and (experimental) Mandarin; the chosen voice sets the language. English normalization rules (dates, units, abbreviations) apply only to English voices; other languages are spoken as written.

### Run the desktop app

1. Build the React frontend bundle:
   ```sh
   cd ui-react && npm run build && cd ..
   ```

2. Run the desktop application:
   ```sh
   cargo run --manifest-path src-tauri/Cargo.toml --locked
   ```

The application embeds the production frontend assets from `ui-react/dist/`, so ordinary development builds do not need an external frontend server. Optional assistant providers may make local or remote network requests according to the provider configuration; document extraction and ordinary local Piper narration do not require a remote service.

For frontend development with live hot-reloading:
```sh
cd ui-react && npm run dev
```

The default runtime expects `.venv/bin/python`, `sonara.py`, and a Piper voice in `models/piper/` in this checkout (the desktop default is `en_US-john-medium`). Override those locations with `SONARA_PROJECT_ROOT`, `SONARA_PYTHON`, and `SONARA_MODEL_DIR` when needed.

### Embedded llama.cpp assistant

Sonara can run a local GGUF directly through the optional `llama-cpp-python` runtime. It does not start or contact `llama-server`. Install the pinned optional dependency into the Python environment selected by `SONARA_PYTHON`, in two steps:

```sh
.venv/bin/python -m pip install -r requirements-llm.txt
.venv/bin/python -m pip install --no-deps -r requirements-llm-nodeps.txt
```

The second step uses `--no-deps` on purpose. llama-cpp-python declares a dependency on `diskcache`, and every diskcache release unpickles its cache files (CVE-2025-69872); there is no fixed version. Sonara never uses a llama.cpp disk cache, so diskcache is not installed. `llama_runtime.py` gives llama.cpp a disabled stand-in that refuses to create a disk cache. If an older install left diskcache behind, remove it with `.venv/bin/python -m pip uninstall diskcache`.

In **Settings → AI Assistant**, choose **llama.cpp embedded**, browse to a readable `.gguf` model, and use **Test Connection**. That test loads the model and runs a short completion. The model is loaded lazily, reused by subsequent requests, and unloaded after the configured idle timeout (five minutes by default). Context size, CPU threads, batch size, temperature, token limit, and idle timeout are configurable there. `0` CPU threads delegates thread selection to llama.cpp; `0` idle timeout keeps the model until the app closes.

The **llama.cpp server** provider talks to an OpenAI-compatible `llama-server` over loopback HTTP. Sonara can run that server for you with the GGUF you choose ("Let Sonara run llama-server" in Settings); `llama-server` itself is not bundled. Assistant answers cite the passages they use, and each citation opens the reading view at that passage. Existing `llama_cpp` settings are not migrated to embedded mode. Embedded chat does not assume that its generation model provides embeddings: without vector retrieval configured, Sonara passes a bounded document excerpt directly to the model. No model weights are downloaded or bundled; review model and runtime licenses before redistribution. The optional native binding and app bundle have not been validated across Windows, macOS, and Linux.

## Performance and packaging

- **Benchmarks:** [the benchmark report](docs/BENCHMARKS.md) has time to first audio, real-time factor and memory figures on CPU.
- **Packaging:** `.github/workflows/package.yml` builds, install-checks on clean runners, and publishes the installers with SBOMs, checksums and provenance attestations. See [Packaging](docs/PACKAGING.md) and [Release process](docs/RELEASE_PROCESS.md).

```sh
# Benchmark single voice
.venv/bin/python benchmark.py --voice en_US-john-medium

# Benchmark all installed voices
.venv/bin/python benchmark.py --all
```

## Tests

Frontend checks from `ui-react/`:

```sh
npm test
npm run build
npm run lint
```

Fast tests do not load a model or require Poppler:

```sh
.venv/bin/python -m unittest discover -s tests -v
```

The opt-in integration suite generates its own PDFs and compares structured Poppler output to the existing `-layout` text extraction. It tests the real PDF-to-CLI path, direct Piper Python API chunk generation and source mapping, cancellation, and corrupt-model errors using only the existing local model. Generated fixture/output files live inside temporary directories:

```sh
SONARA_RUN_INTEGRATION=1 .venv/bin/python -m unittest discover -s tests -p 'test_integration_*.py' -v
```

The WebDriver tests in `e2e/` drive the real desktop app (opening documents, speech, media controls, crash recovery); CI runs them in its end-to-end job. See [testing instructions and current evidence](docs/TESTING.md) and [the acceptance report](docs/ACCEPTANCE.md).

## Current limitations

- **Platforms.** Only Linux (Ubuntu, GNOME, Wayland) has been used and verified. The macOS and Windows apps pass automated install checks but have not been run by a person. Trays other than GNOME's AppIndicator extension are untested. See [ACCEPTANCE.md](docs/ACCEPTANCE.md).
- **Signing.** The macOS app is not notarized and the Windows installer is not code-signed, so both warn on first launch (see [Install](#install)). There is no automatic updater and no Intel Mac build.
- **Linux-only parts.** Pausing before sleep, Settings → Memory, and the free-memory check before loading a local assistant model.
- **Document structure.** Headings, lists and tables are recognised heuristically from the text and layout. Complex columns can be read out of order, and Sonara adds a review note when it detects side-by-side regions. OCR is English only.
- **Narration rules** are deterministic and English-focused, with a finite abbreviation list. Equations, citations, code and unusual abbreviations may need review in the narration preview. Date and numeric citation expansion is opt-in.
- **Word timing** is estimated for the stock Piper voices and Kokoro; only voices exported with alignment output report real word timing. Piper exposes speed only: no emotion, emphasis or pitch control.
- **The CLI** generates audio and its mapping but has no player; listening, highlighting and saved progress are in the desktop app.
- **Listening quality** has not been rated by listeners. `listening_eval.py` builds a blinded listening pack, but no results are claimed. Non-English Kokoro voices have not been reviewed by speakers of those languages.
- **Ryan and Lessac** (non-commercial voices) are no longer offered. Installed copies keep working, labelled non-commercial.

## License status

Sonara-authored source code and documentation in this repository are licensed under the [GNU General Public License version 3 only](LICENSE) (SPDX: `GPL-3.0-only`), without the “or later” option. This covers Sonara's own work; it does not change the licenses for third-party dependencies, runtimes, system tools, voice models, fonts, media, or separately owned material that may appear in screenshots. Check the relevant notices and terms before bundling or redistributing those components. The Rust package metadata uses the same `GPL-3.0-only` identifier.

## Community

- [Report a bug or propose a feature](https://github.com/adityatawde9699/Sonara/issues)
- [Contributing](CONTRIBUTING.md)
- [Support](SUPPORT.md)
- [Security reporting](SECURITY.md)
- [Marketing site and GitHub Pages deployment](site/README.md)
- [Repository](https://github.com/adityatawde9699/Sonara)
