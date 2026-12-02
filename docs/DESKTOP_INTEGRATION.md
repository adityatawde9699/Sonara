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

The frontend's capability is `core:default` and Sonara's own commands, for Sonara's own pages only (Phase 5). Every plugin is called from Rust, and the frontend has no filesystem, shell, shortcut or notification permission of its own.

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
| Unit tests | `cargo test`, `npm test` | Rust 86 pass (3 ignored), frontend 156 pass, Python 270 (7 skipped) |
| Lint and format | `cargo clippy --all-targets -D warnings`, `cargo fmt --check`, `tsc -b`, `npm run lint` | clean; the three `ReaderPanel.tsx` lint warnings were already there before this work |
| Audit | `cargo audit` against master's lockfile | no new advisories; the new crates are in `THIRD_PARTY_RUST.md` |

## Playback (Phase 2)

| Situation | Behaviour | How it was checked |
|---|---|---|
| The default output changes while playing (headset connected, output switched in Settings) | Playback moves to the new device without a gap | PipeWire null sinks created with `pw-cli` and made default with `wpctl` while Sonara played; `currentTime` kept advancing |
| The output device disappears (Bluetooth headset off, USB unplugged) | Sonara pauses and keeps the position, so the narration does not jump to the speakers. Play resumes on the device that remains | The playing sink destroyed with `pw-cli destroy`; Sonara showed Paused at the same time, then played on the speakers (muted for the test) |
| The element is paused by something other than Sonara | The player, tray and media controls show Paused, and the position is saved. `handlePause` in `useAudioPlayer.ts`; before, only WebKit's route through MediaSession's pause handler kept them right | Native: `audio.pause()` with the MediaSession handler removed. Unit tests |
| The computer goes to sleep while playing | Sonara holds a logind delay inhibitor only while playing, pauses on `PrepareForSleep`, then releases it; it stays paused after waking (`power.rs`, Linux) | Native: the inhibitor appears in `systemd-inhibit --list` while playing and goes when paused; the pause path through the `pause` action. The real sleep signal has not been sent (that needs an actual suspend). The user reports that suspend and resume worked in the earlier version they used, which predates this pause-on-sleep handling |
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

## Performance (Phase 4)

Measured first; the numbers are in [BENCHMARKS.md](BENCHMARKS.md), "Desktop performance".

