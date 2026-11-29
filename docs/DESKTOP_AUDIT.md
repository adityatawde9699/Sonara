# Desktop audit (2026-11-30)

Phase 0 of the desktop-readiness work: what Sonara 2.1.0 (`9ea1632`) actually does, checked against source and tests rather than the other documents. The baseline is a clean tree on `master`, with CI green on that commit.

Baseline test run on Ubuntu x86_64:

| Suite | Command | Result |
|---|---|---|
| Rust | `cargo test` in `src-tauri` | 62 pass, 1 ignored (real keychain) |
| Frontend | `npx vitest run` in `ui-react` | 116 pass, 19 files |
| Python | `python -m unittest discover -s tests` | 266 run, 7 skipped |

Classification key: **Verified** = implemented, with a test or recorded run. **Unverified** = implemented, with no evidence it works on the target. **Partial**, **Missing**, **N/A**.

## Architecture map

- `src-tauri/src/lib.rs` is the single Tauri app. It holds `AppState`: the selected document, one active synthesis job, the open session, the streaming run, the LLM worker and the managed llama-servers. It also registers 35 commands. Cleanup runs only on `WindowEvent::CloseRequested`.
- Python workers are spawned by `runtime.rs`/`process_tree.rs`. They use an environment allowlist and run in their own process group (Unix) or Job Object (Windows), with `parent_watch.py` as a crash backstop.
- Audio: `audio_server.rs` is a loopback HTTP server (token, Host check, session hash and passage index, canonical path). `useAudioPlayer.ts` plays the passages through one `<audio>` element.
- Storage: versioned JSON (`library.json` v2, `session.json` v2, progress v2). Writes go through `atomic_write_json` (temp file, `fsync`, rename) under app-local-data. A one-time 1.x→2 migration keeps a backup.
- Frontend: there is no `@tauri-apps/api` package. `lib/tauri.ts` calls `window.__TAURI__` (`withGlobalTauri`). The capability is `core:default` only.
- No Tauri plugins are used. Native pickers in `pickers.rs` shell out to Zenity/kdialog, AppleScript or PowerShell.

## Feature inventory

### Desktop shell

| Feature | Status | Evidence |
|---|---|---|
| Native resizing, minimum size | Verified | `tauri.conf.json` sets `minWidth: 640` and `minHeight: 520`; the E2E smoke test runs the real window |
| Persistent window size and position, maximized state | Missing | Nothing saves window geometry; every launch opens at 980×720 |
| Multi-monitor restore, scaling | Missing | Depends on the item above |
| Full-screen | Missing | No command or shortcut |
| Close behaviour | Partial | Closing stops the audio server, the LLM worker, llama-server, downloads and synthesis (`lib.rs` `on_window_event`). It always quits, and cleanup is tied to the window event rather than to app exit |
| System tray | Missing | The `tray-icon` feature is not enabled |
| Global (OS-wide) shortcuts | Missing | In-app shortcuts only (`useSonara.ts`: Space/K, J/L, arrows, `[ ]`, Home/End, `?`, A; `App.tsx`: Ctrl+K). These are tested in `useSonara.test.ts` |
| Native notifications | Missing | — |
| Launch at login, start minimized | Missing | — |
| Single instance | Missing | A second launch opens a second app, with its own audio server and workers on the same data directory |
| File associations, Open With, file on the command line | Missing | No `fileAssociations` and no argv handling |
| Drag and drop | Missing | Tauri's drag-and-drop interception is on by default, so dropped files are swallowed and nothing listens for them |
| Native open-document dialog | Verified on Linux; Unverified on macOS and Windows | `pickers.rs`; documented in ARCHITECTURE.md |
| Save, export and folder dialogs | Missing | There are no export features to use them |
| Restore the previous session at launch | Verified | `storage::load_current_session` and the E2E test; it never autoplays (`useAudioPlayer.openSession` loads with `autoplay=false`) |

### Audio

| Feature | Status | Evidence |
|---|---|---|
| Streaming playback while synthesizing | Verified | `session.rs` tests and the E2E test ("k of N passages ready") |
| Sequencing, pauses, seek, rate, retry and skip | Verified | `useAudioPlayer` tests and `PlayerCard.test.tsx` |
| Progress persistence (passage, offset, rate) | Verified | `session.rs` progress tests; saved once per second and on controls |
| Platform media controls (MPRIS, SMTC, Now Playing) | Missing | No `navigator.mediaSession` and no native integration |
| Output-device change, Bluetooth, suspend and resume | Unverified | No handling. The WebView's `<audio>` follows the default sink, but nothing tests it |
| Playback with the window hidden | Unverified | There is no way to hide the window yet. Hidden-WebKit timer throttling may lengthen pauses between passages (the 50 ms read-along sampling already accounts for throttled animation frames) |

