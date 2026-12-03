# Decisions

## 2026-10-28: Embedded llama.cpp inference in a supervised worker

Add `embedded_llama_cpp` as a new provider using the lazy `llama-cpp-python` binding, following Amadeus-chat's direct `Llama(model_path=...)` pattern. Keep `llama_cpp` as the existing HTTP server provider so saved configurations retain their meaning. A single Python manager owns one model instance, serializes requests, reads chat formatting from GGUF metadata via llama-cpp-python's default selection, and unloads after an adjustable idle timeout. Tauri owns one long-lived JSON-lines worker process and shuts it down on application close; this keeps prompts out of process arguments and avoids loading weights at app startup.

Keep `llama-cpp-python` optional and pinned separately from the default Piper requirements because it includes native code with OS/Python-specific wheel and build behavior. Do not bundle model weights or runtime until packaging and license obligations have been reviewed. Embedded mode does not assume the chat model supports embeddings. Until a separate direct embedding model path is designed and tested, pass bounded document context directly; keep the existing embeddings endpoint behavior only for legacy server-based llama.cpp configurations. Embedded inference never falls back to HTTP or cloud providers.

## 2026-10-27: Piper defaults, reversible narration, and listening evaluation

Leave Piper `noise_scale` and `noise_w_scale` unspecified in the default worker request so the selected voice config supplies its own synthesis defaults. Optional `less`/`more` profiles are relative experiments (0.85×/1.10×, capped at 1.0); retain voice defaults unless a blinded, loudness-matched listening evaluation demonstrates a clear improvement. These parameters describe generator noise and phoneme-width variation, not pitch or emotion.

Keep source text and source offsets immutable. Apply conservative English abbreviation/unit normalization only to `spoken_text`, with ISO date and numeric citation expansion separately opt-in. Expose a preview of the planned spoken text. Refine only inter-unit pauses from punctuation and block structure; do not introduce per-sentence prosody changes without listening evidence.

Add a repeatable blind comparison pack with randomized IDs, a broader corpus, RMS level matching, and a separate facilitator key. Treat the pack as an evaluation protocol, not a quality result. Kokoro figures in the existing benchmark remain estimates until run and listened to on Sonara's target hardware.

## 2026-10-25: Bootstrap with local CLI adapters

The repository was empty and the environment provides Poppler but no Tauri CLI, pnpm, or installed TTS runtime. Start with a Python standard-library orchestrator and external Poppler/Piper processes so the PDF-to-audio contract can be exercised without inventing inference or fetching large model artifacts. This is a temporary bootstrap, not a decision to displace Rust as the application core.

## 2026-10-25: Piper as first integration target, not selected quality winner

Piper provides a straightforward local CLI and voice files can be installed separately. The currently maintained upstream is GPL-3.0-or-later; per-voice licensing varies and must be checked. The Lessac medium model was rejected for setup because its cited dataset licence is research-only. The John medium voice is the example selected for local testing because its card reports LibriVox public-domain recordings. Do not bundle Piper/voice assets until licensing is reviewed. Benchmark Kokoro before any default-engine decision. No model has been downloaded automatically.

## 2026-10-25: Poppler for initial PDF extraction

`pdftotext -layout` is already installed and avoids a heavyweight Python PDF dependency. Preserve its output and fail visibly. Layout text is a first-pass extraction; multi-column ordering and scanned-page OCR remain limitations.

## 2026-10-25: Phase 0 repeatable integration baseline

Use a small standard-library PDF generator under `tests/fixtures/` rather than adding a PDF-generation package or checking in a binary fixture. Keep Poppler/Piper integration opt-in with `SONARA_RUN_INTEGRATION=1`; the ordinary tests stay model-independent while the integration exercises installed tools and local model files without mocks or downloads. Use `TemporaryDirectory` for all generated integration artifacts.

Pin the actually exercised Piper runtime and its ONNX Runtime dependency in one `requirements.txt`; ONNX Runtime is pinned because it is material to inference reproducibility even though Piper depends on it transitively. Keep NumPy transitive because Sonara does not use it directly. Record model hashes and upstream revision in `models/piper/README.md`; keep weights ignored and selectively allow this provenance document.

The generated HTML reports when local-file browser policy prevents progress storage. Browser behavior could not be verified in this environment: cached Chromium revisions 1228, 1243, and 1247 plus Playwright were present, but all browser binaries failed because the environment denied Crashpad/sandbox operations; Firefox and Brave failed under Snap confinement; WebKitGTK could not connect to a display, including Xvfb. Phase 0 remains incomplete until the browser checklist in `docs/TESTING.md` is run in a usable browser.

