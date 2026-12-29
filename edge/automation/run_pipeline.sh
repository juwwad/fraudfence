#!/usr/bin/env bash
# Full offline edge pipeline: seed -> audio -> classifier -> benchmark.
# Usage: bash automation/run_pipeline.sh [simulate_audio.py options]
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
"$PY" simulate_audio.py "$@"
"$PY" train_classifier.py --whisper-model tiny,base
"$PY" eval.py

echo "done: edge/BENCHMARKS.md"
