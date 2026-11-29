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
| Command-line document, speech, MediaSession, MPRIS, window size across a restart, clean SIGTERM exit (every child process stops), paused restore, single-instance hand-over, a SIGKILL during synthesis (no orphaned workers; the document is offered again and resumes paused) | `e2e/desktop-integration.mjs` on GNOME Wayland, and under `dbus-run-session -- xvfb-run` | passes on both. Added to CI after the smoke test |
| Existing smoke test | `e2e/desktop-smoke.mjs` | passes |
| Tray menu, Hide/Show, Play from the tray while hidden, labels following playback, Quit leaving no D-Bus names | dbusmenu `Event`/`GetLayout` calls through `busctl` on GNOME (AppIndicator extension) | as described |
| Notification when speech becomes ready while hidden | `dbus-monitor` on `org.freedesktop.Notifications.Notify` | sent |
| No tray library | Sonara run in `bwrap` with `libappindicator3` masked | starts, logs "the system tray is unavailable", exits cleanly on SIGTERM |
| Window growth on Wayland | three relaunches | the size stays the same (the window-state plugin grew it by the header bar and shadow each launch, so it was replaced) |
| `.deb` | `tauri build --debug --bundles deb` with the pinned CLI 2.10.1 | `Exec=sonara-desktop %F` with the five MIME types; `desktop-file-validate` passes |
| Unit tests | `cargo test`, `npm test` | Rust 78 pass (2 ignored), frontend 150 pass, Python 267 (7 skipped) |
| Lint and format | `cargo clippy --all-targets -D warnings`, `cargo fmt --check`, `tsc -b`, `npm run lint` | clean; the three `ReaderPanel.tsx` lint warnings were already there before this work |
| Audit | `cargo audit` against master's lockfile | no new advisories; the new crates are in `THIRD_PARTY_RUST.md` |

## Playback (Phase 2)

| Situation | Behaviour | How it was checked |
|---|---|---|
| The default output changes while playing (headset connected, output switched in Settings) | Playback moves to the new device without a gap | PipeWire null sinks created with `pw-cli` and made default with `wpctl` while Sonara played; `currentTime` kept advancing |
| The output device disappears (Bluetooth headset off, USB unplugged) | Sonara pauses and keeps the position, so the narration does not jump to the speakers. Play resumes on the device that remains | The playing sink destroyed with `pw-cli destroy`; Sonara showed Paused at the same time, then played on the speakers (muted for the test) |
| The element is paused by something other than Sonara | The player, tray and media controls show Paused, and the position is saved. `handlePause` in `useAudioPlayer.ts`; before, only WebKit's route through MediaSession's pause handler kept them right | Native: `audio.pause()` with the MediaSession handler removed. Unit tests |
| The computer goes to sleep while playing | Sonara holds a logind delay inhibitor only while playing, pauses on `PrepareForSleep`, then releases it; it stays paused after waking (`power.rs`, Linux) | Native: the inhibitor appears in `systemd-inhibit --list` while playing and goes when paused; the pause path through the `pause` action. The real sleep signal has not been sent (that needs an actual suspend) |
| Playback with the window hidden in the tray | The pauses between passages are kept: 563–566 ms hidden, 565–584 ms visible, for a planned 520 ms | Gaps between `ended` and the next `playing`, measured on GNOME Wayland |
| A media error partway through a passage | Retry continues from where it failed (before, from where the passage was loaded) | Unit test |
| Sonara is killed or quits while preparing speech | No worker outlives it. The next launch reopens the document with an explanation; preparing it again reuses the finished passages (26 of 40 ready in 0.4 s, against 2.3 s for the first 5) and resumes paused where the listener was. The record (`interrupted-job.json`) is offered once, and cancelling or finishing removes it | `e2e/desktop-integration.mjs` step 6 |
| A document opened at launch when a previous session exists | Shown after the session is restored, instead of being replaced by it. This was a Phase 1 bug the new end-to-end step found | Unit test that fails without the fix; the end-to-end step |

## Reader (Phase 3)

| Area | Behaviour | How it was checked |
|---|---|---|
| Structure | Headings, list items, quotes, footnotes and DOCX table rows are shown as such instead of as plain paragraphs. Heading levels come from the markup the extractor saw: EPUB `h1`–`h6`, DOCX `Heading N` (recorded by `document.py` from this version), Markdown `#` and setext underlines. Headings that PDF and plain-text extraction find only by their look are level 1 | Rust and Python unit tests; screenshots of a DOCX and a PDF made by LibreOffice |
| Outline | Contents lists the headings, indented by level, with page numbers for PDFs, and marks the section being read or shown. Choosing one shows it without touching playback. Alt+↓ and Alt+↑ move between headings. There is no Contents button for a document without headings | Unit tests; screenshots |
| Pages | A PDF is paged by its real pages, with a Go to page box, instead of groups of 28 blocks. Other formats keep sections | Unit tests |
| Original PDF page | Page shows the page itself, drawn on this device by the bundled `pdftoppm` (`pdf_pages.rs`), with the passage being read outlined from the extractor's boxes. A block that starts a passage can be clicked to listen from it. Zoom from 60 to 200 %. The last eight pages drawn are kept in memory. The page is drawn only if the PDF has not changed since it was extracted; otherwise, or if the file has moved, the reader says so and offers the text | Unit tests; `render_pdf_page` against the system Poppler (ignored test); screenshot while playing, with passage 2 outlined in place |
| Word highlighting | Word timing reported by the engine (a voice exported with alignments) is highlighted unless turned off. Timing Sonara estimates (stock Piper voices, Kokoro) is now off unless turned on, and the button says "estimated", as the specification asks not to present invented timing as real. The choice is remembered separately for each kind | Unit tests; the smoke test turns the estimate on and checks the words move forward |

The extracted text of a PDF is still not the PDF: in the sample, detecting headings by line height missed a third-level heading, and Poppler joined two list items into one block. The page view is the faithful one; the text view says it is extracted text.

Not done: the PDF's own bookmarks (no bundled tool reads them; `pdftotext` and `pdftoppm` are the only Poppler tools shipped), tables, figures and equations as structure in the text view (they are visible in the page view), and sentence-level highlighting (no engine reports sentence times; the passage is already the unit that is timed exactly).

## Not verified

- **Wayland global shortcuts through the portal.** The request reaches GNOME (`org.gnome.Settings.GlobalShortcutsProvider` is started), but GNOME asks the user to approve the shortcuts, and nobody has answered that dialog yet. Until then the status reads "Waiting for the desktop to confirm the shortcut…".
- **Native global shortcuts** (X11, Windows, macOS). They compile, but no key press has been tested.
- **Drag and drop.** The handler is unit-tested; a real drop has not been simulated.
- **Launch at login.** Neither the autostart entry nor a real login has been tested.
- **Windows and macOS** entirely: the tray, notifications, file associations, `RunEvent::Opened`, and the Windows-only code. `cargo clippy --target x86_64-pc-windows-msvc` could not run on this host (no `llvm-rc` for the resource compiler).
- **System sleep.** The pause path and the inhibitor are verified; logind's `PrepareForSleep` signal itself has not been received in a test. Windows and macOS do not pause before sleep.
- **Bluetooth hardware.** Device removal was tested with virtual PipeWire sinks, which is what a disconnected headset looks like to the audio server, but not with a real headset, and not with PulseAudio without PipeWire.
- **KDE and other trays**, and GNOME without the AppIndicator extension, where the tray is not shown at all.
