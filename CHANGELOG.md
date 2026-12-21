# Changelog

This file records notable user-facing changes. The `v1.0.0` GitHub release exists but has no installer assets. Historical implementation notes and validation evidence remain in `docs/TESTING.md` and `docs/ROADMAP.md`.

## Unreleased

### Fixed

- In the Linux AppImage, Import document did nothing. The AppImage puts its own libraries first on the library path, and the file dialog (Zenity) inherited that path and crashed as it started; Sonara took the crash for a cancelled dialog. File dialogs now start with the desktop's own environment, and a dialog that fails is reported as an error instead of a cancel. The same applied to choosing a model file or `llama-server`. The `.deb` and macOS builds were not affected.

## v2.2.2 - 2026-12-04

No v2.2.1 was released.

### Added

- Every passage is checked after it is spoken. Audio that is silent although the passage has words, or far too short for them, is made again once; if it fails again, the passage shows an error (with Retry and Skip) instead of playing with words missing. Audio that is clipped or has a silence of more than 3 seconds is also made again once, and the better of the two takes is kept.
- `--sentence-pauses punctuation` (CLI, experimental) gives Piper a longer pause after a question or an exclamation than after a statement inside a passage, instead of the same pause after every sentence. It stays off by default until the blind listening comparison prefers it (`listening_eval.py --corpus narration --pause-arm`).
- A pronunciation dictionary in Settings → Pronunciation (and `--pronunciations FILE` on the CLI): teach the voice names and unusual words, for every language or one. Only the spoken text changes, and the narration preview marks each word your dictionary replaced.
- Engine settings in Settings: Piper's tempo, voice variation and rhythm variation (and the speaker of multi-speaker voices on the CLI); Kokoro's pauses after sentences and commas and how it joins long passages. Each engine keeps its own values, and the defaults are the voice's own. `sonara.py controls` lists them as JSON. Measured effects are in docs/BENCHMARKS.md section 8.
- `--sentence-pauses punctuation` now also works with Kokoro, and both engines show it in Settings.
- Kokoro can speak short neighbouring passages, such as list items or short lines of dialogue, in one request so they sound connected instead of like separate recordings (Settings → Kokoro settings → Short passages; experimental, off by default). Read-along and seeking still follow each passage.
- Each passage carries a prosody plan: sentence type, dialogue and speaker, delivery, emphasis, pace and context. Engines only use the pauses from it for now; the rest is recorded for later work.
- A fixed evaluation corpus (`narration_corpus.py`) with headings, a list, dialogue, hesitation, numbers, names, questions and long narration, and `narration_eval.py`, which measures speaking rate, pauses, level, clipping, retries and take-to-take variation on it. Its baseline for every installed voice is in docs/BENCHMARKS.md.

### Changed

- Passages are matched by loudness as the ear hears it (K-weighted, as in ITU-R BS.1770) instead of by RMS level. Kokoro voices were about 1 dB quieter than Piper voices; all voices are now within about half a decibel. Cached speech is made again once, because the finished audio changed.
- Listening comparison packs (`listening_eval.py`) are matched to −23 LUFS integrated loudness instead of whole-clip RMS, so no engine is played louder than another. The facilitator key records each clip's loudness (`gain_db`, `loudness_lufs`; `rms_gain_db` is gone). `narration_eval.py` reports integrated loudness.

- Piper reads punctuation the way a reader would. A "..." in the middle of a sentence, a dash between words and a parenthetical aside now get a pause; Piper used to run "I... I" together and drop brackets without a break. Kokoro, which already pauses at them, is unchanged. Bullets such as "•" and "▪" are no longer read aloud.
- In PDFs, Word documents and EPUBs, short title-like lines and numbered headings are spoken as headings, and lines starting with a bullet or "1." as list items, even when the file did not mark them, so they get the matching pauses.
- The narration preview shows the text the selected engine will be given; it used to show Piper's even with Kokoro selected.
- Cached speech is made again once, because the spoken text of some passages changed.

### Fixed

