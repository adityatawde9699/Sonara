# Desktop acceptance (2026-12-02)

Phase 7 of the desktop-readiness work: every check run against the final code of the `desktop-integration` branch (PR #24, merged as `e18903e`), set against the Phase 0 baseline in [DESKTOP_AUDIT.md](DESKTOP_AUDIT.md). Same key: **Verified** = implemented, with a test or recorded run on the target. **Unverified** = implemented, with no evidence it works there. **Partial**, **Missing**, **N/A**.

Primary target: Ubuntu x86_64 (GNOME, Wayland; Ubuntu 26.04 here, 24.04 for packages). Windows and macOS are compiled and unit-tested on CI runners only.

## Test suites

| Suite | Command | Phase 0 | Now |
|---|---|---|---|
| Rust | `cargo test --locked` | 62 pass, 1 ignored | 86 pass, 3 ignored |
| Rust lint and format | `cargo clippy --all-targets -D warnings`, `cargo fmt --check` | clean | clean |
| Rust crate licences | `packaging/rust_licenses.py --check` | pass | pass |
| Frontend | `npm test` | 116 pass | 158 pass (run three times in a row: no flakes) |
| Frontend lint and build | `npm run lint`, `npm run build` | 3 warnings | the same 3 `ReaderPanel.tsx` warnings, which predate this work |
| Python | `python -m unittest discover -s tests` (3.12 and 3.14 on CI) | 266 run, 7 skipped | 280 run, 7 skipped |
| Dependency audit | `npm audit`, `pip-audit` (CI) | pass | pass |
| WebDriver smoke test | `e2e/desktop-smoke.mjs` | pass | pass, with only John installed (as in CI) |
| WebDriver integration test | `e2e/desktop-integration.mjs` | — | pass: command-line open, speech, media controls, window restore, SIGTERM leaving no worker, Open With hand-over, crash recovery |
| Clean-machine install | `packaging/smoke_installed_linux.sh` on a fresh Ubuntu 24.04 container | — | pass for `.deb` and AppImage (see DESKTOP_INTEGRATION.md, "Distribution") |
| Upgrade | the published v2.1.0 `.deb`, then this build over it | — | data and settings kept |
| macOS 15 and Windows | `cargo clippy` and `cargo test` on CI runners | never built | clean; macOS 83 pass, Windows 74 pass (3 ignored each; Linux-only tests are compiled out) |

## Native acceptance on Linux

The checks the specification lists, on the final build.

| Check | Status | How |
|---|---|---|
| Tray | Verified | Registered with GNOME's StatusNotifier watcher while running, gone after quit (`busctl`, this phase). Menu actions, Hide/Show and Play while hidden through dbusmenu calls (Phase 1). Without a tray library Sonara starts and says so |
| Notifications | Verified | `org.freedesktop.Notifications.Notify` seen in `dbus-monitor` when speech became ready while hidden (Phase 1). Not re-run on the final build |
| Global shortcuts | Partial | On Wayland the request reaches GNOME's portal, which asks the user to approve; nobody has approved it and pressed a key. X11 key grabs are not tested |
| File associations | Verified | The packaged `.desktop` entry declares the five MIME types with `Exec=sonara-desktop %F`, and `desktop-file-validate` passes. Open With while running hands the file to the running window (integration test) |
| Drag and drop | Unverified | The drop handler is unit-tested; no real drop from a file manager has been done |
| Audio playback | Verified | Real output on speakers and a Bluetooth headset (user, 2026-12-02); gaps between passages measured hidden and visible (Phase 2) |
| Bluetooth device switching | Verified | Real headset (user, 2026-12-02): turning it off paused at the same passage; play continued on the speakers; reconnecting moved the sound to the headset |
| Suspend and resume | Partial | The sleep inhibitor is held only while playing and the pause path works (Phase 2). The user reports suspend and resume working in an earlier version; the real `PrepareForSleep` signal has not been received on this build |
| Launch at login | Partial | The entry is written and removed by the setting (this phase, which found and fixed a failure for accounts without `~/.config`). A real login with it on is not tested |
| Install and uninstall | Verified | Fresh Ubuntu 24.04: only declared dependencies, launches, quits with no process left, removal keeps user data |
| Upgrade from the previous version | Verified | v2.1.0 `.deb` → this build: data directory and settings kept, made private. v2.1.0 had stored no library entries in that run; their migration is unit-tested |
| Security boundaries | Verified | A foreign page in the window is refused every command; navigation away is refused (Phase 5) |

## Other platforms

| Platform | Status | Evidence |
|---|---|---|
| Windows x86_64 | Unverified | Builds, passes clippy and 74 Rust tests on `windows-latest` (CI run 46896192498). The app has not been started |
| macOS Apple Silicon | Unverified | Builds, passes clippy and 83 Rust tests on `macos-15` (CI run 46896192498). The app has not been started |

The first CI runs there failed only on Linux-only test fixtures and an unused import, not on Sonara's behaviour. Neither platform has run the app with this work. On both, the tray, notifications, global shortcuts, login items, media controls (SMTC, Now Playing), file associations and opening files from the OS are written with Tauri's cross-platform plugins and have never been exercised.

## Remaining limitations

Known and not fixed in this work:

- **Windows installers are unsigned** (decision of 2026-12-03), so SmartScreen warns on first run; the release notes explain how to continue and how to verify the download. Signing would need a hosted service (SignPath Foundation, Certum, or Azure Trusted Signing), since certificate authorities no longer issue `.pfx` keys.
- **macOS builds are ad hoc signed** and not notarized without an Apple Developer ID, so Gatekeeper warns on first open. Intel Macs are not built.
- **Pausing before sleep, Settings → Memory, and the memory check before loading a local model are Linux only.** On Windows and macOS, playback is not paused before sleep and the Memory section says it is not available.
- **No automatic updates.** Deliberately, until a signing-key plan exists (`docs/RELEASE_PROCESS.md`, "Updates"). Users reinstall over the old version; their data is kept.
- **Trays other than GNOME's AppIndicator extension** (KDE, GNOME without the extension, where no tray is shown) are untested.
- **The three `ReaderPanel.tsx` lint warnings** (state set in effects) predate this work and were left alone.
- **Ryan and Lessac** stay usable where already installed, labelled non-commercial; they are no longer offered.

## What only a person can check

On the final build, each takes a minute:

1. Settings → Desktop → turn on global shortcuts, approve GNOME's dialog, then press Ctrl+Alt+P while another window has focus. Playback should toggle.
2. Drag a PDF from the file manager onto the window. It should open.
3. Turn on "Open Sonara when you log in", log out and in. Sonara should start (in the tray, if that option is on) with the last document paused.
4. Start playback and suspend the computer, then wake it. Playback should be paused at the same passage.