### Reader

| Feature | Status | Evidence |
|---|---|---|
| Blocks with page and kind; source spans; word highlight | Verified | `document.py`, `session.rs` and the `readAlong` tests |
| In-document search, font size, page turning | Verified | `ReaderPanel.tsx` and its tests. Pages are fixed groups of 28 blocks, with source-page markers for PDF |
| Outline / heading navigation | Missing | Blocks carry `kind: heading` (a heuristic), but the reader shows no outline |
| Faithful PDF rendering | Missing | Only extracted text is shown |
| Tables, figures, equations | Missing | ARCHITECTURE.md lists these as known limits |

### Performance and resources

| Feature | Status | Evidence |
|---|---|---|
| Resource profiles (prefetch, cache budget) | Verified | `resource_policy.py` and BENCHMARKS.md |
| Lazy LLM worker; no model at startup | Verified | `llm_rpc.rs`: the worker starts on the first call |
| LLM/TTS workload arbitration, memory-pressure response | Missing | ROADMAP.md says the same |
| Single model instance per worker | Verified | `EmbeddedModelManager` tests |

### Storage

| Feature | Status | Evidence |
|---|---|---|
| Atomic writes, versioned files, refusing newer versions | Verified | `atomic_write_json` and the progress and library tests |
| Crash leftovers pruned at launch | Verified | `storage::prune_runs` and its test |
| Cache measurement and clearing | Verified | `storage.rs` tests and Settings → Storage |
| Backup and restore of user data; audio export | Missing | — |
| SQLite | N/A | The audit found no query need that the JSON files fail to meet |

### Security

| Area | Finding |
|---|---|
| Capabilities | `core:default` only; good. Any plugin must stay Rust-side, with no plugin permissions granted to the webview |
| CSP | Strict: `script-src 'self'`; `media-src` limited to the loopback listener |
| Filesystem | The webview never sends paths. Documents come from the picker or from the library by hash. New entry points (argv, drag and drop, single-instance forwarding) must stay in Rust and go through `validate_document` |
| Second instance | A second process today runs a second loopback server and second workers on the same data directory, with nothing coordinating them. Single-instance enforcement fixes this |
| Exit path | Cleanup runs only on `CloseRequested`. `app.exit()` (which a tray Quit would call) skips it today, and `parent_watch.py` would be the only backstop |

### Distribution

| Item | Status | Evidence |
|---|---|---|
| Linux `.deb` and AppImage; macOS `.dmg` | Built and published for v2.1.0 | `gh release view v2.1.0` |
| Windows NSIS | Blocked | `stage_windows_tools.ps1` refuses Tesseract 5.5.3, below the 5.5.4 security floor. Neither upstream (5.5.4 and 5.5.5 have no installer assets) nor UB-Mannheim publishes a newer Windows installer. MSYS2 ships `mingw-w64-tesseract-ocr` 5.5.4, the realistic route |
| SBOM, checksums, provenance | Implemented in the release workflow | `generate_sbom.py`, `verify_release_assets.py` |
| Signed updates | Missing | There is no updater. It should not be added before a signing-key plan exists |

## Priorities

1. **Lifecycle first.** Move cleanup to one idempotent shutdown that runs on app exit, so a tray Quit, the OS session ending and a window close all stop the workers.
2. Single instance and file opening (argv, Open With, drag and drop) through `validate_document`.
3. Window state with no flash: create the window hidden, restore, then show.
4. Tray, plus close-to-tray (opt-in), and keeping playback predictable while hidden.
5. Notifications for long tasks only, and only when Sonara is not focused.
6. Opt-in global shortcuts, with validation and per-shortcut registration status. On Wayland, X11 key grabs work only while an XWayland window has focus, so Sonara must say so instead of claiming the shortcuts work.
7. Launch at login (opt-in), and start hidden only when launched by autostart.
8. Media controls through `navigator.mediaSession`. WebView2 maps it to Windows SMTC, WKWebView to Now Playing, and WebKitGTK to MPRIS when built with media-session support. That avoids a native audio backend, but each platform must be checked.

Plugin versions are chosen to work with the pinned Tauri 2.10.3, so Tauri is not upgraded: `window-state 2.4.1`, `global-shortcut 2.3.2`, `notification 2.3.3`, `autostart 2.5.1` and `single-instance 2.4.5`. Newer releases of these plugins require Tauri 2.12.

The results of acting on this report are recorded in [DESKTOP_INTEGRATION.md](DESKTOP_INTEGRATION.md).
