#!/usr/bin/env python3
"""Two-stage offline inference: local ASR -> local text classifier.

Stage 1: faster-whisper (tiny or base, INT8 on CPU) transcribes Urdu /
Roman-Urdu audio. Stage 2: the saved TF-IDF + LogisticRegression classifier
(or an INT8 ONNX model dropped into ``edge/models``) scores the transcript.

No cloud LLM or speech API is used at inference time.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from audio_utils import audio_duration_s, load_audio_16k, now_ms, peak_rss_mb
from scam_classifier import ScamTextClassifier

EDGE = Path(__file__).resolve().parent
WHISPER_CACHE = EDGE / "models" / "whisper"


class EdgePipeline:
    def __init__(
        self,
        whisper_model: str = "tiny",
        compute_type: str = "int8",
        language: str = "ur",
        beam_size: int = 1,
        cpu_threads: int = 4,
        classifier: ScamTextClassifier | None = None,
    ):
        from faster_whisper import WhisperModel

        started = now_ms()
        self.model_size = whisper_model
        self.language = language
        self.beam_size = beam_size
        self.classifier = classifier or ScamTextClassifier()
        self.stt = WhisperModel(
            whisper_model,
            device="cpu",
            compute_type=compute_type,
            cpu_threads=cpu_threads,
            num_workers=1,
            download_root=str(WHISPER_CACHE),
        )
        self.load_ms = round(now_ms() - started, 1)
        self.peak_rss_mb = peak_rss_mb()

    def warmup(self) -> float:
        started = now_ms()
        silence = np.zeros(8000, dtype=np.float32)
        list(self.stt.transcribe(silence, language=self.language, beam_size=1, vad_filter=False)[0])
        self.classifier.predict("warmup")
        self.peak_rss_mb = peak_rss_mb()
        return round(now_ms() - started, 1)

    def transcribe(self, audio: str | Path | np.ndarray) -> dict:
        started = now_ms()
        samples = load_audio_16k(audio) if isinstance(audio, (str, Path)) else audio
        segments, info = self.stt.transcribe(
            samples,
            language=self.language,
            beam_size=self.beam_size,
            vad_filter=False,
            condition_on_previous_text=False,
        )
        text = " ".join(segment.text.strip() for segment in segments).strip()
        return {
            "transcript": text,
            "stt_ms": round(now_ms() - started, 2),
            "detected_language": info.language,
            "language_probability": round(float(info.language_probability), 4),
        }

    def classify(self, text: str) -> dict:
        started = now_ms()
        verdict = self.classifier.predict(text)
        verdict["classify_ms"] = round(now_ms() - started, 3)
        return verdict

    def analyse_file(self, path: str | Path) -> dict:
        started = now_ms()
        duration = audio_duration_s(path)
        transcription = self.transcribe(path)
        verdict = self.classify(transcription["transcript"])
        total_ms = round(now_ms() - started, 2)
        return {
            "audio": str(path),
            "audio_duration_s": duration,
            "transcript": transcription["transcript"],
            "stt_ms": transcription["stt_ms"],
            "detected_language": transcription["detected_language"],
            "language_probability": transcription["language_probability"],
            "classify_ms": verdict["classify_ms"],
            "total_ms": total_ms,
            "rtf": round(total_ms / (duration * 1000), 4) if duration else None,
            **verdict,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audio", type=Path, help="WAV/MP3/FLAC file to analyse")
    parser.add_argument("--text", help="classify text only, skipping ASR")
    parser.add_argument("--model", default="tiny", choices=["tiny", "base", "small"])
    parser.add_argument("--compute-type", default="int8")
    parser.add_argument("--classifier", type=Path, default=None)
    parser.add_argument("--language", default="ur")
    parser.add_argument("--beam-size", type=int, default=1)
    args = parser.parse_args()

    if not args.audio and not args.text:
        parser.error("pass --audio or --text")

    classifier = ScamTextClassifier(model_path=args.classifier) if args.classifier else ScamTextClassifier()
    if args.text:
        print(json.dumps(classifier.predict(args.text), ensure_ascii=False, indent=2))
        return 0

    pipeline = EdgePipeline(
        whisper_model=args.model,
        compute_type=args.compute_type,
        language=args.language,
        beam_size=args.beam_size,
        classifier=classifier,
    )
    result = pipeline.analyse_file(args.audio)
    result["model"] = args.model
    result["classifier_backend"] = classifier.backend_name
    result["model_load_ms"] = pipeline.load_ms
    result["peak_rss_mb"] = peak_rss_mb()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
