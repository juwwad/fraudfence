# `edge/data` — reviewable call scripts

## Files

| File | Role |
|---|---|
| `scripts.csv` | The corpus: 50 scam + 50 safe Pakistani Urdu and Roman-Urdu call scripts |
| `seed_patterns.json` | Machine-readable rules/examples extracted from the existing web app by `edge/extract_seed.py` |
| `split.json` | Train/test split created by `edge/train_classifier.py` (70/30, stratified, seed 42) |

`split.json` is generated and committed so the local baseline, the ONNX notebook
and `eval.py` all use the same held-out calls. If you edit the CSV, delete
`split.json` (or run `train_classifier.py --new-split`) to rebuild it.

## Columns

| Column | Required | Values | Notes |
|---|---|---|---|
| `id` | yes | `S01`–`S50`, `B01`–`B50` | Keep stable; audio filenames and the split use it |
| `label` | yes | `scam`, `safe` | The target |
| `category` | yes | snake_case | Scam family or normal-call topic |
| `language` | yes | `urdu`, `roman_urdu` | Urdu script or Latin/Roman Urdu |
| `voice` | yes | `ur-PK-AsadNeural`, `ur-PK-UzmaNeural` | edge-tts voice used for audio |
| `text` | yes | one or two sentences | The spoken script |
| `notes` | yes | short English | For human review; not used by the model |
| `source` | yes | `repo_reuse`, `synthetic` | Whether the row extends an existing app example/rule |

## Balance

```
scam: 50  (25 urdu, 25 roman_urdu)   14 repo_reuse, 36 synthetic
safe: 50  (25 urdu, 25 roman_urdu)    8 repo_reuse, 42 synthetic
```

Scam topics: bank OTP/card/KYC/unlock/activation, Easypaisa/JazzCash, prize,
lottery, iPhone, family emergency/hospital/police, job offer/verify/visa,
Benazir/ration/tax, utility, courier/customs, investment, loan fee, SIM block.

Safe topics: salary/card/debit/loan notices, wallet receipts, family calls,
interview/application/CV, bills, courier, doctor, report, shop, school, train,
wrong number.

## How to review and edit

1. Open `scripts.csv` in a spreadsheet or editor. Keep the header row.
2. Read `notes` and `text` together. Change `text` freely; keep it natural and
   short (roughly 3–20 seconds of speech).
3. Keep the label honest:
   - A **scam** should contain a clear manipulative request or pressure: a
     credential request, an urgent payment, a fake fee, or a fake emergency.
   - A **safe** call can mention banks, money, parcels or bills, but must not ask
     for an OTP/PIN/password/card number or pressure the listener to pay now.
4. If you add a row, give it a new stable id and a unique `voice`.
5. Regenerate audio and the split:

```bash
cd edge
python simulate_audio.py --force       # all scripts, clean + 8 kHz
python train_classifier.py --new-split --whisper-model tiny,base
python eval.py
```

To regenerate only the rows you changed:

```bash
python simulate_audio.py --ids S01,S02,B01 --force
```

## Why the safe class is not just "boring calls"

The existing app warns that false alarms teach people to ignore the detector.
The safe class therefore includes calls that are lexically close to scams:

- a genuine Easypaisa transfer received (`B13`, `B14`) versus a fake refund (`S11`, `S12`)
- a genuine bank transaction alert (`B05`, `B06`) versus a fake fraud-department call (`S03`, `S04`)
- a genuine courier delivery (`B33`, `B34`) versus a fake customs fee (`S45`, `S46`)

That makes the benchmark a test of intent, not just keyword presence.

## Seed material

`seed_patterns.json` is generated from the existing app. See
[`../SEED_MATERIAL.md`](../SEED_MATERIAL.md) for the exact mapping from
`lib/heuristics.js`, `lib/judge.js` and `lib/heuristics.test.js`.
