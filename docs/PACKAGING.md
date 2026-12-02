# Packaging notes

> **Status:** Linux `.deb`/AppImage and macOS `.dmg` have been built and published by the workflow (v2.1.0). Windows is no longer blocked by Tesseract (5.5.5 from pinned MSYS2 packages, 2026-12-01) and publishes unsigned until a code-signing certificate is configured (SmartScreen warns on first run). Licences are reviewed in [MODEL_LICENSES.md](MODEL_LICENSES.md) and `packaging/THIRD_PARTY_RUNTIME.md`.

## Current development layout

Sonara consists of:

1. React + TypeScript assets built into `ui-react/dist/`.
2. A Tauri 2 desktop shell in `src-tauri/`.
3. A Python worker for document processing and speech synthesis.
4. External or separately installed tools/models, including Poppler, Piper runtime/model assets, and optional OCR or AI components.

The current checkout is run from source; it relies on local Python, Rust, Node for frontend development, native platform libraries, and configured models. See [BUILDING.md](BUILDING.md).

## Work required before distribution

- Sonara's original project code and documentation use GPL-3.0-only. This does not grant redistribution rights to third-party runtimes, native tools, voice models, screenshot content, or other separately licensed assets.
- Inventory and preserve notices for Rust, Python, Node, native, and system dependencies.
- Each voice/model card is reviewed in [MODEL_LICENSES.md](MODEL_LICENSES.md); installers ship no model. Do not infer model rights from runtime licensing or source-audio provenance.
- CI stages Poppler and Tesseract for each target OS, including Poppler data and English OCR data. It smoke-tests extraction, PDF rendering, and OCR before bundling, then installs resulting packages on separate hosted runners and tests resources and user-data retention.
- Windows Poppler is pinned with a SHA-256 value; Windows Tesseract 5.5.5 and its DLLs come from MSYS2 packages pinned in `packaging/windows-tesseract.lock.json`.
- `packaging/build_runtime.py` pins a CPU-oriented Python runtime build. Voices and Kokoro are downloaded on request from a pinned catalogue with size and SHA-256 checks (`model_downloads.py`).
- Windows signing and Apple Developer ID signing/notarization are configured through repository secrets. No signed/notarized release has been built yet. Until the Apple secrets are added, macOS images are ad hoc signed and unnotarized; until the Windows secrets are added, the Windows installer is unsigned. Both say so in the release notes. Publication requires all clean-runner smoke checks to pass.
- Each target's CycloneDX SBOM is written by `packaging/generate_sbom.py` and published next to its installers; `verify_release_assets.py` fails the release without it. Every release file gets a build provenance attestation (see `docs/RELEASE_PROCESS.md`). The SBOM records npm, Python, and (on Windows) MSYS2 licences where the metadata declares them; crate licences are checked by `packaging/rust_licenses.py`, and model terms are in MODEL_LICENSES.md. The current checks validate hosted CI runners, not every supported end-user system; validate on fresh VMs before declaring platform support.
- Build and manually test each target; a successful frontend or Rust test run is not evidence of a working installer.

## Release artifacts

The workflow targets `.deb`, AppImage, `.dmg`, and Windows NSIS `.exe` installers. Do not advertise Windows as supported until its clean-runner install check passes and the app has been run on a real Windows machine. See [the release checklist](RELEASE_PROCESS.md).
