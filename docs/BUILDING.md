# Building Sonara

## Current status

Release installers are built by `.github/workflows/package.yml`: Linux x86_64 `.deb` and AppImage and macOS Apple Silicon `.dmg` since v2.0.1, and an unsigned Windows x86_64 NSIS installer from v2.2.0. Every installer is installed and exercised on a clean hosted runner before publication. A clean Ubuntu 24.04 install and the upgrade from v2.1.0 were also checked by hand ([DESKTOP_INTEGRATION.md](DESKTOP_INTEGRATION.md), "Distribution"). A local build is for development; it is not a release.

## Frontend

Requires Node.js 24 and npm, with dependencies fixed by `ui-react/package-lock.json`:

```sh
cd ui-react
npm ci
npm run build
```

The compiled assets are written to `ui-react/dist/`.

## Desktop shell

Requires Rust/Cargo 1.90+ and the native Tauri dependencies for the host platform. On Linux, install GTK 3 and WebKitGTK 4.1 development packages plus the Tauri build prerequisites, and provide Zenity or KDialog for the native file picker.

For Debian/Ubuntu development hosts, the CI environment uses:

```sh
sudo apt-get install build-essential curl file libayatana-appindicator3-dev \
  librsvg2-dev libgtk-3-dev libwebkit2gtk-4.1-dev libssl-dev libxdo-dev patchelf
```

```sh
cargo test --manifest-path src-tauri/Cargo.toml --locked --offline
cargo run --manifest-path src-tauri/Cargo.toml --locked
```

`cargo run` expects the built frontend bundle and the local Python environment/runtime described in [configuration](CONFIGURATION.md). Run `npm run build` first.

## Python engine

Create `.venv` and install `requirements.txt`. PDF text extraction uses Poppler's `pdftotext`. Optional scanned-PDF OCR uses `pdftoppm` and Tesseract. Piper inference requires an installed, compatible voice model and sidecar JSON. The optional embedded llama.cpp dependency is native and has separate requirements; it is not necessary for ordinary document narration.

See [Kokoro setup](KOKORO_SETUP.md) for the optional Kokoro runtime. Availability and packaging are not established for all platforms.

## Release builds

The workflow builds Linux x86_64 and macOS Apple Silicon by default (the `unix` target), and Windows x86_64 with `target=all` or `target=windows`. Each installer is installed on a separate hosted runner, which checks the bundled runtime and document tools (PDF text and English OCR) and that uninstalling keeps user data. Push a `v*` tag to run it; see [RELEASE_PROCESS.md](RELEASE_PROCESS.md). Signing is optional. Without the Apple or Windows secrets, the macOS app is ad hoc signed and not notarized, the Windows installer is unsigned, and the release notes say so.

To build an installer locally, install `cargo-tauri`, then:

```sh
cargo install tauri-cli --locked
python3.12 -m pip install -r packaging/requirements-runtime.txt
python3.12 packaging/build_runtime.py --clean
cd ui-react && npm ci && npm run build
cd ..
cargo tauri build --bundles deb,appimage   # or dmg on macOS, nsis on Windows
```

`packaging/build_runtime.py` must run on the target OS and architecture, because PyInstaller output is not cross-platform. The document tools are staged into `packaging/staging/sonara/tools` first:
- Linux: `packaging/stage_linux_tools.py`, which copies the build machine's packaged Poppler and Tesseract and their libraries.
- macOS: `packaging/stage_macos_tools.sh`, which does the same from Homebrew.
- Windows: `packaging/stage_windows_tools.ps1`, which downloads a SHA-256-pinned Poppler and Tesseract 5.5.5 from MSYS2 packages pinned in `packaging/windows-tesseract.lock.json`.

On Linux, `packaging/strip_appimage_wayland.sh` then removes the AppImage's bundled libwayland, which crashes on newer GPU drivers. Licences and SBOMs are covered in [PACKAGING.md](PACKAGING.md).
