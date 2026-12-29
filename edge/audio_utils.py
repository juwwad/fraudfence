#!/usr/bin/env python3
"""Small audio and resource helpers shared by the offline edge pipeline."""

from __future__ import annotations

import resource
import time
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

TARGET_RATE = 16_000


def load_audio_16k(path: str | Path) -> np.ndarray:
    """Read a WAV file as mono float32 at 16 kHz."""
    audio, sample_rate = sf.read(str(path), dtype="float32", always_2d=False)
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    if sample_rate != TARGET_RATE:
        audio = resample_poly(audio, TARGET_RATE, sample_rate).astype(np.float32)
    peak = float(np.max(np.abs(audio))) if audio.size else 0.0
    if peak > 1.0:
        audio = audio / peak
    return np.ascontiguousarray(audio, dtype=np.float32)


def audio_duration_s(path: str | Path) -> float:
    info = sf.info(str(path))
    return round(info.frames / info.samplerate, 3)


def peak_rss_mb() -> float:
    """Peak resident set size of this process, in MiB (Linux)."""
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 1)


def now_ms() -> float:
    return time.perf_counter() * 1000.0