- Stopping Kokoro takes effect at once instead of after the passage it is reading, for anything that runs Kokoro in the same process (the desktop app already stopped it at once).
- Kokoro no longer grows in memory while it reads. It went from about 0.9 GiB to 1.6 GiB over an hour of speech; it now stays at about 0.85 GiB, at the same speed.
- Piper voices whose configuration sets its own tempo (`length_scale`) were read at the default tempo instead.
- A malformed request stopped the Piper speech worker with an internal error instead of reporting it and carrying on.
- The assistant's embedded model crashed on most computers. The installers compiled llama.cpp for the build server's processor, including AVX-512 instructions that most laptops and many desktops lack, so the assistant stopped with "Sonara's local LLM worker exited without a response" as soon as it loaded a model. It is now built for a fixed baseline (AVX2 on x86_64), and the Linux build fails if AVX-512 code appears again.
- Markdown documents are read by their Markdown structure. The reading view showed the markup: `#` before headings, a list whose items had no blank lines between them as one line with its dashes, `**` and link syntax. A title-cased line such as a byline could become a heading. Now each heading, list item, quote and table row is its own passage, headings come only from `#` or underlines, and the text is shown and spoken without markup. Plain text files are unchanged.

## v2.2.0 - 2026-12-03

Sonara behaves like a desktop application. Verified on Linux (GNOME, Wayland); see docs/DESKTOP_INTEGRATION.md for what has not run yet.

### Added

- A tray icon with playback controls, the open document, and Quit. Closing to the tray is available in Settings → Desktop, and off by default.
- Open documents from the file manager (Open With and file associations for PDF, EPUB, DOCX, Markdown and text), from the command line, or by dropping them on the window. A second launch hands its file to the running Sonara.
- Notifications when speech is ready or failed, when a voice download ends, and at the end of a document, only while Sonara is not in front.
- Optional global shortcuts, off by default. On Wayland the desktop asks you to confirm them.
- Optional launch at login, off by default, starting in the tray.
- The OS media controls (MPRIS on Linux) show the document and passage and control playback.
- F11 toggles full screen.
- The reading view shows headings, lists, quotes and tables as such, and has a Contents outline (Alt+↓ and Alt+↑ move between headings).
- PDFs are read page by page, with a Go to page box, and can be shown as the original pages, drawn on this device, with the passage being read outlined. Click a paragraph on the page to listen from it.
- Settings → Memory shows what Sonara and the programs it started hold in memory, and how much is free (Linux).
- The assistant says where your question goes: "Answered on this device", or the server that receives passages from the document with each question.
- Settings → Speech models shows each model's terms before you download it.
- About shows the installed version.
- While speech is being prepared, Sonara does not start llama-server or load an embedded model that would not fit in the free memory, and says how much it needs (Linux).

### Changed

- John is the default voice, and Ryan and Lessac are no longer offered for download: their training data is licensed for non-commercial use only (docs/MODEL_LICENSES.md). An installed Ryan or Lessac keeps working and is labelled non-commercial.

- Windows installers bundle Tesseract 5.5.5 (from pinned MSYS2 packages) instead of 5.5.3, which has security advisories. This removes the blocker on Windows releases.
- The release workflow builds an unsigned Windows installer again; SmartScreen would warn on first run (choose More info → Run anyway). The v2.2.0 Windows installer was not published: the installed app failed its automated install check.

- Preparing a long document costs the same per passage at the end as at the start: progress is appended to a log instead of rewriting the whole manifest after each passage (17 GB of writes for a 3,000-passage book before).
- The Piper voice worker no longer grows while it works (about 590 MiB, against 850 MiB and rising after 300 passages).
- The progress bar fills with the passages ready instead of sliding for the whole run, which kept a fifth of a core busy redrawing the window.
- Word highlighting with estimated timing (the stock Piper voices and Kokoro) is off until you turn it on, and the button says the timing is estimated. Voices that report word timing still highlight words by default.

### Fixed

