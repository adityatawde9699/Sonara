# Development setup

Sonara currently consists of a Python document/narration pipeline, a React + TypeScript frontend, and a Rust/Tauri desktop shell. This guide describes the repository checkout workflow. To install Sonara, see [Install](../README.md#install).

## Prerequisites

- Python 3.12 or 3.14; CI runs the tests on both. Release runtimes are frozen with 3.12 (`packaging/requirements-runtime.txt` needs it). The Python requirements pin the packages Sonara asks for, but not every transitive version.
- Node.js 24 and npm for `ui-react`.
- Rust 1.90 or newer compatible with `src-tauri/Cargo.toml` and Cargo for desktop work.
- Poppler (`pdftotext`) for PDF extraction. Scanned-PDF OCR additionally needs `pdftoppm` and Tesseract.
- Linux desktop builds require Tauri's GTK 3 and WebKitGTK 4.1 development libraries and `libayatana-appindicator3-dev` for the tray (the full apt list is in [BUILDING.md](BUILDING.md)); native file selection uses Zenity with KDialog fallback.
- A local Piper model and matching JSON configuration are needed for real synthesis: download one from Settings → Speech models, or place it in `models/piper/`. Do not commit model weights.

See [BUILDING.md](BUILDING.md) for platform-specific caveats and [the model record](../models/piper/README.md) for recorded provenance and checksums.

## Set up Python

From the repository root:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip check
```

Optional embedded llama.cpp support is separate and may require native compilation:

```sh
.venv/bin/python -m pip install -r requirements-llm.txt
.venv/bin/python -m pip install --no-deps -r requirements-llm-nodeps.txt
```

Keep `--no-deps` on the second command. It stops pip from installing llama-cpp-python's `diskcache` dependency, which deserializes its cache with pickle (CVE-2025-69872, no fixed release). `llama_runtime.py` explains the stand-in Sonara uses instead. Do not install this optional dependency unless you need the embedded GGUF provider. Kokoro has a separate setup path; consult [Kokoro setup](KOKORO_SETUP.md) and verify its runtime prerequisites against your checkout.

## Run the desktop app

Build frontend assets, then run Tauri:

```sh
cd ui-react
npm ci
npm run dev
```

The Vite server is useful for frontend-only development. The current Tauri configuration embeds `ui-react/dist/` and does not declare a Tauri `devUrl`; for a desktop run, build the frontend and then start the shell:

```sh
cd ui-react && npm run build
cd ..
cargo run --manifest-path src-tauri/Cargo.toml --locked
```

The Tauri runtime defaults to `.venv/bin/python`, the checkout root, and `models/piper`; see [configuration](CONFIGURATION.md) for overrides. Interactive Tauri development requires a usable desktop display and system WebView libraries.

## Useful checks

```sh
.venv/bin/python -m unittest discover -s tests -v
cd ui-react && npm test && npm run lint && npm run build
cd ..
cargo fmt --manifest-path src-tauri/Cargo.toml -- --check
cargo clippy --manifest-path src-tauri/Cargo.toml --locked --all-targets -- -D warnings
cargo test --manifest-path src-tauri/Cargo.toml --locked
```

The end-to-end tests drive a debug build of the real app through WebDriver (Linux; needs `webkit2gtk-driver` and `cargo install tauri-driver --locked --version 2.0.5`, plus John in `models/piper/`):

```sh
cargo build --manifest-path src-tauri/Cargo.toml --locked
node e2e/desktop-smoke.mjs
dbus-run-session -- node e2e/desktop-integration.mjs
```

Under a headless session, prefix them with `xvfb-run --auto-servernum`, as CI does.

The full test matrix and opt-in model-backed tests are documented in [TESTING.md](TESTING.md). Optional tests requiring local models or external tools are not ordinary CI prerequisites.
