#!/usr/bin/env python3
"""Train the offline TF-IDF + LogisticRegression scam classifier.

The classifier is trained only on the train split in ``edge/data/split.json``.
By default it sees two views of every training script:

1. the authored ground-truth text from ``scripts.csv``;
2. the local Whisper transcript of the clean TTS audio, when available.

The second view is optional but makes the text stage robust to the kinds of
spelling errors a small quantised ASR model makes. Pass
``--text-source script`` for a pure text-only baseline.

The saved artifact is a plain joblib dict (``vectorizer``, ``classifier``,
``meta``). ``edge/scam_classifier.py`` loads it, and also knows how to load an
INT8 ONNX transformer instead, so the Kaggle export can be dropped in later.
"""

from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
from sklearn.metrics import accuracy_score, f1_score, precision_score, recall_score
from sklearn.model_selection import cross_val_score, train_test_split
from sklearn.pipeline import Pipeline

from audio_utils import load_audio_16k
from scam_classifier import build_classifier, build_vectorizer, normalise

EDGE = Path(__file__).resolve().parent
DATA = EDGE / "data" / "scripts.csv"
SPLIT = EDGE / "data" / "split.json"
MODEL = EDGE / "models" / "scam_classifier.joblib"
META = EDGE / "models" / "scam_classifier_meta.json"
ASR_CACHE = EDGE / "models" / "asr_cache"


def read_rows(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def make_split(rows: list[dict], seed: int, test_size: float = 0.3) -> dict:
    ids = [row["id"] for row in rows]
    strata = [f"{row['label']}|{row['language']}" for row in rows]
    train_ids, test_ids = train_test_split(
        ids, test_size=test_size, random_state=seed, stratify=strata
    )
    return {
        "seed": seed,
        "test_size": test_size,
        "created_by": "edge/train_classifier.py",
        "train": sorted(train_ids),
        "test": sorted(test_ids),
    }


def load_split(rows: list[dict], path: Path, seed: int, new_split: bool) -> dict:
    known = {row["id"] for row in rows}
    if path.exists() and not new_split:
        split = json.loads(path.read_text(encoding="utf-8"))
        if set(split["train"]) | set(split["test"]) == known:
            print(f"using existing split {path} ({len(split['train'])} train / {len(split['test'])} test)")
            return split
        print(f"split {path} does not match the CSV; rebuilding")
    split = make_split(rows, seed)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(split, indent=2) + "\n", encoding="utf-8")
    print(f"wrote split {path} ({len(split['train'])} train / {len(split['test'])} test)")
    return split


def transcribe_clean(
    rows: list[dict], model_sizes: list[str], cache_root: Path, compute_type: str
) -> dict[str, dict[str, str]]:
    from faster_whisper import WhisperModel

    transcripts: dict[str, dict[str, str]] = {row["id"]: {} for row in rows}
    for model_size in model_sizes:
        cache_dir = cache_root / model_size
        cache_dir.mkdir(parents=True, exist_ok=True)
        model = WhisperModel(
            model_size,
            device="cpu",
            compute_type=compute_type,
            download_root=str(EDGE / "models" / "whisper"),
        )
        for index, row in enumerate(rows, start=1):
            cache = cache_dir / f"{row['id']}.txt"
            if cache.exists():
                transcripts[row["id"]][model_size] = cache.read_text(encoding="utf-8").strip()
                continue
            audio_path = EDGE / "audio" / "clean" / f"{row['id']}.wav"
            if not audio_path.exists():
                continue
            audio = load_audio_16k(audio_path)
            segments, _ = model.transcribe(
                audio,
                language="ur",
                beam_size=1,
                vad_filter=False,
                condition_on_previous_text=False,
            )
            text = " ".join(segment.text.strip() for segment in segments).strip()
            cache.write_text(text + "\n", encoding="utf-8")
            transcripts[row["id"]][model_size] = text
            print(
                f"  asr[{model_size}] {index:>3}/{len(rows)} {row['id']} {text[:70]}",
                flush=True,
            )
    return transcripts


def build_training_texts(
    rows: list[dict], transcripts: dict[str, dict[str, str]], text_source: str
) -> tuple[list[str], list[int]]:
    texts: list[str] = []
    labels: list[int] = []
    missing_asr = 0
    for row in rows:
        label = 1 if row["label"] == "scam" else 0
        if text_source in {"script", "hybrid"}:
            texts.append(row["text"])
            labels.append(label)
        if text_source in {"asr", "hybrid"}:
            views = transcripts.get(row["id"], {})
            usable = [text for text in views.values() if text.strip()]
            if usable:
                for text in usable:
                    texts.append(text)
                    labels.append(label)
            else:
                missing_asr += 1
    if missing_asr:
        print(f"warning: {missing_asr} training rows had no clean ASR transcript")
    return texts, labels


