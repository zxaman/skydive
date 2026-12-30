# Local speech-recognition engine evaluation (OD-21)

- **Status: EVALUATION ONLY. NOTHING SELECTED OR INSTALLED.** This document compares candidates and gives a
  recommendation. The dependency decision is **pending owner approval** (OD-21). No package has been added to
  `pyproject.toml`, no model has been downloaded, and no audio was processed.
- **Date:** 2026-12-30. **Related:** [voice proposal](VOICE-PUSH-TO-TALK-PROPOSAL.md) (V1–V8, §5, §6),
  [owner approval package](../phase3/OWNER-APPROVAL-PACKAGE.md) (OD-21).
- **Method:** public documentation and published benchmark figures, read in this session. Figures from third parties are
  marked as such. **No engine was run on Windows, and no Hinglish measurement exists for any candidate.** Every accuracy
  number below is a read-speech benchmark, not a Skydive result.

---

## 1. Requirements (from the voice proposal)

| # | Requirement | Source |
|---|---|---|
| S-1 | Runs fully offline on the user's Windows PC after setup | Proposal §4 (local-only), R20 |
| S-2 | Accepts English, Hindi and Hinglish (code-mixed) speech | R5, V7 |
| S-3 | Short utterances (push-to-talk, typically seconds to under about 30 s) | Proposal §3 |
| S-4 | Works on a CPU-only Windows PC; GPU optional | Owner hardware unknown (Q-V2) |
| S-5 | Permissive licence compatible with a distributable MVP | Dependency rule (approval first) |
| S-6 | No audio sent to a cloud service | R20, OD-21 |
| S-7 | Small integration surface in the Python desktop agent | ADR-008 D9; module isolation |

Excluded before comparison: cloud speech APIs (violate S-6), and any engine whose licence is not verified as permissive.

## 2. Candidates

| Engine | What it is | Licence (verified) | Notes |
|---|---|---|---|
| **faster-whisper** (SYSTRAN) + CTranslate2 | Python library, Whisper weights on the CTranslate2 engine | **MIT** (faster-whisper); **MIT** (CTranslate2); Whisper weights MIT (OpenAI) | `pip install faster-whisper`; PyAV bundles FFmpeg libraries |
| **whisper.cpp** (ggml) | C/C++ runtime for the same Whisper weights | **MIT** | No Python package in scope; Windows binaries are not in the stable release (see §3) |
| **Vosk** (Alpha Cephei) | Kaldi-based offline recogniser with per-language models | **Apache-2.0** (library and the Hindi model `vosk-model-small-hi-0.22`) | Not Whisper-based; small models are light |

**Not evaluated in depth (recorded, not recommended now):** Sherpa-ONNX, NVIDIA NeMo / AI4Bharat Indic models. Their
licences, Windows packaging and Hinglish behaviour were not verified in this round. They may be reconsidered if
faster-whisper fails the benchmark in §6.

## 3. Comparison

### 3.1 Summary table

