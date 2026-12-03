# Sonara — Performance and Multi-Voice Benchmark Report

## Resource profile for 2.1 (2026-11-29)

Measured with `packaging/measure_resources.py`, which runs a command and samples its whole process tree: peak resident memory per process role, CPU time, and, from the run's `audio_chunks.json`, when each passage became ready. From those times it replays an uninterrupted listen that starts with the first passage and counts the times the listener would wait for audio (buffering pauses).

**Host:** Intel Core i7-13620H (6 performance + 4 efficiency cores, 16 threads), 22 GiB RAM, Linux 7.0, ONNX Runtime 1.31.0 on the CPU, Piper 1.8.0 (`en_US-ryan-medium`), kokoro-onnx 0.6.1 (`kokoro-v1.0.onnx`, voice `af_sarah`). Sonara code at `v2.1`. Not measured: Apple Silicon, and a real older machine.

**Document:** generated plain text, 9,037 words in 176 paragraphs, about 53 minutes of Piper speech and 59 minutes of Kokoro speech. No two passages are alike, so the audio cache never helps; every run starts with an empty cache. Text, not PDF: extraction takes well under a second either way.

**"Low-end"** means the run was confined with `systemd-run --user --scope -p CPUQuota=200% -p MemoryMax=4G -p MemorySwapMax=0`: two CPUs' worth of time and 4 GiB of memory with no swap. The cores are still this machine's, so an older CPU with slower cores would be slower again (see "CPU time" below). `taskset` cannot stand in: ONNX Runtime pins its threads to cores of its own choosing and escapes it.

### Speech synthesis

| Run | Audio | Synthesis time | Faster than listening | First audio | Buffering pauses | Peak memory |
|---|---|---|---|---|---|---|
| Piper, 16 threads | 53.0 min | 4 min 39 s | 11.4× | 5.6 s | 0 | 485 MiB |
| Piper, low-end | 53.0 min | 23 min 15 s | 2.3× | 13.9 s | **0** | 481 MiB |
| Kokoro, 16 threads | 58.9 min | 12 min 14 s | 4.8× | 5.0 s | 0 | 1.59 GiB |
| Kokoro, low-end (first 30 paragraphs) | 9.9 min | 9 min 41 s | 1.02× | 21.0 s | 2, 6.9 s in all (longest 4.6 s) | 1.01 GiB |

Peak memory is the whole tree: Sonara's Python worker (about 60 MiB) plus the Piper worker, or the one Kokoro process. Kokoro's memory grew over a long run (1.0 GiB after 10 minutes of audio, 1.6 GiB after an hour); it was within the 4 GiB limit in both runs, and since 2026-12-03 it stays at about 0.85 GiB (see "Speech worker memory").

**Pass mark** (from the 2.0 plan): no buffering pauses with Piper on the low-end setup. **Met:** the listener never waits, and Piper finishes the document 23 minutes into a 53-minute listen. Kokoro on the same setup runs at about real time and pauses twice in ten minutes; it is usable on two cores but not smooth, so four or more cores are recommended for Kokoro.

**CPU time per second of audio** on this CPU: Piper 0.82 s, Kokoro 1.89 s (summed over all threads). Playback keeps up when the cores can supply that in a second. Two cores of a CPU with half this one's per-core speed would give Piper about 1.2 seconds of audio per second, close to the edge; Kokoro would fall behind.

### Desktop app and assistant

The desktop end-to-end test (`e2e/desktop-smoke.mjs`), measured as a whole with `SONARA_E2E_LLAMA_GGUF` set to Llama 3.2 3B Instruct Q4_K_M: the app opens a document from the library, streams 26 passages with Piper, plays them with word highlighting, then `llama-server` answers a question in the assistant drawer, streamed. Debug build; a release build's app process is smaller.

| Process | Peak memory |
|---|---|
| Desktop app (Rust) | 239 MiB |
| WebKit (web, network and driver processes) | 396 MiB |
| Piper worker | 251 MiB |
| Synthesis worker (Python) | 42 MiB |
| Assistant worker (Python, HTTP provider) | 29 MiB |
| `llama-server`, 3B Q4_K_M, 4,096-token context | 3.8 GiB |

So the app with Piper needs about 0.9 GiB while it prepares speech, and a 3B local assistant adds about 4 GiB more. The streamed answer showed its first text in the drawer before it was complete.

### Disk

| Item | Size |
|---|---|
| Installed app, Linux `.deb` 2.0.1 | 209 MiB (download 153 MiB; AppImage 212 MiB; macOS `.dmg` 104 MiB) |
| A Piper voice (medium) | 61 MB |
| Kokoro model and voices | 338 MB |
| Audio of one hour of speech (Piper, 22 kHz) | 135 MB in the session, and a copy of up to that much in the audio cache |
| A 3B or 4B Q4_K_M model for the assistant | 1.9–2.4 GB |

Only the current session is kept. The audio cache is capped at 512 MiB (the standard resource profile) and can be cleared in Settings → Storage, so an hour-long document needs about 270 MB while it is open.

### Reproducing

```sh
# One hour of Piper, unconstrained
.venv/bin/python packaging/measure_resources.py --label "Piper" --manifest out/audio_chunks.json --json piper.json -- \
  .venv/bin/python sonara.py read hour.txt --voice en_US-ryan-medium --data-dir models/piper \
  --output-dir out --cache-dir "$(mktemp -d)" --no-combined-audio

# The same on the low-end setup
systemd-run --user --scope -q -p CPUQuota=200% -p MemoryMax=4G -p MemorySwapMax=0 \
  .venv/bin/python packaging/measure_resources.py ... (as above)

# Kokoro: add --engine kokoro --voice af_sarah --kokoro-dir models/kokoro (Python 3.12 or 3.13 with kokoro-onnx 0.6.1)

# The desktop app and a local assistant
SONARA_E2E_LLAMA_GGUF=/path/to/model.gguf .venv/bin/python packaging/measure_resources.py --json desktop.json -- \
  xvfb-run -a node e2e/desktop-smoke.mjs
```