def scores(y_true: list[int], y_pred: list[int]) -> dict:
    return {
        "accuracy": round(accuracy_score(y_true, y_pred), 4),
        "precision": round(precision_score(y_true, y_pred, zero_division=0), 4),
        "recall": round(recall_score(y_true, y_pred, zero_division=0), 4),
        "f1": round(f1_score(y_true, y_pred, zero_division=0), 4),
        "n": len(y_true),
    }


def evaluate_texts(vectorizer, classifier, rows: list[dict], texts: dict[str, str], name: str) -> dict:
    selected = [row for row in rows if texts.get(row["id"], "").strip()]
    if not selected:
        return {"n": 0}
    matrix = vectorizer.transform([normalise(texts[row["id"]]) for row in selected])
    probs = classifier.predict_proba(matrix)[:, 1]
    preds = (probs >= 0.5).astype(int).tolist()
    truth = [1 if row["label"] == "scam" else 0 for row in selected]
    result = scores(truth, preds)
    print(f"  {name:<18} {result}")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument("--split", type=Path, default=SPLIT)
    parser.add_argument("--model-out", type=Path, default=MODEL)
    parser.add_argument("--meta-out", type=Path, default=META)
    parser.add_argument("--asr-cache", type=Path, default=ASR_CACHE)
    parser.add_argument("--whisper-model", default="tiny", help="comma-separated, e.g. tiny,base")
    parser.add_argument("--compute-type", default="int8")
    parser.add_argument(
        "--text-source",
        choices=["script", "asr", "hybrid"],
        default="hybrid",
        help="train on authored text, ASR transcripts, or both (default hybrid)",
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--new-split", action="store_true", help="rebuild split.json")
    args = parser.parse_args()

    rows = read_rows(args.data)
    split = load_split(rows, args.split, args.seed, args.new_split)
    by_id = {row["id"]: row for row in rows}
    train_rows = [by_id[item] for item in split["train"]]
    test_rows = [by_id[item] for item in split["test"]]

    model_sizes = [item.strip() for item in args.whisper_model.split(",") if item.strip()]
    transcripts: dict[str, dict[str, str]] = {}
    if args.text_source in {"asr", "hybrid"}:
        print(
            f"transcribing clean audio with faster-whisper {','.join(model_sizes)} "
            f"({args.compute_type})"
        )
        transcripts = transcribe_clean(train_rows, model_sizes, args.asr_cache, args.compute_type)
        test_transcripts = transcribe_clean(
            test_rows, model_sizes, args.asr_cache, args.compute_type
        )
    else:
        test_transcripts = {}

    texts, labels = build_training_texts(train_rows, transcripts, args.text_source)
    print(f"training texts: {len(texts)} from {len(train_rows)} scripts")

    cv_pipeline = Pipeline(
        [
            ("vectorizer", build_vectorizer()),
            ("classifier", build_classifier(args.seed)),
        ]
    )
    cv_scores = cross_val_score(cv_pipeline, texts, labels, cv=5, scoring="f1")
    print(f"5-fold CV F1: {cv_scores.mean():.4f} +/- {cv_scores.std():.4f}")

    vectorizer = build_vectorizer()
    matrix = vectorizer.fit_transform([normalise(text) for text in texts])
    classifier = build_classifier(args.seed)
    classifier.fit(matrix, labels)
    print(f"features: {matrix.shape[1]}")

    script_texts = {row["id"]: row["text"] for row in test_rows}
    script_result = evaluate_texts(vectorizer, classifier, test_rows, script_texts, "test script text")
    asr_results: dict[str, dict] = {}
    for model_size in model_sizes:
        model_texts = {
            row["id"]: test_transcripts.get(row["id"], {}).get(model_size, "")
            for row in test_rows
        }
        asr_results[model_size] = evaluate_texts(
            vectorizer, classifier, test_rows, model_texts, f"test {model_size} ASR"
        )

    meta = {
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "model_type": "tfidf_word_char__logistic_regression",
        "text_source": args.text_source,
        "whisper_models": model_sizes,
        "compute_type": args.compute_type,
        "train_rows": len(train_rows),
        "train_texts": len(texts),
        "test_rows": len(test_rows),
        "seed": args.seed,
        "cv_f1_mean": round(float(cv_scores.mean()), 4),
        "cv_f1_std": round(float(cv_scores.std()), 4),
        "holdout_script": script_result,
        "holdout_clean_asr": asr_results,
        "feature_count": int(matrix.shape[1]),
        "labels": ["safe", "scam"],
        "onnx_labels": ["safe", "scam"],
        "max_length": 128,
        "threshold": 0.5,
        "notes": "Baseline for edge; replace with INT8 ONNX via edge/notebooks/kaggle_finetune.ipynb",
    }
    args.model_out.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump({"vectorizer": vectorizer, "classifier": classifier, "meta": meta}, args.model_out)
    args.meta_out.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(f"saved model: {args.model_out}")
    print(f"saved meta : {args.meta_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
