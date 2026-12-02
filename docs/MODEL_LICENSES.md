# Model licences

Installers ship no voice or language model. Sonara downloads a model only when you choose **Download** in Settings → Speech models, directly from its publisher, at a pinned revision, and checks its SHA-256 before using it (`model_downloads.py`). Sonara does not redistribute these files, but their terms still bind whoever uses them, so the download list shows each model's terms next to its button.

Reviewed 2026-12-01 from each model card at the pinned revision.

| Model | Source (pinned) | What the card says | Use |
|---|---|---|---|
| Piper John (medium) | `rhasspy/piper-voices` v1.0.0 | Data: LibriVox recordings, public domain. Fine-tuned from Bryce Beattie's "Kristin" voice | Unrestricted |
| Piper Bryce (medium) | `rhasspy/piper-voices` v1.0.0 | Data: the author's own recordings, released as public domain | Unrestricted |
| Piper Ryan (medium) | `rhasspy/piper-voices` v1.0.0 | Data: RyanSpeech, **CC BY-NC-SA 4.0**. Fine-tuned from Lessac (below) | **Non-commercial only. No longer offered** |
| Piper Lessac (medium) | `rhasspy/piper-voices` v1.0.0 | Data: Blizzard 2013 Lessac recordings, under Lessac Technologies' **research licence agreement** | **Non-commercial research only. No longer offered** |
| Kokoro v1.0 | `thewh1teagle/kokoro-onnx` release `model-files-v1.1` (ONNX export of `hexgrad/Kokoro-82M`) | Weights: Apache-2.0; exporter: MIT | Unrestricted, with attribution |

Sonara is free for any use, commercial included, so it offers only models whose terms allow that: Ryan and Lessac were removed from the download list on 2026-12-02, and John is the default voice. A Ryan or Lessac voice that is already installed is left in place and stays usable; its name in the voice list says it is for non-commercial use only, and it is never chosen as the default over John or Bryce.

Local chat models (GGUF) are never downloaded by Sonara: you choose a file, and its licence is the one its publisher states.

## Runtimes bundled with every installer

| Component | Licence | Notes |
|---|---|---|
| Sonara | GPL-3.0-only | |
| piper-tts (`OHF-Voice/piper1-gpl`) and its eSpeak NG data | GPL-3.0-or-later | In the frozen runtime |
| onnxruntime | MIT | |
| kokoro-onnx, espeakng-loader | MIT; eSpeak NG is GPL-3.0-or-later | |
| llama-cpp-python, llama.cpp | MIT | |
| Poppler | GPL-2.0-or-later / GPL-3.0 | PDF text and page images, separate programs |
| Tesseract | Apache-2.0 | OCR, a separate program; see `packaging/THIRD_PARTY_RUNTIME.md` for its libraries |

Every Python, npm, Rust and (on Windows) MSYS2 component is listed with its declared licence in the release's CycloneDX SBOM; Rust crate licences are checked by `packaging/rust_licenses.py`.
