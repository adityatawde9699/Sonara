# Troubleshooting

## Installed app

- **macOS says Sonara "cannot be opened" or is damaged.** The app is not notarized. Open it once from System Settings → Privacy & Security → Open Anyway, or run `xattr -dr com.apple.quarantine /Applications/Sonara.app`.
- **Windows says "Windows protected your PC".** The installer is not code-signed. Choose More info → Run anyway. To check the file first, compare it with the release's `SHA256SUMS-*.txt`, or run `gh attestation verify Sonara-windows-x86_64-setup.exe --repo adityatawde9699/Sonara`.
- **Nothing to choose under Voice.** Installers ship without voices. Open Settings → Speech models and download one (John is the default).
- **No tray icon on GNOME.** GNOME shows tray icons only with the AppIndicator extension (enabled by default on Ubuntu). Without a tray, Sonara runs as an ordinary window, and close to tray and start in the tray do nothing.
- **Global shortcuts do nothing.** They are off by default; turn them on in Settings → Desktop. On Wayland the desktop asks you to approve them the first time, and it may change keys that are already taken. Desktops without the GlobalShortcuts portal cannot offer them.
- **Reading paused by itself.** Sonara pauses when the output device goes away (headphones off or unplugged) and, on Linux, before the computer sleeps. It stays paused where it was so it does not carry on through the speakers; press Play to continue.
- **The AppImage closes at once on a new system.** AppImages before v1.0.8 bundled their own libwayland, which crashes with newer GPU drivers' Wayland support. Use the current AppImage or the `.deb`.
- **The assistant will not load a local model while speech is being prepared** (Linux). Sonara found too little free memory for it. The message says how much it needs; load it once speech is ready, or choose a smaller model.
- **Where is my data?** See [Configuration](CONFIGURATION.md#models-and-storage). Uninstalling keeps it; delete that folder to remove it.

## App does not start (source checkout)

- Confirm the frontend bundle exists: from `ui-react/`, run `npm ci` and `npm run build`.
- Confirm Rust/Cargo and host Tauri libraries are installed; Linux needs GTK 3 and WebKitGTK 4.1 development/runtime components.
- Interactive desktop startup needs a usable graphical session. Headless CI can compile and test but cannot establish GUI behavior.
- The development runtime expects the checkout, Python environment, and models to be available. Use the `SONARA_*` path overrides in [configuration](CONFIGURATION.md) if necessary.

## PDF extraction fails

- Installed builds bundle Poppler and Tesseract. From a source checkout, check `pdftotext -v` and install Poppler using your operating system's package manager.
- Scanned PDFs use `pdftoppm` and Tesseract (English). From a checkout without them, a document that contains only images extracts no text.
- Encrypted, malformed, unusually large, or complex-layout PDFs may not be readable as expected. Preserve the original and test a copy.

## DOCX or EPUB rejected

- Confirm the file is a valid DOCX/EPUB archive rather than a renamed file.
- Sonara enforces a 100 MiB compressed input limit and bounded per-member/total text expansion to avoid excessive resource use. A large valid publication may exceed these defensive limits.
- Password-protected or malformed packages are not guaranteed to work.

## Voice model missing or fails to load

- In an installed build, download the voice again from Settings → Speech models: a download is installed only when its SHA-256 matches. From a checkout, confirm the selected model and matching `.onnx.json` are in the configured directory.
- Check the model's provenance, checksum, compatibility, and license using [the model record](../models/piper/README.md).
- Real inference tests are opt-in and need installed model/runtime assets. Unit tests download nothing; only CI's end-to-end job downloads John, checked against a pinned SHA-256.

## Playback fails

- Confirm synthesis completed and that generated session files remain available.
- On Linux WebKitGTK, media decoding may require GStreamer plugins. Review the worker and app logs, but redact document text and paths before sharing.
- If the app reports an unavailable worker, check the Python executable, dependencies, project root, and model directory settings.

## Out of memory or slow synthesis

- Try the `low_resource` profile if the current screen exposes it; this changes resource policy, not the selected voice or model.
- Close other memory-heavy workloads and process a smaller document to isolate the issue.
- Avoid untrusted or unexpectedly large archive documents. DOCX and EPUB expansion has explicit defensive limits.
- Include operating system, CPU/RAM, engine, model, and document size (not the document itself) in a report.

## Optional assistant unavailable

Ordinary local document reading and Piper synthesis do not require the assistant. For an embedded provider, verify the optional `llama-cpp-python` installation and readable GGUF path. For a remote provider, verify the configured endpoint and credentials; request data may be sent to that provider.