**Superseded in 2.0:** the CLI's HTML player was removed; playback and saved progress live in the desktop app.

## 2026-10-25: Phase 1 PDF source mapping with Poppler bbox output

Use the existing Poppler binary's `pdftotext -bbox-layout` output as the PDF adapter's source of text blocks and page/point coordinates. It emits block, line, and word boxes without adding a Python PDF parser; the standard-library XML parser is sufficient for this output. Keep the old `-layout` extraction as a comparison baseline and compatibility text behavior. The generated corpus passed exact expected-text/order/page checks and token-order comparison against `-layout`; two-column and side-by-side table-like cases are flagged for review. Extraction now caps PDF input at 100 MiB, bbox output at 32 MiB, diagnostics at 1 MiB, and execution at 60 seconds.

Do not add PyMuPDF to the runtime now. Its official [`Page.get_text("dict")` API](https://pymupdf.readthedocs.io/en/latest/faq/index.html) exposes blocks, lines, spans, fonts, and bounding boxes, but no local install was available and package index access failed. The current Poppler contract satisfies this phase's tested location needs; PyMuPDF remains an independent comparison candidate if corpus failures show missing value. Its [official licensing page](https://pymupdf.readthedocs.io/en/latest/about.html) describes AGPL and commercial licensing, so that review is a real distribution cost.

Block kinds (`heading`, `list_item`, `quote`, `footnote`, `paragraph`) are hints with an explicit `kind_source`, not PDF semantics. A PDF exposes visual/text cues but generally lacks reliable semantic tags; do not use these heuristic labels as truth without review.

## 2026-10-25: Deterministic narration planning contract

Keep Phase 2 as a standard-library Python module over immutable document blocks. Represent each spoken unit with a block ID and exclusive source offsets, and retain exact source text independently from whitespace-normalized or pronunciation-adjusted `spoken_text`. Require contiguous full block coverage and fail unmatched/overlapping pronunciation rules explicitly. Use deterministic punctuation and a finite abbreviation list first; expose structural labels and pause durations as hints only. Record out-of-scope/ambiguous text in a plan note. At Phase 2 completion the CLI was not yet connected; Phase 3 now consumes these units through the persistent adapter.

## 2026-10-25: Persistent Piper worker and mapped chunk stream

Use Piper 1.8.0's Python API in one supervised local worker process per synthesis session. It loads the selected voice once, accepts newline-delimited JSON requests on stdin, and writes each unit's PCM WAV to a temporary file; document text is not placed in process arguments or copied through JSON audio payloads. The Rust boundary is not introduced before there is a desktop core. Terminate the worker to cancel active ONNX inference because the Python synthesis call itself has no cooperative cancellation hook. Yield chunks through a bounded queue with the original narration unit and source offsets. Keep the existing executable override as a one-shot compatibility path, supplying text via a temporary file. Optional caller-configured cache keys include source hash, planner version, model/runtime identity, voice, speed, and unit text/span; eviction is deferred to Phase 4. The CLI currently combines chunks before browser playback, so this decision does not claim live playback.

## 2026-10-25: Phase 4 browser playback artifacts and cache cleanup

Keep playback in the existing generated local HTML page for this phase; do not add a server, Rust audio device layer, or frontend framework. Persist each successfully synthesized passage WAV in a unique run directory and reference it from the versioned JSON manifest; retain the combined `speech.wav` for compatibility. The player owns sequencing, segment/time seek mapping, rate, pause timers, local progress, and explicit retry/skip states. On regeneration, remove only old chunk files explicitly named by the prior manifest and constrained under the selected output's `chunks/` directory. Prune content-addressed cache WAVs by least-recently-used order toward 512 MiB, protecting entries needed by the active synthesis plan; this means the active plan can temporarily exceed the limit. Browser `localStorage` remains best-effort because `file:` origin policy varies. In this environment Firefox cannot launch due Snap confinement, so the code-level checks and real synthesis test do not constitute verified browser playback or saved progress. Synthesis currently finishes before opening the generated player; pause affects browser playback only, not inference.

**Superseded in 2.0:** the CLI's HTML player was removed; playback and saved progress live in the desktop app.

## 2026-10-25: Phase 5 Tauri core and local media boundary

Add a minimal Tauri 2.10.3 crate and static frontend without introducing the Phase 6 React toolchain. Rust owns the selected PDF path, one active worker, current manifest/session state, and versioned per-document progress under app-local-data. Use the existing Python CLI rather than porting extraction or Piper. The frontend receives no filesystem access and no audio bytes via JSON. The first custom `sonara-audio://` media route produced WebKit media error 4 in a user smoke test. Replace it with one ephemeral HTTP listener bound to `127.0.0.1`, protected by a random per-launch token, strict Host check, active-session hash/index validation, canonical chunk-directory containment, bounded range responses, and CSP `media-src` restriction. The listener serves only WAV chunks and stops when the window closes. Spawn the Python process in its own Unix process group and terminate that group on cancel/close. Use a JSON progress file while the app has a single reader session; defer SQLite until there is library/history querying. The standard Tauri dialog crate was absent and crates.io was unreachable during implementation, so this prototype uses installed Zenity and explicitly supports Linux only. Keep Tauri bundling disabled because Python, runtime libraries, model files, and distribution licenses are not packaged/reviewed. Preserve the configured venv Python symlink so Python discovers its site-packages. Six Rust tests and the fast Python suite pass after the media transport change; GUI playback still needs a graphical retest.
## 2026-10-27: Piper defaults, reversible narration, and listening evaluation

Leave Piper `noise_scale` and `noise_w_scale` unspecified in the default worker request so the selected voice config supplies its own synthesis defaults. Optional `less`/`more` profiles are relative experiments (0.85×/1.10×, capped at 1.0); retain voice defaults unless a blinded, loudness-matched listening evaluation demonstrates a clear improvement. These parameters describe generator noise and phoneme-width variation, not pitch or emotion.

Keep source text and source offsets immutable. Apply conservative English abbreviation/unit normalization only to `spoken_text`, with ISO date and numeric citation expansion separately opt-in. Expose a preview of the planned spoken text. Refine only inter-unit pauses from punctuation and block structure; do not introduce per-sentence prosody changes without listening evidence.

Add a repeatable blind comparison pack with randomized IDs, a broader corpus, RMS level matching, and a separate facilitator key. Treat the pack as an evaluation protocol, not a quality result. Kokoro figures in the existing benchmark remain estimates until run and listened to on Sonara's target hardware.

## 2026-11-16: Measured voice profiles, audio finishing, and wider spoken-text rules

**Voice profiles.** Replace the proportional `less`/`more` factors with measured per-voice `noise_scale`/`noise_w_scale` presets. Keep `voice_default` unchanged. Scale planned pauses per voice from measured tempo. The measurements are in `docs/BENCHMARKS.md` §6. They are objective, not listener-validated, so the default profile does not change.

**Audio finishing.** Finish every synthesized chunk before caching:
- trim edge silence to fixed pads;
- match gated speech level with a peak ceiling;
- add short fades.

This removes voice-dependent silence from planned pauses, removes level jumps between voices, and leaves headroom under Piper's full-scale peaks. The finish version is part of the TTS cache key.

**Spoken-text rules.** Extend the English rules only where the bundled espeak-ng front end was observed to misread or split text:
- titles and reference abbreviations, whose periods made Piper start a new sentence;
- context-gated years, decades, ranges, currency, times, fractions and Roman numerals;
- a small case-sensitive lexicon.

Leave numbers that are ambiguous without context ("in 1500 samples", "3:2", "555-1234") for the voice to read. User pronunciation overrides still take precedence over every automatic rule.

## 2026-12-01: Windows Tesseract from MSYS2, and the voices' terms shown before download

Windows installers were blocked because the only Windows Tesseract installers (upstream and UB-Mannheim) stop at 5.5.3, below the 5.5.4 security fixes. Take Tesseract 5.5.5 from MSYS2's UCRT64 packages instead: a lock file pins every package's SHA-256, and only the DLLs `tesseract.exe` imports are staged. Building Tesseract ourselves was rejected: it would add a C++ toolchain, Leptonica and image-library builds to the release, and the result would be no better attested than MSYS2's builds, whose hashes its package database publishes. Using the MSYS2 installer on the runner (`pacman`) was rejected because it resolves versions at build time; the lock makes the Windows bundle reviewable and repeatable.

The model cards for Ryan (RyanSpeech, CC BY-NC-SA 4.0) and Lessac (Blizzard 2013, research licence) restrict use to non-commercial purposes, yet Ryan is the default voice when installed. The download list states each model's terms (`docs/MODEL_LICENSES.md`). Decided 2026-12-02: Ryan and Lessac are no longer offered, and John (public-domain LibriVox data) is the default. Installed copies are not deleted, since they are the user's files and the user accepted their terms; they stay usable, labelled non-commercial, and rank after John and Bryce. Session manifests that predate the recorded voice are still read as Ryan, the voice they were made with.

No updater is added (see `docs/RELEASE_PROCESS.md`, "Updates"): it needs a signing key plan first.

## 2026-12-03: Prepare text per engine, and plan prosody without asking the engines for it

Piper and Kokoro read the same punctuation differently. Measured with espeak-ng's phonemizer, Piper runs "I... I" together, drops parentheses without a pause and pauses unreliably at commas; a spaced em dash is the one mark that gives a reliable break. Kokoro's phonemizer keeps all of these marks and pauses at them. So the spoken text is now prepared per engine: for Piper, a mid-sentence ellipsis, a dash between words and a parenthetical of two or more words become a spaced dash or commas; Kokoro gets the text as written. The narration plan takes an engine argument and the ruleset is `rules-8`. Each rewrite is a reversible spoken-text change with source offsets, like the existing rules, so read-along is unaffected.

The prosody plan (11.B) is metadata with an explicit expression table (`PROSODY_EXPRESSION` in `narration.py`). Neither engine has a control for sentence type, delivery, emphasis or speaker, and changing the text to fake them (capitals, extra punctuation) would also change pronunciation. So only pauses are applied, by Sonara's planned pauses for both engines and by Kokoro's phoneme timings inside a passage; the other fields wait for an engine or a listening result that can use them. It is derived from punctuation and wording alone. No LLM is used: nothing in the plan yet needs one, and an LLM would make the plan, and so the cache key, nondeterministic.

The user pronunciation dictionary sits between built-in rules and code-supplied overrides. Overlapping entries resolve to the longest match instead of being refused, because a dictionary is edited over time and must not break reading when two entries overlap; overrides passed by code still refuse overlaps. Entries are scoped by language (all, a language, a locale) and the most specific wins, as the risks in Phase 11 asked.

Engine settings are reported by the engine (`EngineControl`) and rendered generically, instead of a fixed form, because Piper's defaults are per voice and the engines share no controls. An unchanged setting sends nothing, so default cache keys and behaviour are as before.

Grouping short units (11.D) is done for Kokoro only. Piper's runtime synthesizes sentence by sentence whatever it is given, so a longer request gains no context there. Kokoro groups are cut apart in the longest measured silence between the units, not at the phoneme timings, because the audio runs 60 to 70 ms ahead of the timings and a cut at the timing split a word. It is off by default until listeners prefer it, as are the punctuation pause style and all engine settings.

## 2026-12-03: Match speech by loudness, not RMS

Finishing matched every unit to −18 dBFS gated RMS. Measured on the Phase 11 corpus with BS.1770-4 integrated loudness, that left Kokoro about 1.2 LU quieter than Piper, an audible step when switching engine, and listening packs matched by whole-clip RMS would have played Kokoro quieter in the Piper/Kokoro study. Finishing now matches K-weighted speech loudness with the existing 10 ms two-stage gate (`finish-2`), and the packs are matched to −23 LUFS integrated. The 10 ms gate is kept for finishing because BS.1770's 400 ms blocks are longer than a short unit; true integrated loudness is used to report results. K-weighting is done with an FFT in numpy rather than adding scipy. The −1 dBFS peak ceiling still wins over the target; no limiter is added, so the rare peaky passage stays a little quiet.

## 2026-12-03: Publish Windows installers unsigned

Since June 2023 certificate authorities issue code-signing keys only on hardware tokens or in hosted services, so the workflow's `.pfx` route cannot be supplied. The hosted options (SignPath Foundation, Certum Open Source, Azure Trusted Signing) need an application, identity checks or a paid account. Until one is chosen, Windows installers are published unsigned, as macOS images already are without an Apple Developer ID: the build warns, the clean-runner install check runs everything except the signature checks, and the release notes say the installer is unsigned, how to get past SmartScreen ("More info → Run anyway"), and how to verify the download against the checksums and build attestation. Setting the `SONARA_WINDOWS_PFX_*` secrets (or replacing that step with a signing service) turns signing and its checks back on with no other change.