The earlier reports below predate 2.0 and measured single passages; their figures are not comparable with these.

## Desktop performance (2026-12-01)

Measured for the desktop work in [DESKTOP_INTEGRATION.md](DESKTOP_INTEGRATION.md), on the host above (GNOME 50, Wayland, WebKitGTK 2.52), with a debug build of the app unless stated. The large document is generated Markdown: 111,813 words, 3,000 paragraphs under 121 headings, 3,121 passages with Piper. Scripts drive the app through `tauri-driver` and read `/proc`; they are not part of the test suite.

### Reading view on a long document

| Action | Time |
|---|---|
| `get_reader_document` (3,121 blocks, 1.1 MB of JSON) | 138 ms |
| Open the reading view, to the second painted frame | 46 ms |
| Open Contents (121 entries) | 33 ms |
| Each keystroke of a search | 26–38 ms |
| Turn a page | 18–34 ms |
| Alt+↓ to the next heading | 30–89 ms |
| Frames while playing with the reader following, 20 s | median 14 ms, 99th percentile 24 ms, none over 50 ms |

The reader shows one page of 28 blocks (93 elements), so the length of the document does not reach the page. Nothing here was changed.

**Memory.** Opening and closing the reader 24 times left the web process at the same size (318 MB). Drawing 384 original PDF pages over 64 open/close cycles moved it between 328 and 603 MB as the garbage collector ran, with no upward trend; the app process stayed at about 268 MB (the last eight pages are kept).

### Following a long synthesis

Before this change the worker rewrote `audio_chunks.json` after every passage and the app re-read and re-parsed all of it every 150 ms. Both grow with the passages done, so the cost of the whole run grows with the square of the document:

| For the 3,121-passage book | Before | After |
|---|---|---|
| Written by the worker for progress | 17.1 GB (82 s of writing; 10.9 MB the last time) | 4 MB, one line per passage |
| App's work per poll at the end | 16 ms release, 82 ms debug, re-parsing 4–11 MB | the new lines only |
| Session copies per update | two of the whole session | none (extended in place) |

The worker now appends each passage to `audio_chunks.progress.jsonl` and writes the manifest once, at the end; the manifest itself is unchanged.

**The progress bar.** During synthesis the app's main thread used about 20 % of a core, against 0 % idle. Turning off CSS animations dropped it to 1 %: the endless sliding bar kept the window compositing. It now fills with the passages ready (6 % of a core during synthesis, from the progress events), and slides only until the first passage.

**Playback** costs 2.5 % of a core in the app and 3.6 % in the web process; with the reader following, 5–10 % in the app.

### Speech worker memory

300 Piper passages of 4 to 45 words, `en_US-ryan-medium`, two runs each:

| ONNX Runtime session | Resident memory after 75 / 150 / 225 / 300 passages | Speed |
|---|---|---|
| Default (as Piper loads it) | 640 / 724 / 834 / 845 MiB, still growing | 42–46× real time |
| Memory pattern off | 584 / 592 / 593 / 593 MiB | 41–42× |
| CPU arena off | about 260 MiB | 35–36× (15 % slower) |

The memory pattern keeps a plan for every input shape, and every passage has a different length. Sonara's Piper worker now loads the voice with it off: same speed, and memory stops growing (in the app, 550 → 1,072 MiB over 90 s before, 550 → 590 MiB after). Turning off the arena saves another 330 MiB at 15 % of the speed; it is not used, as it would cost the low-end setup its margin.

**Kokoro** (2026-12-03), the same test: 300 passages of 4 to 45 words, `af_heart`, kokoro-onnx 0.6.1, ONNX Runtime on the CPU, one process. Default and memory pattern off were run twice.

| ONNX Runtime session | Resident memory after 75 / 150 / 225 / 300 passages | Peak | Speed |
|---|---|---|---|
| Default (as kokoro-onnx loads it) | 922 / 1,038 / 1,147 / 1,166 MiB, still growing (repeat: 932 / 1,048 / 1,157 / 1,176) | 1.19 GiB | 4.9–5.1× real time |
| Memory pattern off | 819 / 821 / 821 / 821 MiB (repeat identical) | 840 MiB | 5.1× |
| CPU arena off | 1,434 MiB throughout | 1.68 GiB | 5.0× |

