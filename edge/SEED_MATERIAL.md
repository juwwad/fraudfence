# Seed material reused from the existing web app

`edge/extract_seed.py` reads three existing files **read-only** and writes
`edge/data/seed_patterns.json`. No application code was modified.

```bash
python edge/extract_seed.py
```

| Source | What was reused |
|---|---|
| `lib/heuristics.js` | Credential items and cues, money/payment terms, urgency words, safety-advice patterns, and the normalisation rules |
| `lib/judge.js` | The six local scam families and the system-prompt guidance (conservative scoring, transcript isolation, JSON output) |
| `lib/heuristics.test.js` | 36 labelled example sentences: credential requests, urgent payments, safety advice, ordinary calls |

The extracted file contains:

- `scam_types`: `OTP/PIN phishing`, `fake prize or lucky draw`,
  `fake bank or helpline verification`, `fake family emergency`,
  `fake job offer`, `benazir/government payment scams`.
- `word_lists`: 14 credential items, 43 credential cues, 18 money items,
  16 payment cues, 15 urgency terms and 9 advice patterns.
- `labelled_examples`: 14 credential requests, 6 urgent payments,
  9 safety-advice sentences and 7 ordinary calls.
- `scoring`: the app's high-risk threshold (60), credential risk (80),
  urgent-payment risk (65) and the two-strike warning rule.
- `judge_system_prompt`: the full prompt, kept for reference.

## How the seed shaped `data/scripts.csv`

The dataset is **50 scam + 50 safe**, with **25 Urdu-script and 25 Roman-Urdu**
scripts in each class. 22 rows are marked `source=repo_reuse`; the rest are new
dialogues written in the same local context.

| Reused signal | Example in the app | Example row(s) in `scripts.csv` |
|---|---|---|
| OTP request | `Aap ka OTP bata dein` | `S01`, `S02`, `S05`, `S06` |
| PIN / card / CVV request | `card ka number batayen`, `send me your pin` | `S03`, `S04`, `S07`, `S08`, `S11`, `S12` |
| Fake bank verification | judge prompt: fake bank/helpline verification | `S09`, `S10`, `S17`, `S18` |
| Easypaisa / JazzCash | `jazzcash par abhi paisay bhejein` | `S11`–`S18` |
| Prize / lucky draw | judge prompt: fake prize or lucky draw | `S19`–`S24` |
| Family emergency | judge prompt: fake family emergency | `S25`–`S30` |
| Job offer | judge prompt: fake job offer | `S31`–`S35` |
| Benazir / government payment | judge prompt: benazir/government payment scams | `S36`–`S42` |
| Urgent payment | `abhi paisay bhej do`, `foran raqam bhejein` | `S43`–`S50` |
| Ordinary bank call | `Your account number ends in 1234` | `B01`–`B08` |
| Payment received | `Your payment has been received` | `B09`–`B14` |
| Ordinary family call | `Assalam o alaikum, aap kaise hain` | `B15`–`B22` |
| Genuine job call | ordinary-call style | `B23`–`B28` |
| Courier / bill / appointment | ordinary-call style | `B29`–`B41` |

## Design choices inherited from the app

- **Conservative bias.** The app says ordinary bank, courier and family calls must
  score below 30, and only clear credential requests or urgent payment pressure
  should score above 60. The dataset therefore includes many safe calls that
  mention accounts, money, parcels and bills without a request.
- **Prompt-injection resistance.** The app delimits transcripts and strips
  `</transcript>` tags. The offline pipeline avoids the issue entirely by using a
  local classifier with no instruction-following LLM.
- **Normalisation matters.** The app strips zero-width characters, diacritics and
  tatweel, and maps Arabic `ي`/`ك` to Urdu `ی`/`ک`. `scam_classifier.normalise`
  does the same, plus a small Roman-Urdu spelling map.
- **Advice is not a request.** `Never share your OTP` and
  `OTP kisi ko mat batayen` are safe in the app. The safe class deliberately
  includes similar phrases where they occur naturally, so the classifier does not
  learn "OTP" alone as a scam signal.

## Reproducing the extraction

```bash
cd edge
python extract_seed.py
python - <<'PY'
import json
seed = json.load(open("data/seed_patterns.json", encoding="utf-8"))
print(seed["scam_types"])
print({k: len(v) for k, v in seed["word_lists"].items()})
print({k: len(v) for k, v in seed["labelled_examples"].items()})
PY
```

The generated JSON is committed so reviewers can inspect the seed without running
the extractor.
