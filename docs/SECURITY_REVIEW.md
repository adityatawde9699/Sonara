# Repository security review

**Scope:** targeted source review of document/archive extraction, desktop IPC and local audio delivery, subprocess invocation, frontend configuration storage, and the Tauri Content Security Policy. This is not a penetration test, dependency advisory scan, or security certification.

## Changes made in this review

- DOCX/EPUB use ZIP containers, so the existing 100 MiB compressed input limit did not bound decompressed text. Extraction now rejects archives with more than 10,000 entries, individual text members over 32 MiB, and cumulative EPUB text over 200 MiB. Reads are capped even if an archive member's declared size is misleading. Regression tests cover member, cumulative, and entry-count limits.
- The React UI uses local/system fonts and makes no Google Fonts requests. The desktop CSP no longer grants Google origins access for connections, styles, or fonts. Tauri IPC and the loopback audio `media-src` remain explicitly allowed. `img-src` also allows `blob:`, for the reader's PDF page view: `render_pdf_page` returns PNG bytes of a page of the open session's own document (the webview names a page number, never a path), and the page shows them through an object URL its own script creates. No other directive changed.
- Existing subprocess execution passes argument arrays rather than constructing shell commands. The primary Piper worker receives text via stdin; the compatibility path uses a temporary text file. Review changes should preserve these boundaries.

## Desktop boundary audit (2026-12-01)

Every IPC command, process, file, network and storage boundary of the desktop app, checked against the running app on Linux (GNOME, WebKitGTK 2.52) where it could be, not only read. The probes are scripts driving the app through `tauri-driver`; the regression checks are unit tests.

### Changed

- **Any page in the window could call every Sonara command.** Tauri 2 checks an app's own commands against its capabilities only when the app declares them in an ACL manifest, and Sonara did not. A page from another origin loaded into the window (here, one served from a LAN address the window was navigated to) received the desktop settings and storage usage, and would have received the open document's text. Now `build.rs` declares all 45 commands, `capabilities/default.json` grants them to Sonara's own pages only (no `remote` entry), and the same foreign page is refused every one ("not allowed on window main, URL: http://…; allowed on: URL: local"). A unit test fails if a registered command is not declared and granted, or if a remote origin is ever listed.
- **The window could be navigated away from Sonara.** A navigation guard (`navigation_guard` in `lib.rs`) now allows only `tauri://localhost` and `http(s)://tauri.localhost` (Windows). Navigating to a local or LAN `http` page leaves the window on Sonara; `window.open` opens nothing. Refused addresses are not opened anywhere else. Each of the two changes was verified with the other removed.
- **The assistant drawer did not say where document passages go.** With a cloud or custom HTTPS provider, passages of the open document are sent with every question; only fine print in Settings said so. The drawer now says "Passages from this document are sent to api.openai.com with each question" (the provider's host), or "Answered on this device" for embedded llama.cpp and for Ollama and llama.cpp servers, which the worker restricts to loopback.
- **Sonara's data was readable by other accounts** wherever home directories are: the data directory was `0775` and its files `0664`, and it holds extracted document text, audio, the library and reading positions. It is made `0700` at every launch.
- **`pdftoppm` (the PDF page view) inherited Sonara's whole environment**, including any API keys exported in the shell. It now starts like the other workers, with a cleared environment plus an allowlist.

### Checked and unchanged

| Boundary | What was checked | Result |
|---|---|---|
| IPC inputs | Each of the 45 commands' arguments | Document identities must be 64 hex digits before any path is built; voices are `[A-Za-z0-9_-]` and must be installed; engine, variation and profile come from fixed lists; a cache scope is compared, never joined into a path; the webview names a PDF page, never a file; llama-server's program comes from PATH or the native picker, and models must be existing `.gguf` files |
| Audio server | Live requests against a playing session | The real passage 200; a rebinding `Host` (and `localhost` for `127.0.0.1`) 421; a wrong or missing token, another document, a passage past the end and `..` traversal 404; a query string 400 |
| Network listeners | `ss` over Sonara's process tree with a session, playback, the assistant worker and llama-server running | The audio server and llama-server, both on `127.0.0.1` only. (A third listener seen in tests is WebKit's automation port, opened only under WebDriver.) |
| Remote providers | `llm_client.py` | Ollama and llama.cpp servers are refused unless loopback; plain `http` only to loopback; embeddings (document text) loopback only; redirects are not followed |
| Credentials | Storage and logs | Keys stay in the OS credential store (or Rust memory); the webview's saved settings drop `apiKey`, including from older saved settings; neither side logs a key |
| Model downloads | `model_downloads.py` | Pinned upstream revisions over HTTPS, redirects to HTTPS only, capped at the published size, SHA-256 checked before the `.part` file is renamed into place |
| Child processes | `process_tree.rs` | Cleared environment with an allowlist (proxy settings only for the assistant worker); argument arrays, no shell; workers die with Sonara (job objects on Windows, `PR_SET_PDEATHSIG` and a parent watch on Linux); a quit hang found in Phase 4 is fixed |
| Temporary files | Python and Rust | Private directories (`TemporaryDirectory`, the run directory, `page-render` in the data directory), atomic renames for JSON |
| External URLs | The webview | No opener plugin, no `window.open` target, no rendered links or raw HTML in answers |

