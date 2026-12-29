#!/usr/bin/env bash
# Fast deterministic smoke test: 2 train + 2 test scripts per class.
set -euo pipefail
cd "$(dirname "$0")/.."

PY="${PY:-.venv/bin/python}"
if ! command -v "$PY" >/dev/null 2>&1; then
  echo "creating .venv"
  python3 -m venv .venv
  .venv/bin/pip install --upgrade pip
  .venv/bin/pip install -r requirements.txt
  PY=.venv/bin/python
fi

"$PY" extract_seed.py

read -r ALL_IDS EVAL_IDS < <("$PY" - <<'PY'
import contextlib
import io
from pathlib import Path
from train_classifier import load_split, read_rows

rows = read_rows(Path("data/scripts.csv"))
with contextlib.redirect_stdout(io.StringIO()):
    split = load_split(rows, Path("data/split.json"), 42, False)
by_id = {row["id"]: row for row in rows}
test_scam = [i for i in split["test"] if by_id[i]["label"] == "scam"][:2]
test_safe = [i for i in split["test"] if by_id[i]["label"] == "safe"][:2]
train_scam = [i for i in split["train"] if by_id[i]["label"] == "scam"][:2]
train_safe = [i for i in split["train"] if by_id[i]["label"] == "safe"][:2]
eval_ids = test_scam + test_safe
all_ids = eval_ids + train_scam + train_safe
print(",".join(all_ids), ",".join(eval_ids))
PY
)

echo "audio ids : $ALL_IDS"
echo "eval ids  : $EVAL_IDS"

"$PY" simulate_audio.py --ids "$ALL_IDS"
"$PY" train_classifier.py --whisper-model tiny
"$PY" eval.py --models tiny --ids "$EVAL_IDS" --out reports/smoke_benchmarks.md

echo "smoke report: edge/reports/smoke_benchmarks.md"
