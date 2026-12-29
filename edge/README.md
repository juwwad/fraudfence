# Fraud Fence — offline edge prototype

A self-contained, **zero-paid-API** version of Fraud Fence's detection idea that
runs on a laptop or a small edge box. It reuses the Urdu/Roman-Urdu scam knowledge
already in the web app, adds a reviewable call-script dataset, simulates clean and
telephone-quality audio, and runs a two-stage local pipeline:

```
scripts.csv ──edge-tts──> clean 16 kHz WAV ──┐
      │                        │              │
      │                        └─ffmpeg/GSM──> 8 kHz noisy WAV
      │                                       │
      └──────────────┬────────────────────────┘
                     ▼
        Stage 1: faster-whisper tiny/base, INT8 CPU
                     ▼
        Stage 2: TF-IDF + LogisticRegression
                 (or INT8 ONNX transformer)
                     ▼
              scam / safe + P(scam)
```

Inference is fully offline. The only network step is `simulate_audio.py`, which
uses the free `edge-tts` endpoint to synthesise the review corpus; once the WAVs
exist, no network or paid API is needed. There is **no** OpenAI, Groq, OpenRouter,
or other paid API anywhere in `edge/`.

## Quick start

```bash
cd edge
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
# ffmpeg is a system dependency:
#   Debian/Ubuntu: sudo apt-get install -y ffmpeg
#   macOS:         brew install ffmpeg

make smoke     # 2 scam + 2 safe, tiny model, end-to-end
make all       # 100 scripts, tiny + base, full BENCHMARKS.md
```

Run one file:

```bash
python edge_pipeline.py --audio audio/clean/S01.wav --model tiny
python edge_pipeline.py --audio audio/degraded8k/S01.wav --model base
python scam_classifier.py "Aap ka OTP bata dein warna account band ho jaye ga"
```

## What is in here

| Path | Purpose |
|---|---|
| `data/scripts.csv` | 50 scam + 50 safe scripts (25 Urdu / 25 Roman Urdu per class), ready to review and edit |
| `data/seed_patterns.json` | Word lists and examples extracted read-only from `lib/heuristics.js`, `lib/judge.js`, `lib/heuristics.test.js` |
| `extract_seed.py` | Regenerates `data/seed_patterns.json` from the existing app |
| `simulate_audio.py` | edge-tts Urdu voices + ffmpeg: clean 16 kHz and 8 kHz GSM-style noisy WAVs |
| `scam_classifier.py` | TF-IDF + LogisticRegression baseline; auto-loads an INT8 ONNX transformer if present |
| `train_classifier.py` | Trains on the train split, saves `models/scam_classifier.joblib` + meta |
| `edge_pipeline.py` | Two-stage inference (ASR → classifier) and a CLI |
| `eval.py` | Clean vs 8 kHz benchmark; writes `BENCHMARKS.md` |
| `notebooks/kaggle_finetune.ipynb` | Kaggle T4 notebook: fine-tune a small multilingual transformer → INT8 ONNX |
| `automation/` | One-command pipeline, smoke script, and a GitHub Actions template |
| `BENCHMARKS.md` | Generated latency / RAM / accuracy / precision / recall report |

## The dataset

`data/scripts.csv` has one row per call:

| Column | Meaning |
|---|---|
| `id` | Stable ID (`S01`–`S50` scam, `B01`–`B50` safe) |
| `label` | `scam` or `safe` |
| `category` | Scam family or normal-call topic |
| `language` | `urdu` or `roman_urdu` |
| `voice` | `ur-PK-AsadNeural` or `ur-PK-UzmaNeural` |
| `text` | The spoken script |
| `notes` | Short English description for reviewers |
| `source` | `repo_reuse` (derived from the existing app) or `synthetic` |

Scam coverage includes bank OTP/card/impersonation, Easypaisa/JazzCash,
prize/lottery, family emergency, job/visa, Benazir/government payment, tax refund,
utility, courier/customs, investment and loan-fee scams. Safe calls include normal
bank notices, wallet receipts, family calls, genuine interview scheduling, bills,
courier delivery, appointments, shop orders and wrong numbers.

22 rows are marked `repo_reuse` because they directly extend examples or word lists
from the existing app. See [`SEED_MATERIAL.md`](./SEED_MATERIAL.md) and
[`data/README.md`](./data/README.md).

## Audio conditions

`simulate_audio.py` writes:

- `audio/clean/<id>.wav` — 16 kHz mono PCM, loudness-normalised.
- `audio/degraded8k/<id>.wav` — 8 kHz mono, 300–3400 Hz band-pass, a real
  `libgsm` encode/decode round trip, and low-level pink noise.

The degraded track models a narrow-band phone line. It is not packet loss,
reverberation, or a claim about any carrier's codec.

## Classifier and ONNX drop-in

The baseline is a scikit-learn `FeatureUnion` of word (1–2 gram) and character
(2–5 gram) TF-IDF, followed by LogisticRegression. It is saved as
`models/scam_classifier.joblib` with a JSON metadata file.

`scam_classifier.py` checks for these files in `models/`:

```
scam_classifier_int8.onnx
scam_classifier_int8.tokenizer.json
scam_classifier_meta.json
```

If the ONNX pair exists, the text stage switches to the INT8 transformer
automatically; otherwise it uses the joblib baseline. The ONNX files are produced
by `notebooks/kaggle_finetune.ipynb` on a free Kaggle T4 GPU. No code changes are
needed to drop them in.

## Benchmark

`eval.py` runs each model/condition in a fresh subprocess so peak RSS is clean. It
reports accuracy, scam precision/recall/F1, safe recall, confusion matrices,
per-language accuracy, STT/classifier/end-to-end latency, real-time factor and peak
resident memory. The generated report is [`BENCHMARKS.md`](./BENCHMARKS.md).

## Automation

```bash
make setup     # create .venv and install requirements
make seed      # extract seed material from the web app
make audio     # synthesise all clean + degraded WAVs
make train     # train on the split (tiny + base ASR views)
make eval      # write BENCHMARKS.md
make smoke     # fast end-to-end subset
```

`automation/run_pipeline.sh` does the full sequence. `automation/smoke.sh` is the
fast CI subset. `automation/github-actions-edge-smoke.yml` is a ready-to-copy
workflow template; because all new work must stay under `edge/`, it lives here and
must be copied to `.github/workflows/edge-smoke.yml` to run on GitHub.

## Limitations

- The corpus is synthetic TTS from two voices. It is a reproducible smoke/benchmark
  set, not a field dataset. Real callers, accents, crosstalk and code-switching are
  harder.
- The 8 kHz track is a GSM round trip plus band-pass and noise; it does not model
  packet loss, jitter or reverberation.
- `tiny` and `base` are CPU INT8 models chosen for an edge budget. `base` is more
  accurate but slower.
- The baseline classifier is trained on 70 scripts (plus ASR views). It is a
  baseline, not a production model.
- The notebook is provided ready to run, but it was not executed here because this
  environment has no GPU. Its cells are syntax-checked. The ONNX loader path was
  exercised with a small synthetic ONNX model, and the local end-to-end smoke test
  covers the two-stage pipeline. The real transformer must be produced on Kaggle
  or another GPU host.

## Existing app is untouched

No file in `api/`, `lib/`, `public/` or the root build configuration was modified.
`edge/extract_seed.py` reads the app's detection rules read-only.
