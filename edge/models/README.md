# `edge/models` — generated model artefacts

This directory is **generated** and git-ignored. Recreate it with:

```bash
cd edge
python train_classifier.py --whisper-model tiny,base
```

## Files

| File | Produced by | Purpose |
|---|---|---|
| `scam_classifier.joblib` | `train_classifier.py` | TF-IDF + LogisticRegression baseline |
| `scam_classifier_meta.json` | `train_classifier.py` | Metrics, split info, feature count, ONNX label order |
| `whisper/` | faster-whisper | Downloaded CTranslate2 Whisper models (`tiny`, `base`) |
| `asr_cache/` | `train_classifier.py` | Cached clean-audio transcripts per Whisper model |
| `scam_classifier_int8.onnx` | `notebooks/kaggle_finetune.ipynb` | Optional INT8 transformer, auto-detected |
| `scam_classifier_int8.tokenizer.json` | `notebooks/kaggle_finetune.ipynb` | Tokenizer for the ONNX model |
| `scam_classifier_meta.json` | notebook | Overwrites the baseline meta with ONNX metadata |

## ONNX drop-in contract

Copy the three files from the Kaggle notebook into this directory:

```
scam_classifier_int8.onnx
scam_classifier_int8.tokenizer.json
scam_classifier_meta.json
```

`edge/scam_classifier.py` prefers the ONNX pair when both files exist. It feeds
two int64 tensors, `input_ids` and `attention_mask`, takes the `logits` output and
applies softmax. The label order is `["safe", "scam"]` (index 1 is scam). Keep the
joblib baseline in place as a fallback.

To force the baseline even when ONNX exists:

```bash
python edge_pipeline.py --audio ../audio/clean/S01.wav --model tiny
# set backend explicitly in code:
python -c "from scam_classifier import ScamTextClassifier; print(ScamTextClassifier(backend='joblib').predict('aap ka otp bata dein'))"
```
