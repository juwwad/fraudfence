#!/usr/bin/env python3
"""Extract reusable Urdu/Roman-Urdu scam rules from the existing web app.

The live app keeps its detection knowledge in two places:

* ``lib/heuristics.js`` - word lists for credentials, money, urgency and
  safety advice, plus the matching rules.
* ``lib/judge.js`` - the system prompt listing the local scam families.
* ``lib/heuristics.test.js`` - labelled example sentences.

This script reads those files (read-only) and writes a machine-readable
seed file under ``edge/data/seed_patterns.json``. The scripts in
``edge/data/scripts.csv`` are authored from this seed plus new synthetic
dialogues, so the offline prototype inherits the app's domain knowledge
without changing any application code.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

EDGE = Path(__file__).resolve().parent
REPO = EDGE.parent
OUT = EDGE / "data" / "seed_patterns.json"

DOUBLE_RE = re.compile(r'"((?:\\.|[^"\\])*)"')
SINGLE_RE = re.compile(r"'((?:\\.|[^'\\])*)'")
BACKTICK_RE = re.compile(r"`((?:\\.|[^`\\])*)`")


def _string_literals(body: str) -> list[str]:
    """Return JS string literals in source order.

    Backtick templates are removed before quoted strings are scanned, so an
    apostrophe inside a regex (``don't``) is not mistaken for a literal.
    """
    literals: list[str] = []

    def take(match: re.Match[str]) -> str:
        literals.append(match.group(1))
        return " "

    for regex in (BACKTICK_RE, DOUBLE_RE, SINGLE_RE):
        body = regex.sub(take, body)
    return [value.replace("\\`", "`") for value in literals if value.strip()]


def _array(source: str, name: str) -> list[str]:
    match = re.search(rf"const\s+{re.escape(name)}\s*=\s*\[(.*?)\n\]", source, re.S)
    if not match:
        return []
    body = re.sub(r"//[^\n]*", "", match.group(1))
    return _string_literals(body)


def _tests(source: str, name: str) -> list[str]:
    match = re.search(rf"const\s+{re.escape(name)}\s*=\s*\[(.*?)\n\]", source, re.S)
    if not match:
        return []
    return [value for value in DOUBLE_RE.findall(match.group(1)) if value.strip()]


def main() -> None:
    heuristics = (REPO / "lib" / "heuristics.js").read_text(encoding="utf-8")
    judge = (REPO / "lib" / "judge.js").read_text(encoding="utf-8")
    tests = (REPO / "lib" / "heuristics.test.js").read_text(encoding="utf-8")

    prompt_match = re.search(r"const SYSTEM_PROMPT = `(.*?)`\n", judge, re.S)
    prompt = prompt_match.group(1) if prompt_match else ""
    prompt_lines = prompt.splitlines()
    try:
        start = next(i for i, line in enumerate(prompt_lines) if line.startswith("Common local scams:"))
    except StopIteration:
        start = -1
    scam_families: list[str] = []
    if start >= 0:
        collected = [prompt_lines[start].removeprefix("Common local scams:").strip()]
        for line in prompt_lines[start + 1 :]:
            if not line.strip():
                break
            collected.append(line.strip())
        scam_families = [item.strip().rstrip(".") for item in " ".join(collected).split(",") if item.strip()]

    seed = {
        "_generated_by": "edge/extract_seed.py",
        "_sources": [
            "lib/heuristics.js",
            "lib/judge.js",
            "lib/heuristics.test.js",
        ],
        "scam_types": scam_families,
        "judge_system_prompt": prompt,
        "word_lists": {
            "credential_items": _array(heuristics, "CREDENTIAL_ITEMS"),
            "credential_cues": _array(heuristics, "CREDENTIAL_CUES"),
            "money_items": _array(heuristics, "MONEY_ITEMS"),
            "payment_cues": _array(heuristics, "PAYMENT_CUES"),
            "urgency": _array(heuristics, "URGENCY"),
            "advice_phrases": _array(heuristics, "ADVICE_PHRASES"),
        },
        "labelled_examples": {
            "credential_requests": _tests(tests, "CREDENTIAL_REQUESTS"),
            "urgent_payments": _tests(tests, "URGENT_PAYMENTS"),
            "safety_advice": _tests(tests, "SAFETY_ADVICE"),
            "ordinary_calls": _tests(tests, "ORDINARY_CALLS"),
        },
        "scoring": {
            "high_threshold": 60,
            "credential_risk": 80,
            "urgent_payment_risk": 65,
            "consecutive_high_for_warning": 2,
        },
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(seed, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUT.relative_to(REPO)}")
    print(f"  scam families : {len(scam_families)}")
    print(f"  word entries  : {sum(len(v) for v in seed['word_lists'].values())}")
    print(f"  examples      : {sum(len(v) for v in seed['labelled_examples'].values())}")


if __name__ == "__main__":
    main()