| Criterion | faster-whisper (CTranslate2) | whisper.cpp | Vosk (small Hindi model) |
|---|---|---|---|
| **Windows compatibility** | pip wheels for CTranslate2 on Windows; CPU works without CUDA. GPU needs NVIDIA cuBLAS and cuDNN 9 installed separately (project guidance). **Not run on Windows here.** | Windows is a supported platform. The stable release lists no binaries, so a build from source or a pre-release nightly build is needed. **Not run.** | Windows support is claimed by the project; not verified in this round. **Not run.** |
| **English accuracy** | Strong for read speech. Large-v3 family is the reference. | Same weights, same accuracy class. | Small model: upstream WER 9.85 on LibriSpeech test-clean for the English US small model (different model, not compared directly). |
| **Hindi accuracy (read speech)** | OpenAI figures (secondary sources): FLEURS Hindi WER **large-v3 17.0**, **turbo 18.5**, **small 38.4**, **tiny 102.3**. Third-party CPU run (40 FLEURS clips, int8): turbo **29.5%**, small **53.8%**, base **107%**. Another 20-clip run: large-v3 **about 24.7%** WER (75.3% correct). Normalisation differs between sources, so they are not directly comparable. | Same Whisper weights, so similar figures expected (not measured here). | Upstream model card: small Hindi **WER 20.89** (IITM Challenge) and **24.72** (MUCS Challenge); big Hindi model **14.85** and **14.83 / 13.11**. Upstream figures on the project's own test sets, not FLEURS. |
| **Hinglish (code-mixed)** | **Not measured.** Whisper decodes one language per file. Code-mixed speech can be decoded as one language, and the other language's words may be lost or spelled wrongly. Output script can be Devanagari or Latin. (Third-party run: turbo output was 99% Devanagari for Hindi clips.) | Same behaviour expected. | **Not measured.** Small models have limited vocabulary; English words in a Hindi sentence are a known risk. Not verified. |
| **CPU requirements** | Third-party laptop CPU, int8 (not reproduced here, RTF = processing time ÷ audio time): turbo **RTF 1.39** (slower than real time), small **0.96**, base **0.21**. **Turbo is too slow on that CPU for a responsive push-to-talk.** | Project memory figures (RAM at runtime): tiny ~273 MB, base ~388 MB, small ~852 MB, medium ~2.1 GB, large ~3.9 GB. CPU speed not published here. | Upstream: small model about 300 MB runtime memory; the project describes small models as suitable for desktop use. Speed not measured here. |
| **RAM / VRAM** | Third-party GPU figures at fp16: large-v3 ~3 GB VRAM, turbo ~2 GB. int8 roughly halves. **CPU RAM not verified.** | See above. | See above. |
| **Model download size** (disk) | tiny ~78 MB, base ~148 MB, small ~486 MB, medium ~1.53 GB, **large-v3-turbo ~1.5 GB**, large-v3 ~3.1 GB (CTranslate2 builds on Hugging Face, third-party measurement). | tiny 75 MiB, base 142 MiB, small 466 MiB, medium 1.5 GiB, large-v3 2.9 GiB, large-v3-turbo 1.5 GiB; **q5_0 quantised turbo 547 MiB** (project table). | Small Hindi 0.22 zip about **44 MB** (42M model). Big Hindi 0.22 model **about 1.5 GB** (upstream). |
| **Licence** | MIT (all parts). Model weights MIT. | MIT (runtime). Model weights MIT. | Apache-2.0 (library and model). |
| **Offline operation** | Yes, after the model files are on disk. The first run downloads the model from Hugging Face unless the files are supplied (see §5). | Yes, after the model file is on disk. Download from Hugging Face is the same kind of step. | Yes, after the model folder is on disk. Download from alphacephei.com. |
| **Integration complexity** | **Low.** Python API, `WhisperModel(...).transcribe(...)`. One runtime dependency family (CTranslate2, PyAV, tokenizers). Known compatibility risk: a newer PyAV release removed an option that faster-whisper 1.2.1 uses (third-party report; **verify before pinning**). | **Medium to high.** Needs a native binary or build step; Python bindings exist but were not evaluated. Process boundary or ctypes. | **Low to medium.** Python package; streaming API suits live capture; 16 kHz mono PCM input. No FFmpeg. Windows packaging not verified. |
| **Punctuation / output** | Yes (Whisper punctuation and casing). | Yes. | Usually no punctuation in raw output. |
| **Timestamps / VAD** | Word timestamps available. Built-in Silero VAD filter. **VAD is not required for push-to-talk**, which ends on key release. | Available. | Streaming endpointing. |

### 3.2 Notes on the sources

- **Benchmarks are read speech** (FLEURS, Common Voice, LibriSpeech). Real dictation has room noise, microphone quality and
  mixed-language speech. Expect higher error rates.
- **Normalisation differs** between sources, so Hindi WER from different publishers must not be compared as a ranking.
- **OpenAI's per-language tables** are reproduced by secondary sites. They should be checked against OpenAI's own README
  before any product claim.
- The Hindi figures for Whisper vary widely (about 17% to about 29% WER for large-v3 depending on the source and
  normalisation). This range is itself a reason to measure on owner samples.

## 4. Recommendation

**Recommend faster-whisper (MIT, CTranslate2) as the single candidate.** Reasons:

1. **Licence:** MIT throughout, including the model weights. This meets S-5.
2. **Language coverage:** Whisper has the best published Hindi figures of the three candidates. Vosk's small Hindi model is much smaller, and its upstream WER is higher on its own test sets.
3. **Integration:** a Python API with a small dependency set (S-7).
4. **Offline:** runs fully offline once the model is on disk (S-1, S-6).

**Model choice is not decided here.** It depends on the owner's Windows PC and on the owner's samples:

