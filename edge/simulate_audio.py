#!/usr/bin/env python3
"""Turn edge/data/scripts.csv into clean and telephone-degraded WAV files.

Zero paid APIs: speech is synthesised with Microsoft Edge's free `edge-tts`
endpoint using the two Urdu (Pakistan) neural voices. Audio processing is
local `ffmpeg`.

For every script this writes:

* ``edge/audio/clean/<id>.wav``      - 16 kHz mono PCM, loudness-normalised
* ``edge/audio/degraded8k/<id>.wav`` - 8 kHz mono, 300-3400 Hz band-pass,
  a real GSM encode/decode round trip, and low-level pink background noise

The degraded file is a deliberately harsh "phone line" condition, not a
claim about any specific carrier codec. Run with ``--per-class 3`` for a
fast smoke subset.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import edge_tts

EDGE = Path(__file__).resolve().parent
DATA = EDGE / "data" / "scripts.csv"
AUDIO = EDGE / "audio"
CLEAN = AUDIO / "clean"
DEGRADED = AUDIO / "degraded8k"
MANIFEST = AUDIO / "manifest.json"

CLEAN_RATE = 16_000
PHONE_RATE = 8_000
BAND_LOW = 300
BAND_HIGH = 3_400


@dataclass
class Script:
    id: str
    label: str
    category: str
    language: str
    voice: str
    text: str


def read_scripts(path: Path) -> list[Script]:
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    required = {"id", "label", "category", "language", "voice", "text"}
    missing = required - set(rows[0] if rows else {})
    if missing:
        raise SystemExit(f"{path} is missing columns: {sorted(missing)}")
    return [Script(**{key: row[key] for key in required}) for row in rows]


def select(scripts: Iterable[Script], args: argparse.Namespace) -> list[Script]:
    selected = list(scripts)
    if args.ids:
        wanted = {item.strip() for item in args.ids.split(",") if item.strip()}
        selected = [s for s in selected if s.id in wanted]
    if args.label:
        selected = [s for s in selected if s.label == args.label]
    if args.per_class:
        picked: list[Script] = []
        for label in ("scam", "safe"):
            picked.extend([s for s in selected if s.label == label][: args.per_class])
        selected = picked
    if args.limit:
        selected = selected[: args.limit]
    return selected


def run(cmd: list[str]) -> None:
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(
            f"command failed ({result.returncode}): {' '.join(cmd)}\n{result.stderr[-2000:]}"
        )


def probe_duration(path: Path) -> float:
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "csv=p=0",
            str(path),
        ],
        capture_output=True,
        text=True,
    )
    try:
        return round(float(result.stdout.strip()), 3)
    except ValueError:
        return 0.0


def noise_seed(script_id: str) -> int:
    return int(hashlib.sha256(script_id.encode("utf-8")).hexdigest()[:8], 16) % (2**31 - 1)


async def synthesise(script: Script, mp3: Path, retries: int = 4) -> None:
    last: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            communicate = edge_tts.Communicate(script.text, script.voice)
            await communicate.save(str(mp3))
            if mp3.exists() and mp3.stat().st_size > 1000:
                return
            raise RuntimeError("edge-tts produced an empty file")
        except Exception as error:  # network/rate-limit/voice errors
            last = error
            if attempt < retries:
                await asyncio.sleep(1.5 * attempt)
    raise RuntimeError(f"edge-tts failed for {script.id}: {last}")


def make_clean(mp3: Path, out: Path) -> None:
    run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(mp3),
            "-af",
            "loudnorm=I=-20:TP=-3:LRA=11",
            "-ar",
            str(CLEAN_RATE),
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            str(out),
        ]
    )


def make_degraded(clean: Path, out: Path, seed: int, noise_amplitude: float) -> None:
    with tempfile.TemporaryDirectory(prefix="fraudfence-edge-") as tmp:
        tmpdir = Path(tmp)
        band = tmpdir / "band.wav"
        gsm = tmpdir / "line.gsm"
        decoded = tmpdir / "decoded.wav"

        run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-i",
                str(clean),
                "-af",
                f"highpass=f={BAND_LOW},lowpass=f={BAND_HIGH},aresample={PHONE_RATE}",
                "-ar",
                str(PHONE_RATE),
                "-ac",
                "1",
                "-c:a",
                "pcm_s16le",
                str(band),
            ]
        )
        run(["ffmpeg", "-y", "-v", "error", "-i", str(band), "-c:a", "gsm", "-f", "gsm", str(gsm)])
        run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-i",
                str(gsm),
                "-ar",
                str(PHONE_RATE),
                "-ac",
                "1",
                "-c:a",
                "pcm_s16le",
                str(decoded),
            ]
        )
        run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-i",
                str(decoded),
                "-f",
                "lavfi",
                "-i",
                (
                    f"anoisesrc=color=pink:amplitude={noise_amplitude}:"
                    f"sample_rate={PHONE_RATE}:seed={seed}"
                ),
                "-filter_complex",
                "[0:a][1:a]amix=inputs=2:duration=first:normalize=0[out]",
                "-map",
                "[out]",
                "-ar",
                str(PHONE_RATE),
                "-ac",
                "1",
                "-c:a",
                "pcm_s16le",
                str(out),
            ]
        )


async def generate_one(
    script: Script,
    semaphore: asyncio.Semaphore,
    force: bool,
    noise_amplitude: float,
) -> dict:
    clean = CLEAN / f"{script.id}.wav"
    degraded = DEGRADED / f"{script.id}.wav"
    async with semaphore:
        if not force and clean.exists() and degraded.exists():
            status = "cached"
        else:
            with tempfile.TemporaryDirectory(prefix="fraudfence-tts-") as tmp:
                mp3 = Path(tmp) / f"{script.id}.mp3"
                await synthesise(script, mp3)
                make_clean(mp3, clean)
            make_degraded(clean, degraded, noise_seed(script.id), noise_amplitude)
            status = "generated"
        return {
            "id": script.id,
            "label": script.label,
            "category": script.category,
            "language": script.language,
            "voice": script.voice,
            "text": script.text,
            "clean": str(clean.relative_to(EDGE)),
            "degraded8k": str(degraded.relative_to(EDGE)),
            "clean_duration_s": probe_duration(clean),
            "degraded_duration_s": probe_duration(degraded),
            "clean_bytes": clean.stat().st_size,
            "degraded_bytes": degraded.stat().st_size,
            "status": status,
        }


async def amain(args: argparse.Namespace) -> int:
    scripts = select(read_scripts(DATA), args)
    if not scripts:
        raise SystemExit("no scripts selected")
    if shutil.which("ffmpeg") is None:
        raise SystemExit("ffmpeg is not installed")

    CLEAN.mkdir(parents=True, exist_ok=True)
    DEGRADED.mkdir(parents=True, exist_ok=True)
    semaphore = asyncio.Semaphore(args.jobs)
    tasks = [
        asyncio.create_task(generate_one(s, semaphore, args.force, args.noise_amplitude))
        for s in scripts
    ]
    records: list[dict] = []
    for index, task in enumerate(asyncio.as_completed(tasks), start=1):
        record = await task
        records.append(record)
        print(
            f"[{index:>3}/{len(tasks)}] {record['id']} {record['status']:<9} "
            f"{record['clean_duration_s']:>5.1f}s clean / "
            f"{record['degraded_duration_s']:>5.1f}s phone",
            flush=True,
        )

    records.sort(key=lambda item: item["id"])
    MANIFEST.write_text(
        json.dumps({"generated_by": "edge/simulate_audio.py", "files": records}, ensure_ascii=False, indent=2)
        + "\n",
        encoding="utf-8",
    )
    print(f"manifest: {MANIFEST.relative_to(EDGE)} ({len(records)} files)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ids", help="comma-separated script ids, e.g. S01,B01")
    parser.add_argument("--label", choices=["scam", "safe"], help="only one label")
    parser.add_argument("--per-class", type=int, default=0, help="take N scam + N safe (smoke)")
    parser.add_argument("--limit", type=int, default=0, help="take the first N after filtering")
    parser.add_argument("--jobs", type=int, default=4, help="parallel TTS jobs (default 4)")
    parser.add_argument("--force", action="store_true", help="regenerate cached files")
    parser.add_argument(
        "--noise-amplitude",
        type=float,
        default=0.0025,
        help="pink-noise amplitude for the degraded track (default 0.0025)",
    )
    return parser


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(amain(build_parser().parse_args())))
    except KeyboardInterrupt:
        sys.exit(130)
