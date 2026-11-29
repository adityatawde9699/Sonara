# Desktop integration

This records what was built after [DESKTOP_AUDIT.md](DESKTOP_AUDIT.md) and what has been verified. "Verified" means it was run on the stated platform and the result was observed. Code that was only compiled or unit-tested is listed as not verified.

Verified on Ubuntu with GNOME 50 on Wayland (WebKitGTK 2.52), and under Xvfb with a private D-Bus session for CI. Nothing here has run on Windows, macOS or KDE.

## What Sonara does now

| Area | Behaviour | Code |
|---|---|---|
| Window state | The size of the content (logical pixels), maximized and full-screen state, and the position where the platform reports one (not on Wayland) are saved to `window-state.json` in the app data directory, and restored before the window is first shown. A size larger than the display is reduced; a position off every connected display is dropped. | `src-tauri/src/window_state.rs` |
| Single instance | A second launch hands its file arguments to the running Sonara and exits; with no file it shows the running window. | `lib.rs` (single-instance plugin), `desktop::open_external` |
| Clean exit | Closing the window, Quit in the tray, SIGTERM, SIGINT and SIGHUP all run one idempotent shutdown: the audio server, Piper/LLM workers, llama servers, downloads and the active job stop; the window state is saved; shortcuts are released; the tray is removed. | `lib.rs::shutdown`, `src-tauri/src/signals.rs` |
| Tray | Show/Hide, the open document, Play/Pause, Previous/Next passage (disabled with no document), Open document…, Library, Settings, Quit. The labels follow playback. If neither `libayatana-appindicator3` nor `libappindicator3` is installed, Sonara starts without a tray instead of aborting. | `desktop::build_tray`, `refresh_tray` |
| Close to tray | Off by default. When on and a tray exists, closing hides the window, and a one-time notification says Sonara is still running. | `desktop::close_to_tray` |
| Notifications | "Speech is ready" / "could not be prepared", voice download finished or failed, and the end of the document. They are sent only when the window is not in front, and can be turned off. | `desktop::notify` |
| Global shortcuts | Off by default, with defaults on Ctrl+Alt+S/P/./,/O/F. On Windows, macOS and X11 they are registered through the global-shortcut plugin. On Wayland, Sonara asks the XDG GlobalShortcuts portal, and the desktop confirms or changes the keys. Each shortcut's state ("Active", the error, or "Off") is shown in Settings → Desktop. | `shortcuts.rs`, `portal.rs` |
| Launch at login | Off by default and never turned on by Sonara itself. When launched at login it starts in the tray (setting), only if a tray exists. | `desktop::set_autostart`, `show_on_launch` |
| Opening documents | Command-line paths and `file://` URIs, Open With, drag and drop onto the window (with an overlay), and macOS open events. The same validation as the file picker applies, a running synthesis job is never replaced, and documents already in the library are recognised so their cached speech is reused. The original file is only read. | `desktop::open_external`, `select_external` |
| File associations | PDF, EPUB, DOCX, Markdown and plain text, as a Viewer. The `.deb` desktop entry passes `%F`. | `tauri.conf.json`, `src-tauri/linux/sonara.desktop` |
| OS media controls | `navigator.mediaSession` metadata (document, "Passage n of N"), playback state, position, and play/pause/next/previous/seek handlers. WebKitGTK exports this as an MPRIS player. | `ui-react/src/hooks/useDesktop.ts` |
| Playback state | The planned silence between passages now counts as playing, so the tray and media controls no longer flicker to Play between passages, and pausing in the silence holds the rest of it. | `useAudioPlayer.ts::handleEnded` |

The frontend's capability is still `core:default` only. Every plugin is called from Rust, and the frontend has no filesystem, shell, shortcut or notification permission of its own.

## Verification

| Check | How | Result |
|---|---|---|
| Command-line document, speech, MediaSession, MPRIS, window size across a restart, clean SIGTERM exit (every child process stops), paused restore, single-instance hand-over | `e2e/desktop-integration.mjs` on GNOME Wayland, and under `dbus-run-session -- xvfb-run` | passes on both. Added to CI after the smoke test |
| Existing smoke test | `e2e/desktop-smoke.mjs` | passes |
| Tray menu, Hide/Show, Play from the tray while hidden, labels following playback, Quit leaving no D-Bus names | dbusmenu `Event`/`GetLayout` calls through `busctl` on GNOME (AppIndicator extension) | as described |
| Notification when speech becomes ready while hidden | `dbus-monitor` on `org.freedesktop.Notifications.Notify` | sent |
| No tray library | Sonara run in `bwrap` with `libappindicator3` masked | starts, logs "the system tray is unavailable", exits cleanly on SIGTERM |
| Window growth on Wayland | three relaunches | the size stays the same (the window-state plugin grew it by the header bar and shadow each launch, so it was replaced) |
| `.deb` | `tauri build --debug --bundles deb` with the pinned CLI 2.10.1 | `Exec=sonara-desktop %F` with the five MIME types; `desktop-file-validate` passes |
| Unit tests | `cargo test`, `npm test` | Rust 74 pass (1 ignored), frontend 135 pass, Python 266 (7 skipped) |
| Lint and format | `cargo clippy --all-targets -D warnings`, `cargo fmt --check`, `tsc -b`, `npm run lint` | clean; the three `ReaderPanel.tsx` lint warnings were already there before this work |
| Audit | `cargo audit` against master's lockfile | no new advisories; the new crates are in `THIRD_PARTY_RUST.md` |

## Not verified

- **Wayland global shortcuts through the portal.** The request reaches GNOME (`org.gnome.Settings.GlobalShortcutsProvider` is started), but GNOME asks the user to approve the shortcuts, and nobody has answered that dialog yet. Until then the status reads "Waiting for the desktop to confirm the shortcut…".
- **Native global shortcuts** (X11, Windows, macOS). They compile, but no key press has been tested.
- **Drag and drop.** The handler is unit-tested; a real drop has not been simulated.
- **Launch at login.** Neither the autostart entry nor a real login has been tested.
- **Windows and macOS** entirely: the tray, notifications, file associations, `RunEvent::Opened`, and the Windows-only code. `cargo clippy --target x86_64-pc-windows-msvc` could not run on this host (no `llvm-rc` for the resource compiler).
- **KDE and other trays**, and GNOME without the AppIndicator extension, where the tray is not shown at all.
