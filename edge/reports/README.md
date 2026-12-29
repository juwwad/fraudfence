# `edge/reports` — optional extra reports

Generated, git-ignored (except this README). The main benchmark is
[`../BENCHMARKS.md`](../BENCHMARKS.md).

Smoke run:

```bash
cd edge
python eval.py --models tiny --ids S03,S04,S07,B08,B14,B16 \
  --out reports/smoke_benchmarks.md
```

Or use the deterministic helper:

```bash
bash automation/smoke.sh
```