- The window opens at the size and state it was closed in.
- Logging out or `kill` no longer leaves Sonara's work unsaved: SIGTERM, SIGINT and SIGHUP stop the workers and save the window, as closing does.
- The player no longer shows Play during the pause between passages, and pausing there holds the rest of the pause.
- Reading pauses when the headphones or other output device go away, instead of carrying on through the speakers, and when the computer goes to sleep (Linux). It stays paused afterwards.
- If Sonara closes while preparing speech, the next launch offers the document again, reusing the passages already made and keeping your place.
- Retrying a passage after an error continues from where it stopped.
- A document opened from the file manager while a previous session is restored is no longer replaced by that session.
- Turning on launch at login failed on accounts that had no `~/.config` folder yet.
- Release builds of the AppImage could fail to repackage with current appimagetool, which refuses the bundle's unreadable (0700) directories.
- Security: a web page loaded into Sonara's window could have used Sonara's commands, including reading the open document. Commands now answer only Sonara's own pages, and the window can no longer be navigated away from Sonara.
- Sonara's data directory (document text, audio, library) is private to your account; it was readable by other accounts on systems with open home directories.
- Quitting (or SIGTERM) just as a speech job ended could hang Sonara: updating the tray held a lock the quit was waiting for.

## v2.1.0 - 2026-11-29

The reading view follows the spoken word, and the assistant writes its answers as you watch. Linux x86_64 and macOS Apple Silicon; Windows installers are still not built. No data migration: 2.1 reads 2.0 data as it is.

### Added

- The reading view highlights the word being spoken inside the spoken passage. Piper voices exported with phoneme alignments give real word times; other voices, including the stock Piper voices and Kokoro, get an estimate from word length and pauses at punctuation (the "Highlight words" button says when). The button turns it off. Documents prepared before this version show the passage only, until they are prepared again.
- Assistant answers and summaries appear as they are written. Stop keeps the part already written.
- Summaries of the open document cite passages, with the same page chips as answers.
- Settings → Storage lists the assistant's embeddings per document and clears one document's at a time. Embeddings left in `~/.cache/sonara/embeddings` by Sonara 1.x are shown, and can be cleared, when there are any.

### Documentation

- System requirements, from measurements of an hour of Piper and Kokoro speech on a full machine and under a two-CPU, 4 GB limit, and of the desktop app with a local assistant (README, the website, and docs/BENCHMARKS.md).
- An inventory of the licences of the Rust crates the app ships (docs/THIRD_PARTY_RUST.md), checked in CI.

### Fixed

- A `llama-server` that Sonara runs no longer outlives Sonara if it crashes. On Linux it is stopped by the system when Sonara exits; on every platform Sonara records the servers it starts and stops any still running at the next launch.

## v2.0.1 - 2026-11-28

The first published 2.0 release; v2.0.0 was tagged but never published (see below). Sonara 2.0 starts playback after the first passage instead of after the whole document, and makes the assistant cite the document it reads. Linux x86_64 and macOS Apple Silicon only; Windows installers are still not built.

**Before upgrading:** the first launch converts your library to a new layout, and Sonara 1.x cannot read it, or reading positions saved by 2.0. Your old library is kept as `library.json.v1.bak` in Sonara's data directory (on Linux `~/.local/share/com.sonara.reader/`). Copy it back over `library.json` if you return to 1.x.

### Breaking

- Desktop data moves to a version 2 layout (see docs/CONFIGURATION.md, "Desktop data layout"). The first launch upgrades Sonara 1.x data once: the library is converted and the original kept as `library.json.v1.bak`, the audio cache moves to `audio-cache/`, and the last session is kept if all of its audio is present. The upgrade is one-way: Sonara 1.x shows an empty library on upgraded data.
- The CLI no longer writes a browser player (`index.html`). `sonara.py read` produces the passage WAVs, `speech.wav` and `audio_chunks.json`; listen in the desktop app.
- The `audio_chunks.json` manifest is schema 2. Every manifest carries `total_units`, `completed_units` and `complete`, and `page_count`.

### Added