| Area | Found | Changed | How it was checked |
|---|---|---|---|
| Following synthesis | The worker rewrote the whole manifest after each passage and the app re-parsed it every 150 ms: quadratic, 17 GB of writes for a 3,121-passage book | An append-only progress log (`audio_chunks.progress.jsonl`), read from where the last poll stopped; the streaming session is extended in place. The final manifest is unchanged | Rust and Python unit tests (a half-written line, a passage whose audio is not there yet, a replaced log); both end-to-end tests, including the crash and resume |
| Progress bar | The endless sliding bar kept the main thread at 20 % of a core during synthesis | Fills with the passages ready; slides only before the first one | Per-thread CPU from `/proc`: 20 % → 6 % |
| Piper worker | Grew without limit (ONNX Runtime's memory pattern) | Loaded with the memory pattern off | 300-passage runs: flat at 593 MiB, same speed; in the app 590 MiB after 90 s instead of 1,072 |
| Local language models | Nothing stopped a model that does not fit from being loaded while speech was being prepared | Estimated from the GGUF header and `MemAvailable`; refused with the sizes while a speech job runs | Estimates within 5 % of nine measured runs; natively, an 8B model at 65,536 tokens refused during synthesis and started after it, for llama-server and the embedded provider |
| Diagnostics | No view of memory use | Settings → Memory, by role, read when opened | Unit tests; compared with `ps` during synthesis |
| Quit during a speech job | SIGTERM as a job ended hung Sonara (1 run in 4): the tray refresh held its lock while waiting for the main thread, which was waiting for that lock to remove the tray. A Phase 1 bug | The handles are copied out of the lock first, and no refresh runs once Sonara is quitting | 12 runs of SIGTERM at 2–20 s into synthesis: all exited within 0.2 s |
| Reading view, playback, PDF pages, idle | Within budget: interactions 18–89 ms on the 112,000-word book, frames under 50 ms, no growth over repeated use, idle 0 % | Nothing | As in BENCHMARKS.md |

Not done: turning off ONNX Runtime's arena in the low-resource profile (saves 330 MiB but costs 15 % of the speed; not measured on the low-end setup), Kokoro's session options (not installed here), and memory checks on Windows and macOS, which have no `MemAvailable` reading.

## Security (Phase 5)

The audit, what changed and what was checked, is in [SECURITY_REVIEW.md](SECURITY_REVIEW.md), "Desktop boundary audit". In short: Sonara's commands are now checked against the capability, so a page from another origin gets none of them; the window cannot be navigated away from Sonara; the assistant drawer says where document passages go; the data directory is private; `pdftoppm` no longer inherits Sonara's environment. Each was verified in the running app, and both end-to-end tests pass with the commands under the capability.

Not verified: the navigation guard and the command check on Windows (`http://tauri.localhost`) and macOS, and a real link dropped onto the window (the navigation it would cause was tested directly).

## Distribution (Phase 6)

The `.deb` and AppImage were built from this code the way the release workflow builds them (runtime frozen with Python 3.12, app built on Ubuntu 24.04), then installed on a fresh Ubuntu 24.04 container with nothing pre-installed but a virtual display:

- The `.deb` declares `libayatana-appindicator3-1, libwebkit2gtk-4.1-0, libgtk-3-0` and installs with only those. (The release workflow's install check installs these libraries first, so it could not have caught a missing one.)
- `packaging/smoke_installed_linux.sh`, the release install check, passes for both: bundled runtime and tools found, PDF extraction and English OCR work, the AppImage carries its GStreamer plugins and no libwayland, and removing the package keeps user data.
- Started normally with a document (not only the smoke-check mode, which returns before the tray and the rest start), Sonara ran, migrated a new data directory, quit on SIGTERM, and left no process behind.
- The new AppImage also starts and quits on this Ubuntu 26.04 desktop.

Found and fixed: linuxdeploy leaves the AppImage's directories at `0700`. The FUSE mount ignores that (v2.1.0 shipped the same way and runs), but current `appimagetool` builds refuse to package it, so the next release's AppImage step would have failed. `strip_appimage_wayland.sh` now makes the tree readable before repacking.

Windows Tesseract, licences and the updater decision are in `packaging/THIRD_PARTY_RUNTIME.md`, [MODEL_LICENSES.md](MODEL_LICENSES.md) and `docs/RELEASE_PROCESS.md`. Upgrade: the published v2.1.0 `.deb` was installed and run on a clean container, then the new `.deb` was installed over it. Its data directory and settings were kept, a file added to it survived, the new build started on that data, and the directory became `0700`. The v2.1.0 run had created no library or reading positions, so their migration is covered by the storage unit tests, not by this upgrade. Not verified: a Windows or macOS build (they need their runners).

## Not verified

- **Wayland global shortcuts through the portal.** The request reaches GNOME (`org.gnome.Settings.GlobalShortcutsProvider` is started), but GNOME asks the user to approve the shortcuts, and nobody has answered that dialog yet. Until then the status reads "Waiting for the desktop to confirm the shortcut…".
- **Native global shortcuts** (X11, Windows, macOS). They compile, but no key press has been tested.
- **Drag and drop.** The handler is unit-tested; a real drop has not been simulated.
- **Launch at login at a real login.** The entry itself is verified (Phase 7): turning the setting on through the UI writes `~/.config/autostart/Sonara.desktop` with `Exec=<sonara-desktop> --autostart`, and turning it off removes it. This found a bug, now fixed: the autostart library created only the last folder level, so the setting failed with "No such file or directory" for an account without `~/.config`. Logging out and in with the setting on has not been tried.
- **Running on Windows and macOS**: the tray, notifications, file associations, `RunEvent::Opened`, and the platform-only code. The crate builds, lints clean and passes its Rust tests on both in CI (`desktop-other-platforms`, Phase 7), but the app has not been started there.
- **System sleep.** The pause path and the inhibitor are verified; logind's `PrepareForSleep` signal itself has not been received in a test. Windows and macOS do not pause before sleep.
- **Bluetooth hardware.** Device removal was tested with virtual PipeWire sinks, which is what a disconnected headset looks like to the audio server, and not with PulseAudio without PipeWire. The user reports that playback works on both speakers and a real Bluetooth headset; and that turning a real Bluetooth headset off during playback paused Sonara at the same passage instead of moving the narration to the speakers (2026-12-02); pressing play then continued on the speakers, and reconnecting the headset during playback moved the sound to it.
- **KDE and other trays**, and GNOME without the AppIndicator extension, where the tray is not shown at all.