| Option | Accuracy evidence | Speed evidence | Disk | When it fits |
|---|---|---|---|---|
| `large-v3-turbo` (int8) | Best Hindi figure of the turbo family (FLEURS 18.5% WER, OpenAI) | RTF 1.39 on one third-party laptop CPU (too slow); faster on an NVIDIA GPU | ~1.5 GB | Owner PC has a suitable NVIDIA GPU, or the CPU benchmark is acceptable |
| `small` (int8) | FLEURS 38.4% WER (OpenAI); 53.8% in a third-party run | RTF 0.96 on the same CPU (borderline) | ~486 MB | CPU-only PC; lower accuracy accepted |
| `base` / `tiny` | Not acceptable for Hindi (107% and 102% WER) | Fast | 148 MB / 78 MB | Not recommended for Hindi or Hinglish |

**Provisional proposal (not approved):** offer `small` as the CPU default and `large-v3-turbo` as the option when the
hardware benchmark passes. Let the owner choose in settings.

## 5. Conditions before any dependency is approved

1. **Owner approves the dependency** (`faster-whisper` and its packages). Under the project rule, any new dependency needs
   owner approval. The current `pyproject.toml` contains only `httpx`, so nothing has changed.
2. **Model download source approved.** The model is fetched from Hugging Face on first use under the current library
   behaviour. That is a new outbound host for the voice feature. Options: (a) explicit, user-initiated download with a
   progress view and a stated size and host; (b) an operator-supplied model folder. **Recommendation: (a), explicit and
   disclosed; no silent download.** A download is not "internet required" once the files are local, but the step must be
   visible. *Q-V3, owner decision.*
3. **Version pins verified on Windows** (faster-whisper, CTranslate2, PyAV). No pin until a Windows install has been run.
4. **No cloud fallback.** If the local engine fails, the voice feature reports an error. It does not send audio elsewhere (S-6).
5. **Output script decision (Q-V1).** Hinglish output may mix Devanagari and Latin. The MVP keeps the recogniser's
   script as it is and does not transliterate. The owner must confirm this, or ask for another policy.

## 6. Benchmark plan (V7, before default selection)

Run only after dependency approval and on the owner's Windows PC. No Linux result counts as Windows evidence.

- **Samples:** owner-recorded clips, 20 per language: English, Hindi, Hinglish. Reference transcripts written by the owner.
  Include some clips with room noise. Store clips outside Git (the repository must not contain owner audio without
  approval).
- **Metrics per engine and model:** word error rate and character error rate, reported separately for each language;
  script breakdown for Hinglish; **time to text** for a 5 s and a 15 s clip on the target PC (median of 5 runs); peak RAM
  and VRAM; first-run model load time.
- **Decision rule (proposed; owner sets the final numbers):** choose the largest model whose median time to text for a
  10-second clip is within the owner's accepted wait. Do not choose a model that fails Hinglish acceptance.
- **Acceptance numbers are not set here.** They are for the owner to choose (V7).

## 7. Risks

| Risk | Effect | Mitigation |
|---|---|---|
| Hinglish accuracy unknown for every engine | Voice may feel unreliable for the owner's real speech | Owner benchmark (§6) before the M5b gate |
| Turbo too slow on CPU | Poor push-to-talk experience | `small` default; GPU option; measured time-to-text gate |
| Large model download (1.5 GB) | Slow first run; disk use | Explicit download with size shown (Q-V3) |
| PyAV / CTranslate2 version drift | Install failures on Windows | Pin after Windows verification |
| Microphone device issues | Capture failure | Separate capture layer with explicit errors (proposal §4) |
| Licence drift in model files | Compliance | Record licence and SHA-256 of model files in the M5b notes |

## 8. Decision requested (OD-21)

- **Option A (recommended):** faster-whisper, with `small` as the CPU default and `large-v3-turbo` as an option after the §6 benchmark. Dependency approval comes **after** the owner reviews this document.
- **Option B:** whisper.cpp runtime. Accepted only if faster-whisper fails the Windows benchmark. Higher integration cost.
- **Option C:** Vosk small Hindi model. Accepted only if the owner's hardware cannot run Whisper in time. Lower Hindi accuracy on upstream figures; Hinglish unverified.
- **Option D:** a cloud speech API. **Excluded** by OD-21 and R20.

**Status: PENDING OWNER APPROVAL. Nothing is selected, installed or downloaded.**
