#!/usr/bin/env python3
"""Benchmark the offline edge pipeline on clean vs 8 kHz telephone audio.

Each model/condition pair runs in a fresh subprocess so the reported peak RSS
is not polluted by a previously loaded model. Results are written to
``edge/BENCHMARKS.md``.

Metrics: accuracy, scam precision, scam recall, F1, safe recall, confusion
matrix, STT latency, classifier latency, end-to-end latency, real-time factor
and peak resident memory. Use ``--limit 6`` for a smoke run.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import platform
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import psutil
from sklearn.metrics import accuracy_score, confusion_matrix, f1_score, precision_score, recall_score

from audio_utils import peak_rss_mb
from scam_classifier import DEFAULT_META

EDGE = Path(__file__).resolve().parent
DATA = EDGE / "data" / "scripts.csv"
SPLIT = EDGE / "data" / "split.json"
AUDIO = EDGE / "audio"
DEFAULT_OUT = EDGE / "BENCHMARKS.md"
CONDITIONS = {"clean": "clean", "degraded8k": "degraded8k"}


def read_rows(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def selected_test_rows(args: argparse.Namespace) -> list[dict]:
    rows = read_rows(args.data)
    by_id = {row["id"]: row for row in rows}
    split = json.loads(args.split.read_text(encoding="utf-8"))
    ids = split["test"]
    if args.ids:
        wanted = {item.strip() for item in args.ids.split(",") if item.strip()}
        ids = [item for item in ids if item in wanted]
    if args.limit:
        ids = ids[: args.limit]
    return [by_id[item] for item in ids]


def summarise(results: list[dict]) -> dict:
    if not results:
        return {"n": 0}
    y_true = [1 if row["true_label"] == "scam" else 0 for row in results]
    y_pred = [1 if row["label"] == "scam" else 0 for row in results]
    matrix = confusion_matrix(y_true, y_pred, labels=[0, 1])
    tn, fp, fn, tp = (int(value) for value in matrix.ravel())
    stt = np.array([row["stt_ms"] for row in results], dtype=float)
    classify = np.array([row["classify_ms"] for row in results], dtype=float)
    total = np.array([row["total_ms"] for row in results], dtype=float)
    rtf = np.array([row["rtf"] for row in results if row.get("rtf") is not None], dtype=float)
    return {
        "n": len(results),
        "accuracy": round(accuracy_score(y_true, y_pred), 4),
        "precision": round(precision_score(y_true, y_pred, zero_division=0), 4),
        "recall": round(recall_score(y_true, y_pred, zero_division=0), 4),
        "f1": round(f1_score(y_true, y_pred, zero_division=0), 4),
        "safe_recall": round(tn / (tn + fp), 4) if (tn + fp) else None,
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "avg_stt_ms": round(float(stt.mean()), 2),
        "p95_stt_ms": round(float(np.percentile(stt, 95)), 2),
        "avg_classify_ms": round(float(classify.mean()), 3),
        "avg_total_ms": round(float(total.mean()), 2),
        "avg_rtf": round(float(rtf.mean()), 4) if rtf.size else None,
        "avg_audio_s": round(float(np.mean([row["audio_duration_s"] for row in results])), 2),
    }


def language_breakdown(results: list[dict]) -> dict[str, dict]:
    output = {}
    for language in ("urdu", "roman_urdu"):
        subset = [row for row in results if row["language"] == language]
        if subset:
            output[language] = summarise(subset)
    return output


def run_worker(args: argparse.Namespace) -> int:
    from edge_pipeline import EdgePipeline

    rows = selected_test_rows(args)
    pipeline = EdgePipeline(
        whisper_model=args.model,
        compute_type=args.compute_type,
        classifier=None,
    )
    warmup_ms = 0.0 if args.no_warmup else pipeline.warmup()
    results: list[dict] = []
    missing: list[str] = []
    for index, row in enumerate(rows, start=1):
        path = AUDIO / CONDITIONS[args.condition] / f"{row['id']}.wav"
        if not path.exists():
            missing.append(row["id"])
            continue
        result = pipeline.analyse_file(path)
        result.update(
            {
                "id": row["id"],
                "true_label": row["label"],
                "category": row["category"],
                "language": row["language"],
            }
        )
        results.append(result)
        print(
            f"[{args.model}/{args.condition}] {index:>3}/{len(rows)} {row['id']} "
            f"true={row['label']:<4} pred={result['label']:<4} "
            f"p={result['scam_probability']:.3f} stt={result['stt_ms']:.0f}ms",
            flush=True,
        )
    payload = {
        "model": args.model,
        "condition": args.condition,
        "compute_type": args.compute_type,
        "classifier_backend": pipeline.classifier.backend_name,
        "model_load_ms": pipeline.load_ms,
        "warmup_ms": warmup_ms,
        "peak_rss_mb": peak_rss_mb(),
        "missing": missing,
        "results": results,
    }
    Path(args.worker_out).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


def environment_lines() -> list[str]:
    import faster_whisper
    import sklearn

    try:
        ffmpeg = subprocess.run(
            ["ffmpeg", "-version"], capture_output=True, text=True, check=True
        ).stdout.splitlines()
        ffmpeg_line = ffmpeg[0] if ffmpeg else "unknown"
    except (FileNotFoundError, subprocess.CalledProcessError):
        ffmpeg_line = "ffmpeg not found (pre-generated WAVs still work)"
    memory_gb = psutil.virtual_memory().total / (1024**3)
    lines = [
        f"- Python: `{platform.python_version()}` on `{platform.platform()}`",
        f"- CPU: {os.cpu_count()} logical cores, {memory_gb:.1f} GiB RAM",
        f"- ffmpeg: `{ffmpeg_line}`",
        f"- faster-whisper: `{faster_whisper.__version__}`",
        f"- scikit-learn: `{sklearn.__version__}`, numpy: `{np.__version__}`",
        "- Compute: CPU only, Whisper `int8`, classifier TF-IDF + LogisticRegression",
    ]
    return lines


def markdown(payloads: list[dict], args: argparse.Namespace, test_rows: list[dict]) -> str:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    meta = json.loads(DEFAULT_META.read_text(encoding="utf-8")) if DEFAULT_META.exists() else {}
    label_counts = Counter(row["label"] for row in test_rows)
    language_counts = Counter(row["language"] for row in test_rows)
    lines = [
        "# Fraud Fence offline edge benchmarks",
        "",
        f"Generated by `python edge/eval.py` on {now}.",
        "",
        "This is a **100% offline** two-stage pipeline: local faster-whisper ASR,",
        "then a local TF-IDF + LogisticRegression classifier. No cloud LLM, speech",
        "or paid API is called during evaluation.",
        "",
        "## Setup",
        "",
        "### Environment",
        "",
        *environment_lines(),
        "",
        "### Classifier",
        "",
        f"- Artifact: `edge/models/scam_classifier.joblib`",
        f"- Type: `{meta.get('model_type', 'unknown')}`",
        f"- Training text source: `{meta.get('text_source', 'unknown')}`",
        f"- Training scripts: {meta.get('train_rows', '?')} train rows, "
        f"{meta.get('train_texts', '?')} training texts, {meta.get('feature_count', '?')} features",
        f"- 5-fold CV F1: {meta.get('cv_f1_mean', '?')} +/- {meta.get('cv_f1_std', '?')}",
        f"- Whisper models seen during training: `{meta.get('whisper_models', '?')}`",
        "",
        "### Test split",
        "",
        f"- Test scripts: {len(test_rows)} "
        f"({label_counts.get('scam', 0)} scam / {label_counts.get('safe', 0)} safe)",
        f"- Languages: {dict(language_counts)}",
        "- The split is created by `edge/train_classifier.py` and is not used for training.",
        "",
        "### Audio conditions",
        "",
        "- **clean**: 16 kHz mono PCM from edge-tts, loudness-normalised.",
        "- **degraded8k**: 8 kHz mono, 300-3400 Hz band-pass, a real GSM encode/decode",
        "  round trip, plus low-level pink noise. It models a narrow-band phone line,",
        "  not packet loss, reverb, or a specific carrier.",
        "",
        "## Results",
        "",
        "| Model | Condition | n | Accuracy | Scam precision | Scam recall | F1 | Safe recall | Peak RSS MiB | Load ms | Avg STT ms | p95 STT ms | Avg classify ms | Avg total ms | RTF |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    summaries: dict[tuple[str, str], dict] = {}
    for payload in payloads:
        summary = summarise(payload["results"])
        summaries[(payload["model"], payload["condition"])] = summary
        lines.append(
            "| {model} | {condition} | {n} | {accuracy} | {precision} | {recall} | {f1} | "
            "{safe_recall} | {rss} | {load} | {stt} | {p95} | {classify} | {total} | {rtf} |".format(
                model=payload["model"],
                condition=payload["condition"],
                n=summary.get("n", 0),
                accuracy=summary.get("accuracy", "-"),
                precision=summary.get("precision", "-"),
                recall=summary.get("recall", "-"),
                f1=summary.get("f1", "-"),
                safe_recall=summary.get("safe_recall", "-"),
                rss=payload["peak_rss_mb"],
                load=payload["model_load_ms"],
                stt=summary.get("avg_stt_ms", "-"),
                p95=summary.get("p95_stt_ms", "-"),
                classify=summary.get("avg_classify_ms", "-"),
                total=summary.get("avg_total_ms", "-"),
                rtf=summary.get("avg_rtf", "-"),
            )
        )

    lines.extend(["", "## Confusion matrices", "", "Rows are truth, columns are prediction.", ""])
    for payload in payloads:
        summary = summaries[(payload["model"], payload["condition"])]
        if not summary.get("n"):
            lines.append(f"### {payload['model']} / {payload['condition']}")
            lines.append("")
            lines.append("No audio files were found for this combination.")
            lines.append("")
            continue
        lines.extend(
            [
                f"### {payload['model']} / {payload['condition']}",
                "",
                "|  | predicted safe | predicted scam |",
                "|---|---:|---:|",
                f"| actual safe | {summary['tn']} | {summary['fp']} |",
                f"| actual scam | {summary['fn']} | {summary['tp']} |",
                "",
            ]
        )

    lines.extend(["## Per-language accuracy", "", "| Model | Condition | Urdu | Roman Urdu |", "|---|---|---:|---:|"])
    for payload in payloads:
        breakdown = language_breakdown(payload["results"])
        lines.append(
            "| {model} | {condition} | {urdu} | {roman} |".format(
                model=payload["model"],
                condition=payload["condition"],
                urdu=breakdown.get("urdu", {}).get("accuracy", "-"),
                roman=breakdown.get("roman_urdu", {}).get("accuracy", "-"),
            )
        )

    errors = [
        (payload, row)
        for payload in payloads
        for row in payload["results"]
        if row["label"] != row["true_label"]
    ]
    lines.extend(["", "## Misclassified test calls", ""])
    if errors:
        lines.extend(
            [
                "| Model | Condition | ID | Truth | Prediction | P(scam) | Transcript |",
                "|---|---|---|---|---|---:|---|",
            ]
        )
        for payload, row in errors:
            snippet = row["transcript"].replace("|", " ").replace("\n", " ")[:150]
            lines.append(
                f"| {payload['model']} | {payload['condition']} | {row['id']} | "
                f"{row['true_label']} | {row['label']} | {row['scam_probability']:.3f} | {snippet} |"
            )
    else:
        lines.append("No test call was misclassified in this run.")

    lines.extend(
        [
            "",
            "## How to read this",
            "",
            "- **Synthetic audio is an upper bound.** Every call is TTS from the same two",
            "  Urdu voices, with no human accents, code-switching noise, crosstalk or",
            "  spontaneous speech. Real callers will be harder.",
            "- **The classifier never sees test audio during training.** It is trained on",
            "  the train split only. In `hybrid` mode it sees both the authored text and",
            "  local Whisper transcripts of the *training* clean audio.",
            "- **RTF** is end-to-end wall time divided by audio duration. Below 1.0 means",
            "  faster than real time on this CPU.",
            "- **Peak RSS** is measured in a fresh subprocess per model/condition and",
            "  includes Python, the Whisper model, the classifier and audio buffers.",
            "- **Tiny vs base**: `tiny` is the fast fallback; `base` is more accurate but",
            "  slower and larger. The pipeline accepts either without code changes.",
            "- This benchmark measures the pipeline, not a production fraud rate. A",
            "  real deployment needs recorded, consented, labelled calls from the field.",
            "",
            "## Reproduce",
            "",
            "```bash",
            "cd edge",
            "python -m venv .venv && . .venv/bin/activate",
            "pip install -r requirements.txt",
            "python simulate_audio.py            # all 100 scripts, clean + 8 kHz",
            "python train_classifier.py --whisper-model tiny,base",
            "python eval.py                      # writes BENCHMARKS.md",
            "```",
            "",
            "Smoke run: `python eval.py --models tiny --limit 6 --out reports/smoke_benchmarks.md`.",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument("--split", type=Path, default=SPLIT)
    parser.add_argument("--models", default="tiny,base", help="comma-separated Whisper sizes")
    parser.add_argument("--conditions", default="clean,degraded8k")
    parser.add_argument("--limit", type=int, default=0, help="use only the first N test scripts")
    parser.add_argument("--ids", help="comma-separated test ids")
    parser.add_argument("--compute-type", default="int8")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--no-warmup", action="store_true")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--model", help=argparse.SUPPRESS)
    parser.add_argument("--condition", choices=sorted(CONDITIONS), help=argparse.SUPPRESS)
    parser.add_argument("--worker-out", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.worker:
        return run_worker(args)

    models = [item.strip() for item in args.models.split(",") if item.strip()]
    conditions = [item.strip() for item in args.conditions.split(",") if item.strip()]
    test_rows = selected_test_rows(args)
    if not test_rows:
        raise SystemExit("no test rows selected")
    payloads: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="fraudfence-eval-") as tmp:
        for model in models:
            for condition in conditions:
                worker_out = Path(tmp) / f"{model}_{condition}.json"
                command = [
                    sys.executable,
                    str(Path(__file__).resolve()),
                    "--worker",
                    "--model",
                    model,
                    "--condition",
                    condition,
                    "--compute-type",
                    args.compute_type,
                    "--data",
                    str(args.data),
                    "--split",
                    str(args.split),
                    "--worker-out",
                    str(worker_out),
                    "--ids",
                    ",".join(row["id"] for row in test_rows),
                ]
                if args.no_warmup:
                    command.append("--no-warmup")
                subprocess.run(command, check=True)
                payloads.append(json.loads(worker_out.read_text(encoding="utf-8")))
    report = markdown(payloads, args, test_rows)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(report, encoding="utf-8")
    print(f"wrote {args.out}")
    for payload in payloads:
        summary = summarise(payload["results"])
        print(
            f"{payload['model']}/{payload['condition']}: "
            f"n={summary.get('n', 0)} acc={summary.get('accuracy', '-')} "
            f"P={summary.get('precision', '-')} R={summary.get('recall', '-')} "
            f"peak={payload['peak_rss_mb']} MiB"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