The cause is the same as Piper's, and so is the fix: Sonara now builds Kokoro's session itself with the memory pattern off (`_load_kokoro` in `tts_engine.py`, through kokoro-onnx's `from_session`, on the providers kokoro-onnx would choose). Memory stops growing after the first passages at the same speed, about 350 MiB less by 300 passages; the hour-long run above grew to 1.6 GiB. Unlike Piper, turning off Kokoro's CPU arena costs memory rather than saving it, so the arena stays on. Measured again through the shipped loader: 809 / 811 / 811 / 811 MiB, peak 830 MiB.

**Kokoro cancellation.** kokoro-onnx runs the model without run options, so a cancelled Kokoro passage used to finish before synthesis stopped. Sonara's session now passes `RunOptions` and sets their terminate flag on cancel (`_CancellableSession`). On a 162-word passage, `SynthesisStream.close()` returned 0.02 s after the cancel, against 20.2 s when the flag is not set (measured while the machine was also busy; on two slow cores a long passage takes about as long as its speech). In the desktop app Cancel already stopped Kokoro at once, by ending the worker process; this matters for everything that runs in the same process.

### Language model memory

`llama-server` on the CPU (`-ngl 0`), resident memory after loading and answering once:

| Model (Q4_K_M) | File | 2,048 tokens | 4,096 tokens | 8,192 tokens |
|---|---|---|---|---|
| Llama 3.2 1B | 770 MiB | 1,332 MiB | 1,418 MiB | 1,546 MiB |
| Llama 3.2 3B | 1,925 MiB | 3,524 MiB | 3,748 MiB | 4,196 MiB |
| Qwen3 8B | 4,794 MiB | 8,265 MiB | 8,608 MiB | 9,179 MiB |

That is 1.7–1.8 times the file, plus the f16 KV cache for the context (layers × KV heads × key and value size × 2 bytes, read from the GGUF header: 32, 112 and 144 KiB a token). `src-tauri/src/memory.rs` estimates 1.75 × file + KV cache: 1.4, 3.7 and 8.8 GB at 4,096 tokens, against 1.38, 3.66 and 8.41 GiB measured. While speech is being prepared, Sonara does not start `llama-server` or load an embedded model whose estimate exceeds `MemAvailable`. With GPU offload (the embedded llama-cpp-python build here has it) less system memory is needed: the 3B model took 859 MiB of system memory, so the estimate is a worst case.

TTS prefetch holds paths to passages already on disk, not audio, so reducing it would not release memory.

## Reproducible baseline run (2026-10-29)

This workspace was measured on Linux x86_64, kernel 7.0.0-31-generic, Python 3.14.4, Piper 1.8.0, and ONNX Runtime 1.31.0. The host reports 16 logical CPUs and 22 GiB RAM (15 GiB available during the snapshot). ORT reports `CPUExecutionProvider` and `AzureExecutionProvider`; no GPU device or provider was available. Models: Piper `en_US-john-medium.onnx` (Float32, 22,050 Hz) and Kokoro `kokoro-v1.0.onnx` / `voices-v1.0.bin`.

Commands: `.venv/bin/python benchmark.py --voice en_US-john-medium --trials 2 --json` and a one-passage direct `KokoroEngine` synthesis using `.cache/kokoro-venv` (Python 3.12.14). The Piper run generated about 115.5 seconds of audio over 16 passage trials: mean per-passage RTF 0.0408, mean TTFA 0.1924 s. The first short-phrase cold trial was 1.294 s (RTF 0.336); subsequent short-phrase warm trial was 0.082 s (RTF 0.021). The original benchmark only measured parent RSS; these first-run memory numbers are therefore excluded.

After correcting RSS reporting, a separate one-trial Piper run measured parent peak RSS 28.0 MiB and completed worker peak RSS 349.0 MiB. It measured 1.289 s on the first short phrase and 0.019–0.023 RTF on the remaining warmed passages. A single cold Kokoro passage measured 0.690 s wall time, 3.071 s audio, 0.225 RTF, and 525.3 MiB process peak RSS (mono, 16-bit, 24 kHz). These are observations, not comparative quality evidence; the Kokoro result has one passage/trial.

PDF extraction was exercised through the opt-in generated-corpus integration suite (six fixtures); it passed. Per-task RSS, CPU utilization, cache growth, and total desktop-process memory were not sampled. No active llama.cpp endpoint or selected GGUF was available, so LLM inference and embeddings are unavailable measurements. Playback is an HTML/Tauri UI workload and was not launched; no concurrent workload, GPU, idle, or shutdown performance profile was measured. Historical tables below predate this run and should not be compared directly: their recorded process RSS excluded the child inference process, and the old benchmark timed engine construction rather than first model load.

**Protocol Conformance:** Sonara `docs/ROADMAP.md` Section G (Performance Targets and Benchmark Protocol).  
**Test Date:** October 26, 2026.  
**Hardware & System:**  
- **Host:** Linux x86_64, Ubuntu 24.04  
- **Processor:** Intel Core i7-13620H (10 physical cores / 16 threads)  
- **Memory:** 24.0 GB Physical RAM  
- **Inference Runtime:** Python 3.14.4, ONNX Runtime 1.31.0 (`CPUExecutionProvider`), Piper TTS 1.8.0  
- **Evaluation Script:** `benchmark.py` (historical standardized 4-passage performance corpus, 2 trials per passage)  

> **Scope:** The latency measurements below are the earlier four-passage performance trial. The current benchmark script includes a broader eight-passage corpus. Neither those historical latency numbers nor the model-architecture estimates below are a subjective voice-quality evaluation. Kokoro figures remain estimates until Sonara runs it on the target hardware and listeners compare level-matched samples.

---

## 1. Multi-Voice Comparative Baseline

All four locally installed Piper ONNX medium-quality voices were evaluated under identical conditions:

| Voice Model | Precision / Sample Rate | Cold Model Load | Mean TTFA (Time to First Audio) | Mean RTF (Real-Time Factor) | Speed Ratio (vs. 1.0x Realtime) | Peak Process RSS |
|---|---|---|---|---|---|---|
| `en_US-bryce-medium` | Float32 / 22,050 Hz | **0.061 s** | **0.348 s** | **0.067** | **~14.9×** real-time | 291.0 MB |
| `en_US-john-medium` | Float32 / 22,050 Hz | **0.038 s** | **0.314 s** | **0.070** | **~14.3×** real-time | 291.0 MB |
| `en_US-lessac-medium` | Float32 / 22,050 Hz | **0.047 s** | **0.289 s** | **0.074** | **~13.5×** real-time | 291.0 MB |
| `en_US-ryan-medium` | Float32 / 22,050 Hz | **0.052 s** | **0.288 s** | **0.086** | **~11.6×** real-time | 291.0 MB |

> [!NOTE]
> **Real-Time Factor (RTF)** is defined as:
> $$\text{RTF} = \frac{\text{synthesis wall time (seconds)}}{\text{generated audio duration (seconds)}}$$
> An RTF strictly below $1.0$ is the necessary mathematical condition for continuous stutter-free playback. Every voice tested runs between **$0.067$ and $0.086$**, yielding audio **11.6× to 14.9× faster than human speech playback**.

---

## 2. Passage Breakdown & Latency Analysis

Each voice was evaluated across four passage types designed to test sentence boundaries, technical nomenclature, numeric terms, and dialogue:

### Passage 1: Short Phrase
- **Text:** *"Welcome to Sonara, a local document reading system."*
- **Audio Duration:** ~3.25 seconds
- **Observed Metrics:**
  - Bryce: TTFA = 0.281 s, RTF = 0.086
  - John: TTFA = 0.264 s, RTF = 0.081
  - Lessac: TTFA = 0.252 s, RTF = 0.078
  - Ryan: TTFA = 0.248 s, RTF = 0.076

### Passage 2: Technical Prose
- **Text:** *"The ONNX Runtime executes optimized CPU kernels with a real-time factor strictly below 1.0."*
- **Audio Duration:** ~4.75 seconds
- **Observed Metrics:**
  - Bryce: TTFA = 0.380 s, RTF = 0.080
  - John: TTFA = 0.339 s, RTF = 0.071
  - Lessac: TTFA = 0.314 s, RTF = 0.074
  - Ryan: TTFA = 0.301 s, RTF = 0.089

### Passage 3: Numbers & Units
- **Text:** *"In section 4.2, the 512 MiB inactive cache budget was verified across 10 trials at 22,050 Hz."*
- **Audio Duration:** ~5.50 seconds
- **Observed Metrics:**
  - Bryce: TTFA = 0.370 s, RTF = 0.067
  - John: TTFA = 0.341 s, RTF = 0.070
  - Lessac: TTFA = 0.318 s, RTF = 0.072
  - Ryan: TTFA = 0.320 s, RTF = 0.088

### Passage 4: Dialogue & Quotes
- **Text:** *'"Are the audio chunks ready?" she asked. "Yes," Bryce replied, "and the stream is settling."'*
- **Audio Duration:** ~5.90 seconds
- **Observed Metrics:**
  - Bryce: TTFA = 0.362 s, RTF = 0.061
  - John: TTFA = 0.312 s, RTF = 0.058
  - Lessac: TTFA = 0.272 s, RTF = 0.071
  - Ryan: TTFA = 0.283 s, RTF = 0.091

---

## 3. Architecture Comparison: Piper vs. Kokoro-82M vs. XTTS-v2

| Dimension | Piper (Current Baseline) | Kokoro-82M | Coqui XTTS-v2 |
|---|---|---|---|
| **Model Architecture** | VITS (Variational Inference with adversarial learning for end-to-end Text-to-Speech) | StyleTTS2 + ISTFT decoder | Autoregressive Transformer + Diffusion Latent Decoder |
| **Model Size on Disk** | **~63 MB** (medium voice `.onnx`) | **~320 MB** (PyTorch / ONNX) | **~1.8 GB** |
| **Cold Startup Latency** | **38 – 61 ms** | ~350 – 800 ms | 4,000 – 12,000 ms |
| **CPU RTF (Core i7-13620H)**| **0.067 – 0.086** (~14× realtime) | ~0.25 – 0.45 (~3× realtime) | ~1.2 – 2.5 (slower than realtime without GPU) |
| **RAM Footprint (RSS)** | **~291 MB** peak | ~650 – 900 MB peak | > 2.5 GB peak |
| **Voice Variety** | Multiple distinct single-speaker voices | Multiple embedded speaker vectors in one checkpoint | Zero-shot reference voice cloning |
| **Licensing** | Runtime GPL-3.0+; voices Public Domain / LibriVox / ODC-By | Apache 2.0 (weights and code) | **CPML (Coqui Public Model License) — Non-Commercial only** |
| **Recommendation for Sonara** | **Selected Default**: Ultra-low memory, fast CPU execution, proven local-first stability. | **Candidate for Phase 8.2**: High voice naturalness, permissive Apache 2.0 licensing, feasible on CPU. | **Rejected**: Non-commercial license prevents redistribution; excessive compute/RAM footprint for laptop CPU reader. |

---

## 4. Key Findings & Engineering Conclusions

1. **Persistent Worker Model**: Reusing the loaded `PiperVoice` in a persistent Python worker completely eliminates model load overhead (38–61ms paid once per session).
2. **Streaming Overlap Feasibility**: Because TTFA is only ~300ms and RTF is < 0.09, continuous playback is immune to underruns even on modest dual-core laptops.
3. **Memory Ceiling**: The entire synthesis process caps at ~291 MB RSS, well below the configured 512 MB inactive audio cache budget.

## 5. Listening quality evaluation

`listening_eval.py` generates blind, randomized, RMS-level-matched comparison packs for Piper voice-config defaults and the optional `less`/`more` variation profiles. Its eight-passage corpus covers report prose, technical terms, numbers and units, questions, citations/dates, and dialogue. Participant files contain randomized IDs; the key is kept separately under `facilitator-only/`. Use the generated ratings to assess naturalness and intelligibility before changing the default profile.

The pack can include a Kokoro arm (`--kokoro-dir`), and `listening_eval.py analyze` turns completed sheets into per-condition scores with listener-level bootstrap intervals (`docs/TESTING.md`, "Listening evaluation"). No participant ratings have been collected, so there is no supported claim that any variation profile, or Kokoro, sounds better. RMS matching with a peak ceiling is approximate loudness control, not LUFS normalization. Piper's `noise_scale` and `noise_w_scale` are left unset for the default profile so voice-specific config values apply; they are generator noise and phoneme-width variation, not pitch controls.

## 6. Voice profiles and audio finishing (2026-11-16)

Measured on this host with piper-tts 1.8.0 by synthesizing one fixed six-sentence passage (mixed statement, question, list-like and heading text) with each bundled voice at speed 1.0. Pitch was tracked by autocorrelation over 40 ms windows. "Duration spread" is the standard deviation of the total passage duration over three runs with the same settings. These are objective measurements, not listening results.

| Voice | Words/s of speech | Built-in edge silence per sentence (lead + trail) | Gated speech level | Median F0 | Pitch spread |
|---|---|---|---|---|---|
| ryan | 3.26 | 3 ms | −14.8 dBFS | 153 Hz | 4.5 semitones |
| lessac | 3.32 | 160 ms | −14.6 dBFS | 185 Hz | 4.5 semitones |
| bryce | 2.42 | 163 ms | −16.9 dBFS | 134 Hz | 3.5 semitones |
| john | 2.47 | 195 ms | −16.7 dBFS | 115 Hz | 3.1 semitones |

Sweeping `noise_scale` over 0.33/0.667/0.9 and `noise_w_scale` over 0.4/0.8/1.0 moved pitch spread by less than 0.2 semitones for every voice. These settings do not widen intonation. `noise_w_scale` changes rhythm: higher values slow the passage by 4–8% and make timing vary more from run to run. john is the outlier. At its default `noise_w` of 0.8, its duration spread is 0.38–0.71 s, against 0.2 s or less for the other voices. The previous `less`/`more` presets (0.85×/1.10× of the voice config) made no measurable difference.

What Sonara does with this (`narration.VoiceProfile`):

- **Pauses** scale with the square root of the tempo ratio to ryan. bryce and john get 1.15× planned pauses (a heading pause becomes 828 ms instead of 720 ms) and 230 ms between sentences instead of 200 ms.
- **Variation presets.** For ryan, lessac and bryce, `less` is `noise_scale` 0.5 / `noise_w` 0.5 and `more` is 0.8 / 1.0. john's are 0.5 / 0.4 and 0.75 / 0.85, so "more" stays clear of its unstable range. `voice_default` still sends nothing and uses the voice's own config.
- **Finishing** (`audio_processing.py`, applied to every chunk before caching):
  - Edge silence is trimmed to 15 ms before and 40 ms after the speech. A frame counts as silence when it is more than 45 dB under the loudest frame.
  - Speech is matched to −18 dBFS by two-stage gated RMS, with a −1 dBFS peak ceiling and at most ±12 dB of gain. (Since `finish-2`, by K-weighted loudness instead; see section 8.)
  - Each chunk gets a 5 ms fade-in and a 15 ms fade-out.
  - The Piper worker also trims each sentence's edges before inserting the sentence pause.

End-to-end result through `SynthesisStream` (two-sentence passage, real Piper):

| Voice | Speech level before → after | Peak before → after | Longest gap inside the passage before → after |
|---|---|---|---|
| ryan | −13.1 → −18.0 dBFS | 0.0 → −4.7 dBFS | 200 → 200 ms |
| lessac | −13.3 → −18.0 dBFS | 0.0 → −5.1 dBFS | 290 → 350 ms (a comma pause; timing varies run to run) |
| bryce | −15.4 → −18.0 dBFS | 0.0 → −2.8 dBFS | 300 → 290 ms |
| john | −14.1 → −18.0 dBFS | 0.0 → −3.8 dBFS | 400 → 290 ms |

Raw Piper chunks peak at full scale. The finished chunks leave headroom and no longer change level when the voice changes. The profiles still need a blind listening check with `listening_eval.py` before anyone claims they sound better.

## 7. Assistant retrieval (2026-11-16)

`python retrieval_eval.py` on the bundled set: a fictional ten-paragraph municipal report (one passage per paragraph) with 24 questions. Nine are lexical, ten ask for a figure, date or name, and five are paraphrases with few words in common with the answer. A hit means a passage containing the answer phrase is ranked in the top k.

| Ranking | recall@1 | recall@3 | recall@5 | MRR | Paraphrase recall@3 |
|---|---|---|---|---|---|
| BM25 (every provider) | 0.79 | 0.88 | 0.92 | 0.84 | 0.40 |
| Vector only | 0.50 | 0.92 | 1.00 | 0.69 | 1.00 |
| Hybrid (reciprocal rank fusion) | 0.83 | 1.00 | 1.00 | 0.91 | 1.00 |

The vector and hybrid rows used `llama-server --embedding --pooling mean` with Llama-3.2-1B-Instruct Q4_K_M, a chat model rather than an embedding model, because no embedding model was available on this host. They show that the code path works and that fusion helps even with weak vectors.

**With an embedding model** (2026-12-03): nomic-embed-text v1.5, Q8_0 GGUF (146 MB, SHA-256 `3e24342164b3…a544c3b7`), served by `llama-server` b8681 with `--embedding --pooling mean -c 2048 -t 4`; the server held 180 MiB. Sonara sends nomic's task prefixes (`search_query: ` for questions, `search_document: ` for passages) when the model name contains "nomic-embed-text".

| Ranking | recall@1 | recall@3 | recall@5 | MRR | Paraphrase recall@3 |
|---|---|---|---|---|---|
| Vector only, nomic with prefixes (as Sonara sends) | 0.83 | 1.00 | 1.00 | 0.92 | 1.00 |
| Hybrid, nomic with prefixes (as Sonara sends) | 0.96 | 1.00 | 1.00 | 0.98 | 1.00 |
| Vector only, nomic without prefixes | 0.96 | 1.00 | 1.00 | 0.98 | 1.00 |
| Hybrid, nomic without prefixes | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |

A real embedding model lifts vector recall@1 from 0.50 to 0.83 and hybrid from 0.83 to 0.96, and every question is answered in the top 3. Without the prefixes nomic ranked three more questions first. That is three questions on one ten-passage document, against the way the model was trained and evaluated, so Sonara keeps the prefixes; the long document below shows them helping.

**A long real document** (2026-12-03): *The Wonderful Wizard of Oz* (Project Gutenberg #55, 42,700 words, 223 passages, SHA-256 `969bffab…20be75`) with 32 labelled questions written for it (`tests/fixtures/retrieval/wizard-of-oz.json`: 12 lexical, 10 numeric or name, 10 paraphrase). Every answer phrase is quoted from the text, and all but five occur in one passage only. The book is not bundled; the file gives its URL and the evaluation refuses another edition. Same server and model as above.

| Ranking | recall@1 | recall@3 | recall@5 | MRR | Lexical recall@3 | Paraphrase recall@3 |
|---|---|---|---|---|---|---|
| BM25 | 0.66 | 0.88 | 0.91 | 0.78 | 1.00 | 0.70 |
| Vector, nomic with prefixes | 0.72 | 0.84 | 0.88 | 0.80 | 0.75 | 0.90 |
| Hybrid, nomic with prefixes (as Sonara sends) | 0.72 | 0.88 | 0.94 | 0.81 | 0.92 | 0.80 |
| Vector, nomic without prefixes | 0.56 | 0.81 | 0.88 | 0.70 | 0.67 | 0.90 |
| Hybrid, nomic without prefixes | 0.56 | 0.84 | 0.94 | 0.72 | 0.92 | 0.70 |

- **A long document is harder.** BM25's recall@1 drops from 0.79 on the ten-passage set to 0.66, and three of ten paraphrases are not in its top 5 ("Which insects were sent to attack the travellers?" against "a swarm of black bees").
- **The two rankings fail differently**, which is why Sonara fuses them. Vectors find 9 of 10 paraphrases in the top 3 but lose lexical questions whose answer is a short line of dialogue ("Where was the Wizard born?" against "I was born in Omaha—"); BM25 finds every lexical question. Hybrid answers 94 % of questions in the top 5, against 91 % and 88 %, and misses only two.
- **nomic's prefixes help here**: recall@1 0.72 against 0.56, in both vector and hybrid. Sonara keeps sending them.

**A long non-fiction document** (2026-12-03): the *Boy Scouts Handbook* (1911; Project Gutenberg #29558, 130,000 words, 745 passages, SHA-256 `f6ba6ea0…120b4791`), a manual of rules, knots, nature study, camping, signalling and first aid, with 33 labelled questions (`tests/fixtures/retrieval/boy-scouts-handbook.json`: 12 lexical, 11 numeric or name, 10 paraphrase). Same model and server; the server held 260 MiB.

| Ranking | recall@1 | recall@3 | recall@5 | MRR | Numeric recall@3 | Paraphrase recall@3 |
|---|---|---|---|---|---|---|
| BM25 | 0.76 | 0.88 | 0.88 | 0.83 | 1.00 | 0.60 |
| Vector, nomic with prefixes | 0.70 | 0.88 | 0.88 | 0.78 | 0.73 | 1.00 |
| Hybrid, nomic with prefixes (as Sonara sends) | 0.70 | 0.79 | 0.94 | 0.79 | 0.73 | 0.70 |
| Vector, nomic without prefixes | 0.61 | 0.82 | 0.88 | 0.74 | 0.64 | 1.00 |
| Hybrid, nomic without prefixes | 0.70 | 0.82 | 0.94 | 0.78 | 0.73 | 0.70 |

- **On a manual, keyword search is best at the very top.** Exact facts ("How many patrols make up a troop?", "what does 25 mean?") are where vectors fail, and fusion lets their misses push the right passage from first to fourth or fifth. Hybrid is lower than BM25 at recall@1 and @3 here.
- **What the assistant uses is the top 6.** `select_context_passages` gives the model up to six passages (within the context budget) in document order, so their order inside the six does not matter; recall@5 is the closest measure. There hybrid is best on all three documents: 1.00, 0.94 and 0.94, against BM25's 0.92, 0.91 and 0.88 and vectors' 1.00, 0.88 and 0.88. Fusion stays the design; the two paraphrases it still misses on the manual ("smelling salts", "the most dangerous mushrooms") are worded far from both rankings.
- **nomic's prefixes help again** for vectors (recall@1 0.70 against 0.61) and do not change hybrid's recall@5.

Reproduce: download the text from the URL in the fixture, start `llama-server -m nomic-embed-text-v1.5.Q8_0.gguf --embedding --pooling mean --port 9955`, then `retrieval_eval.py --document pg55.txt --cases tests/fixtures/retrieval/wizard-of-oz.json --embedding-endpoint http://127.0.0.1:9955/v1 --embedding-model nomic-embed-text-v1.5`.

BM25 misses two paraphrases in the top 5 ("Were there any injuries at work?" against "no reportable safety incidents"; "Did the organisation make a surplus?" against the income figures). That is the expected weakness of keyword ranking. Ten passages and 24 questions are a regression check, not a benchmark; on a long document recall@k is harder to reach.


## 8. Narration quality baseline (2026-12-03)

The objective baseline for ROADMAP Phase 11, on the fixed evaluation corpus `7a0f755da06826de` (`narration_corpus.py`: a heading, a list, dialogue, hesitation, numbers and units, unusual names, questions and exclamations, long narration). These numbers describe the audio; they do not say which version sounds better. Listening scores for the same corpus still need human raters (`listening_eval.py --corpus narration --pause-arm`).

Linux x86_64, Intel Core i7-13620H, Python 3.14 (Piper 1.8) and 3.12 (kokoro-onnx), speed 1.0. Each clip is one passage synthesized through the real pipeline: narration plan, `SynthesisStream` with validation, finishing, and the planned pauses between narration units. Piper: 3 takes per passage; Kokoro: 2.

| Condition | Clips (failed) | Retried units | Words/s of speech, mean (min–max) | Pauses: count, median (p10–p90), longest ms | Level dBFS | Peak dBFS | Take spread s |
|---|---|---|---|---|---|---|---|
| Piper bryce, fixed | 24 (0) | 0 | 2.56 (2.07–2.85) | 183, 210 (90–338), 910 | −18.0 | −1.0 | 0.49 |
| Piper bryce, punctuation | 24 (0) | 0 | 2.56 (2.07–2.89) | 180, 230 (90–424), 910 | −18.0 | −1.3 | 0.30 |
| Piper john, fixed | 24 (0) | 0 | 3.09 (2.45–3.47) | 147, 310 (90–594), 910 | −18.5 to −18.0 | −1.0 | 0.56 |
| Piper john, punctuation | 24 (0) | 0 | 3.12 (2.47–3.59) | 146, 320 (95–660), 900 | −18.4 to −18.0 | −1.0 | 1.10 |
| Piper lessac, fixed | 24 (0) | 0 | 3.55 (2.92–4.06) | 140, 270 (130–480), 780 | −18.0 | −2.3 | 0.55 |
| Piper lessac, punctuation | 24 (0) | 0 | 3.54 (2.91–4.10) | 136, 300 (145–495), 780 | −18.1 to −17.9 | −2.4 | 0.52 |
| Piper ryan, fixed | 24 (0) | 0 | 3.59 (2.87–4.23) | 126, 205 (95–435), 740 | −18.0 | −3.4 | 0.40 |
| Piper ryan, punctuation | 24 (0) | 0 | 3.57 (2.84–4.17) | 123, 210 (110–438), 730 | −18.0 | −3.6 | 0.56 |
| Kokoro af_heart | 16 (0) | 0 | 3.51 (2.74–4.13) | 96, 360 (130–575), 780 | −18.0 | −1.6 | 0.00 |
| Kokoro am_michael | 16 (0) | 0 | 3.18 (2.46–3.79) | 103, 350 (100–580), 790 | −19.4 to −18.0 | −1.0 | 0.01 |
| Kokoro bf_emma | 16 (0) | 0 | 3.69 (3.01–4.16) | 87, 390 (100–650), 790 | −18.0 | −1.9 | 0.11 |

"Pauses" are silences of 80 ms or more inside a clip, both planned (between sentences and narration units) and the engine's own (at commas, dashes). "Take spread" is the largest difference in duration between takes of the same passage.

**Findings.**

- **Validation raises no false alarms.** None of the 240 clips was flagged or retried. Speech ran at 2.1 to 4.2 words per second of speech, against a truncation limit of 9; the longest pause was 0.91 s, against a stall limit of 3 s. These are the margins the thresholds in `audio_processing.py` rely on.
- **The punctuation style does what it says, and only that.** In the questions passage, the gap after a question grows by 70 to 110 ms (bryce 300 → 400 ms, ryan 210 → 285 ms), and gaps after statements are unchanged. Speaking rate, level and peaks do not move. Whether it sounds better is for the listening study.
- **Kokoro leaves longer pauses than Piper** (medians 350–390 ms against 205–320 ms) and repeats itself exactly; Piper's takes differ by up to 0.5 s per passage (john up to 1.1 s), from its noise sampling. John's larger spread under the punctuation style is that noise, not the style, which adds a fixed length.
- **Levels are consistent**: every clip is within 0.5 dB of the −18 dBFS target except one am_michael passage (−19.4 dBFS, limited by its peak ceiling), and nothing clips.

### Loudness: RMS matching against K-weighted loudness (`finish-2`)

`narration_eval.py` now also reports ITU-R BS.1770-4 integrated loudness (`integrated_loudness_lufs` in `audio_processing.py`; a 997 Hz sine at 0 dBFS reads −3.01 LUFS, as the standard requires). Measured on the clips above, RMS matching left a gap between the engines: at the same −18 dBFS RMS, Kokoro voices were about 1.2 LU quieter than Piper voices, because they have less energy in the range the ear weights most. Within one voice, passages varied by up to 0.9 LU.

Finishing now matches each unit by K-weighted speech loudness (`speech_loudness_lufs`: K-weighting, then the same 10 ms two-stage gate) to −18.5, about −20 LUFS integrated. The 10 ms gate reads 1.3 to 1.9 LU above BS.1770, because it also drops the gaps between words; it is used because BS.1770's 400 ms blocks are longer than a short heading. Same runs and takes as the table above:

| Voice | Mean LUFS, RMS matching (`finish-1`) | Mean LUFS, loudness matching (`finish-2`) | Range of clips, `finish-2` |
|---|---|---|---|
| Piper bryce | −19.76 | −20.19 | −20.36 to −20.06 |
| Piper john | −19.59 | −20.03 | −20.65 to −19.75 |
| Piper lessac | −20.10 | −20.19 | −20.60 to −19.99 |
| Piper ryan | −19.85 | −20.08 | −20.44 to −19.75 |
| Kokoro af_heart | −20.93 | −20.08 | −20.43 to −19.80 |
| Kokoro am_michael | −21.45 | −20.59 | −22.56 to −19.76 |
| Kokoro bf_emma | −20.83 | −20.10 | −20.23 to −20.01 |

The spread of voice means falls from 1.86 LU to 0.56 LU, and to 0.16 LU without am_michael. Two am_michael passages (numbers, long narration) stay about 2 LU quiet: one unit's peak reaches the −1 dBFS ceiling before it reaches the target. Lifting them would need a limiter, which the plan rules out by default. Speaking rate, pauses, validation and take spread are unchanged; no clip failed or was retried.

**Boundaries.** No click detector was added. Every join Sonara makes is faded (5 ms in and 15 ms out at unit edges, and the Piper worker fades each sentence before the sentence pause). The only unfaded joins are inside kokoro-onnx, which splits text over 510 phonemes into batches (corpus units reach 472) and cuts each batch where the signal is 60 dB below its peak, so the step at the join is inaudible. A simple second-difference detector, tried on these clips, fired on glottal pulses in clean speech (131 times in one john clip), so it would only produce false alarms.

### Text preparation, engine settings and grouping (2026-12-03, ruleset `rules-8`)

Same corpus, machine and pipeline as above; every condition ran in one session so the conditions compare with each other. As before, these describe the audio, not which version sounds better. No clip failed, was retried or was flagged by validation.

**Piper punctuation preparation (11.A)**, `--piper-respelling on,off`, 3 takes. Speaking rate does not change (within 0.03 words/s for every voice), nor does level. The effect is where it was aimed, the hesitation passage: with the respelling, takes have more pauses (bryce 8–10 against 7–9, lessac 9 against 6–7, john 7–8 against 5–8; ryan unchanged), and the passage is 0.1 to 1.0 s longer (ryan to lessac), because "I... I" and the dash now get a pause instead of being run together. The corpus has few such marks elsewhere: other passages move by up to 0.25 s either way, and john's long narration by 0.8 s, within the take-to-take spread of Piper's noise.

**Piper settings (11.C)**, `--piper-variants`, 3 takes; each replaces one voice default.

| Voice | Setting | Words/s of speech | Take spread s | Longest pause ms |
|---|---|---|---|---|
| bryce | default (noise_scale 0.667, noise_w 0.8) | 2.54 | 0.62 | 920 |
| bryce | noise_w 0.4 | 2.57 | 0.37 | 930 |
| bryce | noise_w 1.0 | 2.53 | 2.45 | 2170 |
| bryce | noise_scale 0.33 / 0.9 | 2.56 / 2.56 | 0.59 / 0.74 | 910 / 920 |
| john | default | 3.09 | 0.65 | 1040 |
| john | noise_w 0.4 | 3.28 | 0.62 | 910 |
| john | noise_w 1.0 | 2.96 | 1.56 | 980 |
| john | noise_scale 0.33 / 0.9 | 3.11 / 3.07 | 1.60 / 1.80 | 1250 / 900 |
| lessac | default | 3.54 | 0.69 | 780 |
| lessac | noise_w 0.4 | 3.74 | 0.27 | 780 |
| lessac | noise_w 1.0 | 3.45 | 0.50 | 790 |
| lessac | noise_scale 0.33 / 0.9 | 3.57 / 3.54 | 0.53 / 0.92 | 780 / 790 |
| ryan | default | 3.57 | 0.33 | 740 |
| ryan | noise_w 0.4 | 3.76 | 0.20 | 730 |
| ryan | noise_w 1.0 | 3.46 | 0.54 | 730 |
| ryan | noise_scale 0.33 / 0.9 | 3.57 / 3.56 | 0.53 / 0.51 | 740 / 730 |

- **`noise_w` is the setting that moves timing.** At 0.4, speech is 1 to 6 % faster and takes are more alike for every voice (spread down by 5 to 60 %). At 1.0, speech is slower and takes differ more; bryce's spread reaches 2.5 s per passage, with one 2.2 s pause, close to validation's 3 s stall limit. More noise is not safely "more natural".
- **`noise_scale` changes no timing measure consistently**: rate is within 0.03 words/s, and spread moves either way by voice. Its effect, if any, is on timbre, which only listening can judge.
- **Take spread is noisy at 3 takes**: the default condition measured 0.56 and 0.62 s for bryce in two runs. Differences under about 0.3 s should not be read as an effect.

**Kokoro (11.B, 11.D)**, af_heart, am_michael and bf_emma, 1 take (Kokoro repeats itself exactly).

- **Pause style.** `punctuation` lengthens the pause after a question by about 100 ms (dialogue passage, first gap: af_heart 260 → 360 ms, am_michael 240 → 340, bf_emma 250 → 350; questions passage: af_heart 320 → 350 and 310 → 350 ms, bf_emma 270 → 350 and 260 → 360 ms, am_michael 270 → 320 ms) and leaves the other passages unchanged.
- **Grouping** changes only the passages the planner groups: the list (three of four items) and the dialogue (three lines). Grouped units are spoken with their neighbours as context, so their timing changes: per passage, 0.2 to 0.4 s of speech more for af_heart and am_michael and 0.4 to 0.5 s less for bf_emma, with different pauses inside the group (the planned pauses between units are unchanged). No grouped unit failed validation or was retried. Rate over the corpus moves by under 0.05 words/s. Whether grouped units sound more connected, or just different, is for the listening study; grouping stays off by default.

Reproduce:

```sh
.venv/bin/python narration_eval.py --piper-respelling on,off --takes 3 --output-dir /tmp/p11-respelling
.venv/bin/python narration_eval.py --piper-variants ";noise_w=0.4;noise_w=1.0;noise_scale=0.33;noise_scale=0.9" --takes 3 --output-dir /tmp/p11-variants
.cache/kokoro-venv/bin/python narration_eval.py --voices "" --kokoro-dir models/kokoro --kokoro-voices af_heart,am_michael,bf_emma \
  --sentence-pauses fixed,punctuation --kokoro-grouping off,on --takes 1 --output-dir /tmp/p11-kokoro
```

Reproduce the baseline (about 3 and 4 minutes on this machine):

```sh
.venv/bin/python narration_eval.py --sentence-pauses fixed,punctuation --takes 3 --output-dir /tmp/narration-eval
.cache/kokoro-venv/bin/python narration_eval.py --voices "" --kokoro-dir models/kokoro \
  --kokoro-voices af_heart,am_michael,bf_emma --takes 2 --output-dir /tmp/narration-eval-kokoro
```