## Existing controls observed

- The Rust audio listener binds to `127.0.0.1` on an ephemeral port and checks a per-launch token, request host, active document/passage, canonical path, byte ranges, and response bounds. It shuts down with the application lifecycle.
- The Tauri frontend capability set is `core:default` plus Sonara's own commands, for its own pages only; document selection and filesystem access are mediated by Rust commands rather than an exposed arbitrary filesystem API.
- API keys are kept by the Rust process in the OS credential store (Keychain, Windows Credential Manager, Secret Service via the `keyring` crate), or in Rust memory for the session when no store exists. The webview sends a key once, to save it, and never holds or reads it afterwards. Rust adds the key to the request for the LLM worker, so it is still passed to the worker process over its stdin.
- The managed `llama-server` program comes from PATH or the native file picker, never from the webview; the webview can only name GGUF model files, which must exist and end in `.gguf`. Servers bind to 127.0.0.1 on a free port.
- Remote AI providers can receive prompts and bounded document context. Users must choose and configure the provider; ordinary extraction and local Piper narration do not need that provider.

## Remaining risks and review work

- Archive parsing remains resource intensive within the stated bounds. The compressed-size limit does not establish a hard process-memory ceiling; malformed or adversarial files should continue to be tested.
- Poppler and optional OCR process files selected by the user. Keep time, input, output, and diagnostic bounds when modifying these adapters.
- Licences are inventoried, not legally reviewed. Each release carries a CycloneDX SBOM (npm, Python and, on Windows, MSYS2 packages); Rust crate licences are checked by `packaging/rust_licenses.py` ([THIRD_PARTY_RUST.md](THIRD_PARTY_RUST.md)); bundled tools are listed in `packaging/THIRD_PARTY_RUNTIME.md`; and voice and model terms are in [MODEL_LICENSES.md](MODEL_LICENSES.md).
- CI audits dependencies on every change: `npm audit`, `pip-audit` over every requirements file, and `cargo audit` over `Cargo.lock`, with no advisory ignored. An audit is only as current as its advisory databases.
- npm and Cargo have lockfiles. The Python requirements files pin each package Sonara asks for, but not every transitive version or hash, so two runtime builds can differ in an unpinned dependency.
- There is no private vulnerability intake: GitHub's private reporting is not enabled (checked 2026-12-03). See root [SECURITY.md](../SECURITY.md); the maintainer should enable it or publish a monitored private channel.
- Installers are not notarized (macOS) or code-signed (Windows). Their integrity rests on HTTPS downloads from GitHub, the published checksums, and build-provenance attestations (`gh attestation verify`).
- Sonara's original project code and documentation carry GPL-3.0-only. This does not resolve distribution rights for runtimes, models, native tools, or media assets; those need a separate review.

Revisit this review when document parsers, IPC capabilities, provider handling, model acquisition, or packaging changes.
