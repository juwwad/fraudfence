# `edge/automation` — one-command automation

## Local

```bash
cd edge
make setup       # create .venv and install requirements
make smoke       # fast end-to-end subset, writes reports/smoke_benchmarks.md
make all         # full corpus + tiny/base + BENCHMARKS.md
```

Or call the scripts directly:

```bash
bash automation/smoke.sh
bash automation/run_pipeline.sh
bash automation/run_pipeline.sh --per-class 5   # smaller full run
```

`smoke.sh` is deterministic: it picks 2 train and 2 test scripts per class from
`data/split.json`, synthesises their clean + 8 kHz audio, trains the tiny
classifier, and evaluates only the test pair. It is the recommended CI gate.

`run_pipeline.sh` runs the full sequence: seed extraction, audio for every
script, tiny + base ASR training, and the complete benchmark.

## GitHub Actions

`github-actions-edge-smoke.yml` is a ready-to-use workflow template. Because this
branch keeps every new file inside `edge/`, the workflow is not active until you
copy it:

```bash
cp edge/automation/github-actions-edge-smoke.yml .github/workflows/edge-smoke.yml
```

Then commit the workflow. It runs on:

- pushes and pull requests that touch `edge/**`;
- manual `workflow_dispatch`;
- a weekly schedule (Monday 03:00 UTC).

No repository secret is needed. The workflow installs ffmpeg, installs
`edge/requirements.txt`, runs `automation/smoke.sh`, and uploads the smoke report
as an artifact.

If your runner cannot reach the free edge-tts endpoint, replace the audio step
with a pre-generated fixture set; the rest of the pipeline is offline.