- Assistant answers cite the document. Each `[Passage N]` in an answer becomes a chip showing the page (PDF) or section (other formats); its tooltip shows the cited text, and clicking it opens the reading view at that passage, highlighted, with "Listen from here". Only passages the model was actually given can be cited; any other label stays plain text.
- A Stop button ends an assistant answer in progress. The worker stops with it (an embedded model unloads) and the next question starts a fresh one.
- API keys are saved in the system keychain (macOS Keychain, Windows Credential Manager, or the Secret Service on Linux) and survive restarts. The webview no longer holds a key after you save it. Where no keychain is available, Settings says the key is kept for this session only.
- Settings → Storage shows the size of the audio cache, the assistant's embeddings and the current session, and clears either cache.
- The llama.cpp provider can run `llama-server` for you ("Let Sonara run llama-server"). Sonara starts it on a free loopback port with the chat GGUF you choose, and a second instance with `--embeddings` for an optional embedding model. It waits until the server is ready, restarts it if it exits (at most twice a minute, then reports the failure with the server's output), and stops it when Sonara closes. `llama-server` is not bundled: Sonara uses the one on PATH, or one you choose.
- The reading view marks where each PDF page begins.
- Listening starts as soon as the first passage is ready, instead of after the whole document is synthesized. The player shows how many passages are ready and an estimated total length. If playback catches up with synthesis, it waits for the next passage ("Preparing passage N…") instead of stopping. A saved position in a passage that is not ready yet is held and resumed when that passage arrives. When synthesis finishes, playback carries on where it is. Cancelling returns to the document that was open before.

### Changed

- The assistant reads the open document itself instead of receiving its text from the webview, so passages keep their block and page. Long blocks are split at sentence ends, and a passage never spans two pages.
- The assistant's embedding cache moves into Sonara's data directory (`embeddings/`), unless `SONARA_CACHE_DIR` is set. Embeddings in the old `~/.cache/sonara/embeddings` are no longer used and can be deleted.
- Cancelling synthesis lets the Python worker shut down cleanly (it now handles SIGTERM), so its speech engine closes and unfinished passages are removed.
- Each synthesis run writes to its own directory. Cancelling or failing a run no longer leaves a partial manifest behind or leaks the previous session's audio, and the session you were listening to stays intact while a new document is prepared.
- The desktop app no longer writes the combined `speech.wav`, halving the disk used per session. The CLI still writes it; `--no-combined-audio` turns it off, and `--cache-dir` sets the synthesis cache directory.
- Saved positions record the passage's narration unit as well as its number, so a position survives a re-synthesis that renumbers passages.
- A library or reading position saved by a newer Sonara is refused instead of being silently replaced.

### Known limitations

- `llama-server` is not bundled. The managed mode uses the one on PATH or one you choose, and it is not stopped if Sonara crashes.
- Assistant summaries do not carry citations yet.
- Minimum and recommended hardware for 2.0 are not published. The memory profile and the low-end streaming run in the 2.0 plan have not been done yet.
- macOS builds are signed ad hoc unless the Apple notarization secrets are set (see docs/RELEASE_PROCESS.md).

### Security

- Updates the Rust crates `cookie` to 0.18.3 (RUSTSEC-2026-0594, private cookie nonces can repeat in processes that fork) and `url` to 2.5.9 (RUSTSEC-2026-0592, stack overflow in `Url::origin()` on nested `blob:` URLs). Both come in through Tauri.

## v2.0.0 - 2026-11-27 (not published)

Tagged, but no installers were published: the packaging run stalled, and its lockfile contained the two advisories fixed in v2.0.1. v2.0.1 replaces it with the same changes.

## v1.0.10 - 2026-11-17

### Added

- Settings → Speech models downloads the supported Piper voices (Ryan, Lessac, Bryce, John) and Kokoro, which installers do not include. Each file comes over HTTPS from a fixed upstream revision, is capped at its published size, and is installed only after its pinned SHA-256 matches; a download can be cancelled, and a cancelled or failed download leaves nothing behind. The voice list updates when a voice is installed. Downloads happen only when you press Download (see docs/PRIVACY.md).

### Changed

- The desktop interface is redesigned: warm graphite surfaces with one amber accent, plainer wording, a reading view set in Newsreader with the spoken sentence highlighted in amber, and a passage strip that shows progress in the Continue card and the player. Icons now come from one set (lucide) at consistent sizes, and the Inter and Newsreader fonts are bundled with the app. The light theme uses the same palette.
- Short documents show their length in seconds instead of "0 min".

### Fixed

- `models/piper/README.md` listed the wrong size for the Ryan model; it is 63,201,294 bytes.

## v1.0.9 - 2026-11-16

This release ships the v1.0.8 AppImage fixes (no libwayland crash on newer GPU drivers, bundled GStreamer plugins for audio).

### Fixed

- The Linux build installs `desktop-file-utils`, which `appimagetool` needs to repack the AppImage.

## v1.0.8 - 2026-11-16

The v1.0.8 release has no installers; repacking the AppImage failed on the build runner, which lacked `desktop-file-validate`. Fixed in v1.0.9.

### Fixed

- The Linux AppImage crashed at startup on newer systems (seen on Ubuntu 26.04 with an NVIDIA driver under Wayland). It bundled the build machine's `libwayland-client`, which the system GPU driver's EGL library called into. The release build now removes the bundled Wayland libraries so the system's are used, and the install check fails if they come back. The `.deb` was not affected.
- Audio did not play in the Linux AppImage on newer systems ("GStreamer element appsink not found"). The AppImage bundled GStreamer's core libraries but none of its plugins, and the older core cannot load the host's newer plugins. It now bundles the plugins it needs, and the install check verifies they are there.

## v1.0.7 - 2026-11-16

### Fixed

- The release install checks failed on correct installers. On Linux the check looked for the bundled runtime under a `resources/` folder (Tauri installs it at `/usr/lib/Sonara/sonara/`), started the extracted AppImage without its `AppRun` launcher, and removed the package by the wrong name (`sonara`, not `sonara-desktop`); a missing part now fails with a message. On macOS the check installed the app under `/var`, a symlink, and Tauri will not start from a path that contains one.

## v1.0.6 - 2026-11-16

The v1.0.6 release has no installers; its installers built, but the install checks fixed in v1.0.7 failed on them.

### Changed

- macOS installers are built for Apple Silicon only. The Intel (x86_64) target is removed from the release matrix, the asset checks, the CI staging job and the download page; the pinned onnxruntime 1.31.0 has no Intel macOS wheel.

### Fixed

- The macOS build no longer fails in `security import` when no Apple signing secrets are configured. Empty signing variables are no longer passed to Tauri.
- Releases can publish without Apple Developer credentials. The macOS app and its bundled tools are then signed ad hoc (Apple Silicon will not run unsigned code), the install check skips only the Gatekeeper and notarization checks, and the release notes explain how to open the unnotarized app. With the `APPLE_*` secrets set, signing and notarization stay mandatory.

## v1.0.5 - 2026-11-16

The v1.0.5 release has no installers; its macOS builds failed on code signing and on the Intel onnxruntime wheel, both addressed in v1.0.6.

### Fixed

- macOS installer builds no longer hang. Staging Poppler and Tesseract used `dylibbundler`, which could not resolve Homebrew poppler's `@rpath` library and waited on stdin until the job timed out. It now gets Homebrew's library directories to search, and fails at once if a library still cannot be found. A CI job runs this staging on both macOS runners for every push.

## v1.0.4 - 2026-11-16

The v1.0.4 release has no installers; its macOS builds hung on the tool staging fixed in v1.0.5.


### Fixed

- AppImage builds failed because no app icons were configured; the only icon was a 128 px placeholder. Sonara now has a full icon set (PNG sizes, `.icns` for macOS, `.ico` for Windows) made from the sound-wave mark the website uses.

## v1.0.3 - 2026-11-16

The v1.0.3 release has no installers; its AppImage build failed on the missing icons fixed in v1.0.4.


### Fixed

- Installers can be built again: the bundle category `AudioVideo` is not one Tauri accepts, and every installer build stopped with "invalid category". It is now `Productivity` (Linux menus list Sonara under Office).

## v1.0.2 - 2026-11-16

The v1.0.2 release has no installers; its build failed on the bundle category fixed in v1.0.3. Everything below ships in v1.0.7.


### Security

- `get_document_text` no longer accepts a file path from the frontend; it reads only the selected document or Sonara's own output, capped at 16 MiB.
- LLM HTTP providers require `https` (plain `http` only to localhost), reject unknown providers, and do not follow redirects.
- The OCR cache moved from a shared temp directory to a private per-user directory, with symlink-safe atomic writes.
- Release signing secrets are scoped to the steps that sign; the Windows PFX password is no longer passed on the `signtool` command line.
- Updated `plist`/`quick-xml`, `time`, and `tokio` in `Cargo.lock` to clear RustSec advisories.
- The local audio server serves each connection on its own thread (at most 8 at once, then `503`), so a stalled client no longer blocks playback. It streams files instead of buffering up to 64 MiB, keeps running after transient accept errors, and compares the access token in constant time.
- Piper voices whose IDs are in the pinned table (`models/piper/README.md`) are refused if their model or config does not match the published SHA-256. Voice names are validated in Python as well as Rust, so `--voice ../x` cannot reach a path outside the model directory.
- Workers can no longer outlive Sonara. On Windows every Python worker (synthesis, preview, LLM) runs in a Job Object that kills its whole tree when Sonara stops or crashes; Unix already used process groups. Every worker also watches its parent (`parent_watch.py`) and stops its process group if Sonara disappears without cleaning up, for example after a crash under `panic = "abort"`.
- The LLM worker now starts with a cleared environment, like the synthesis worker. Only proxy and CA-bundle variables are passed through, for remote providers.
- Each release target publishes a CycloneDX 1.6 SBOM (`Sonara-<platform>-<arch>.cdx.json`). It lists the Rust crates for that target, the bundled frontend packages, the frozen Python distributions, the pinned Piper voices and the staged Poppler and Tesseract versions. Every release file (installers, SBOMs, checksums) gets a signed GitHub build provenance attestation; check one with `gh attestation verify <file> --repo <owner>/Sonara`. The release fails if a target's SBOM is missing.
- Removed `diskcache` (CVE-2025-69872 / PYSEC-2026-2447: unsafe pickle loading, no fixed release) from every install path instead of ignoring the advisory. llama-cpp-python is installed with `--no-deps` and its other dependencies are pinned directly. `llama_runtime.py` supplies a disabled stand-in, so a llama.cpp disk cache can never be created. The release build fails if diskcache is present, and the packaged runtime's self-check fails if it is bundled.

### Fixed

- Remote LLM providers can authenticate from the Assistant; the API key is shared in memory with Settings and still never persisted.
- Scanned PDFs are OCRed page by page in packaged builds instead of silently reading only page 1 (`pdfinfo` is not bundled).
- Sentence splitting is linear time; an 80 KB paragraph took about 20 s and now takes 0.03 s.
- An unresponsive LLM worker is stopped after 300 s, and closing the app no longer waits on an in-flight request.
- Keyboard shortcuts ignore Ctrl/Cmd/Alt combinations and focused controls, and do not fire behind open dialogs. Dialogs trap focus, restore it on close, and Escape closes only the topmost one.
- A restored passage loads even when the player's audio element mounts after progress is restored. Before, playback could stay empty after reopening the app; the desktop E2E test found it in about one run in six.
- A saved Kokoro voice is no longer replaced by a Piper voice when the Piper voice list loads.

### Added

- The library is kept by the desktop backend (`library.json` in app-local data, up to 50 documents) instead of WebView storage. Library and history rows can reopen a document. Sonara selects the original file again and prepares it, mostly from the audio cache, and saved progress is restored. A moved or deleted file is shown as unavailable. The frontend refers to documents only by hash and never sees or supplies their paths. The old localStorage history had no paths and is discarded.
- DOCX footnotes and endnotes are read after the body. Text inside content controls, tracked insertions, and nested tables is no longer dropped, and hidden (`w:vanish`) text is skipped.
- Markdown files are read with Markdown structure: `#` and underlined headings, list and quote markers, emphasis, inline code, and link syntax are not spoken.
- OCR pages with low recognition confidence (under 60%) are reported in the extraction notes.
- Read-along: the reading view highlights the passage being spoken and turns pages with it (switch off with Follow along). Each paragraph has a button to start listening there. Sessions prepared before this update show the text without highlighting until they are prepared again.
- Kokoro speaks British English, Spanish, French, Hindi, Italian, Brazilian Portuguese and (experimental) Mandarin as well as US English. The voice sets the language; Settings lists 49 voices grouped by language. Japanese voices are not offered, because Kokoro's Japanese needs a G2P that Sonara does not ship.
- The assistant retrieves relevant passages for every provider, not only the HTTP llama.cpp server. Keyword ranking (BM25) runs on the device for all providers; with a local embedding server it is fused with vector ranking. Answers cite passages as `[Passage n]`. Embedded models get a context budget that fits their window.
- Summaries, takeaways and explanations of long documents cover the whole document: sections are summarised and then combined (up to 8 sections within 4 minutes), instead of reading only the first 6,000 characters. When sections had to be skipped, the summary says how much it covers.
- `retrieval_eval.py` measures retrieval quality (recall@k, MRR) on a bundled labelled set or your own document; results are in `docs/BENCHMARKS.md` §7.
- `listening_eval.py` can add a Kokoro arm to the blind listening pack (`--kokoro-dir`), and `listening_eval.py analyze` reads completed rating sheets and reports per-condition scores with listener-level bootstrap intervals, paired differences against the default Piper voice, and preference shares.
- A WebDriver end-to-end test (`e2e/desktop-smoke.mjs`, run in CI) drives the real desktop app. It reopens a document from the library, prepares speech with Piper, plays the first passage from the audio server, and checks the read-along highlight.

### Removed

- The "AI Polish" narration toggle and badge, and the unused `llm_enhance_script` command behind them. Nothing applied its output.
- The `ui/` static prototype, its test, and the unused `@tauri-apps/api` dependency.

### Changed

- EPUB extraction skips `script`, `style`, `head`, `template`, `noscript`, and ruby annotations, and marks `epub:type` footnotes and endnotes as footnotes.
- Plain-text headings need evidence (a numbered heading, title case, or all caps without end punctuation). List items are no longer read as headings.
- Table rows made only of `|` separators no longer fail narration.
- The audio cache computes each chunk's key once and prunes at the start, every tenth of the cache budget, and at the end of a run, instead of scanning the cache after every chunk.
- `src-tauri/src/lib.rs` is split into `audio_server`, `library`, `llm_rpc`, `pickers`, `runtime`, `session`, and `voices` modules. The frontend player and settings moved out of `useSonara` into `useAudioPlayer` and `useSpeechSettings`.
- Narration ruleset `rules-7`: Chinese and Japanese full stops (`。！？`) and the Devanagari danda (`।`) end sentences, and Han and kana characters count as words when bounding a passage. A Chinese paragraph is no longer one passage several minutes long. Audio prepared with `rules-6` is prepared again.
- Narration reads more text correctly (ruleset `rules-6`):
  - Titles and reference abbreviations ("Dr.", "St.", "Fig. 3", "pp. 10-12", "Jan. 5") no longer make the voice pause mid-sentence.
  - Years and decades are read as years ("the 1990s" was "one thousand nine hundred ninety seconds"), and "ranked 3 in" is no longer "three inches".
  - Currency, times, number and year ranges, fractions, Roman numerals after "Chapter"/"World War"/regnal names, and a small technical-term lexicon are now spoken.
  - Previously generated audio and saved progress are invalidated.
- Synthesized audio is finished before playback. Edge silence is trimmed, speech level is matched across voices (−18 dBFS, peaks capped at −1 dBFS; raw Piper audio peaked at full scale), and chunks fade in and out.
- Pauses and the `less`/`more` variation presets are tuned per voice from measurements (`docs/BENCHMARKS.md` §6). Slower voices get proportionally longer pauses. The exported `speech.wav` now contains the planned pauses between passages.
- OCR is bounded to 500 pages and 30 minutes per document, and oversized pages are rendered at reduced resolution.
- CI runs Python on 3.12 and 3.14, `cargo clippy -D warnings`, and npm/pip/cargo dependency audits. GitHub Actions are pinned to commit SHAs.
- The release workflow defaults to Linux and macOS (`unix`), builds the named tag, and writes per-target checksum files.

- Added bounded ZIP-member and expanded-text limits for DOCX and EPUB extraction.
- Removed unused remote Google Fonts origins from the desktop Content Security Policy.
- Changed the license for Sonara's original project code and documentation to GPL-3.0-only.
- Added a GitHub Pages workflow that publishes the independent `site/` directory.
- Made the OCR page-count test independent of whether Poppler's `pdfinfo` is installed and prepared Python for Rust worker tests in CI.
- Added contributor, support, security, development, configuration, privacy, testing, and release guidance.

## v1.0.1 - 2026-10-30

### Added

- Added native GitHub Actions packaging, installed-app smoke checks, and release asset publishing for supported Windows, Linux, and macOS targets.
- Added automatic operating-system and architecture detection, manual platform selection, and latest-release asset lookup to the marketing site's download section.

### Fixed

- Prepared the Tauri resource directory during Rust CI so tests work from a clean checkout.

When preparing a release, summarize shipped changes here under the actual version and date. Do not treat this unreleased section as a published release.
