#!/usr/bin/env python3
"""Offline text classifier for scam / safe call transcripts.

Baseline: TF-IDF (word + character n-grams) + LogisticRegression, saved to
disk with joblib. The public ``ScamTextClassifier`` interface is deliberately
backend-agnostic so an INT8 ONNX transformer exported by the Kaggle notebook
can replace the baseline without touching the pipeline or the eval script.

No network calls, no paid APIs.
"""

from __future__ import annotations

import argparse
import json
import re
import unicodedata
from pathlib import Path
from typing import Any

import joblib

DEFAULT_MODEL = Path(__file__).resolve().parent / "models" / "scam_classifier.joblib"
DEFAULT_META = Path(__file__).resolve().parent / "models" / "scam_classifier_meta.json"
DEFAULT_ONNX = Path(__file__).resolve().parent / "models" / "scam_classifier_int8.onnx"

_ZERO_WIDTH = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")
_DIACRITICS = re.compile(r"[\u064b-\u065f\u0670\u0640]")
_SPACE = re.compile(r"\s+")
_PUNCT = re.compile(r"[^\w\u0600-\u06ff]+", re.UNICODE)

# Common Roman-Urdu spelling variants. Applied after normalisation so the
# classifier sees one form for frequent words.
_ROMAN_VARIANTS = {
    "o tp": "otp",
    "o t p": "otp",
    "easy paisa": "easypaisa",
    "jazz cash": "jazzcash",
    "paisay": "paisa",
    "paisy": "paisa",
    "pese": "paisa",
    "rupee": "rupay",
    "rupees": "rupay",
    "fauran": "foran",
    "shanaqti": "shanakhti",
    "akount": "account",
    "acount": "account",
    "transection": "transaction",
    "transation": "transaction",
}


def normalise(text: str | None) -> str:
    """Normalise Urdu / Roman-Urdu text for training and inference."""
    value = str(text or "")
    value = unicodedata.normalize("NFKC", value)
    value = _ZERO_WIDTH.sub("", value)
    value = _DIACRITICS.sub("", value)
    value = value.replace("ي", "ی").replace("ك", "ک").lower()
    value = _PUNCT.sub(" ", value)
    value = _SPACE.sub(" ", value).strip()
    for source, target in _ROMAN_VARIANTS.items():
        value = re.sub(rf"(?<!\w){re.escape(source)}(?!\w)", target, value)
    return value


def build_vectorizer():
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.pipeline import FeatureUnion

    word = TfidfVectorizer(
        analyzer="word",
        ngram_range=(1, 2),
        min_df=1,
        sublinear_tf=True,
        lowercase=True,
    )
    char = TfidfVectorizer(
        analyzer="char",
        ngram_range=(2, 5),
        min_df=1,
        sublinear_tf=True,
        lowercase=True,
    )
    return FeatureUnion([("word", word), ("char", char)])


def build_classifier(seed: int = 42):
    from sklearn.linear_model import LogisticRegression

    kwargs = dict(
        max_iter=3000,
        solver="lbfgs",
        class_weight="balanced",
        random_state=seed,
    )
    try:
        return LogisticRegression(alpha=0.25, **kwargs)
    except TypeError:  # older scikit-learn without the alpha alias
        return LogisticRegression(C=4.0, **kwargs)


class ScamTextClassifier:
    """Load a baseline joblib or an INT8 ONNX classifier and score text."""

    def __init__(
        self,
        model_path: str | Path = DEFAULT_MODEL,
        meta_path: str | Path = DEFAULT_META,
        onnx_path: str | Path | None = None,
        tokenizer_path: str | Path | None = None,
        backend: str = "auto",
        threshold: float = 0.5,
    ):
        self.model_path = Path(model_path)
        self.meta_path = Path(meta_path)
        self.onnx_path = Path(onnx_path) if onnx_path else DEFAULT_ONNX
        self.tokenizer_path = (
            Path(tokenizer_path) if tokenizer_path else self.onnx_path.with_suffix(".tokenizer.json")
        )
        self.backend = backend
        self.threshold = threshold
        self.meta: dict[str, Any] = {}
        self._vectorizer = None
        self._classifier = None
        self._session = None
        self._tokenizer = None
        self._onnx_labels: list[str] = ["safe", "scam"]
        self._load()

    def _load(self) -> None:
        if self.meta_path.exists():
            self.meta = json.loads(self.meta_path.read_text(encoding="utf-8"))
            self.threshold = float(self.meta.get("threshold", self.threshold))
        use_onnx = self.backend == "onnx" or (
            self.backend == "auto" and self.onnx_path.exists() and self.tokenizer_path.exists()
        )
        if use_onnx:
            self._load_onnx()
        else:
            self._load_joblib()

    def _load_joblib(self) -> None:
        if not self.model_path.exists():
            raise FileNotFoundError(
                f"classifier not found at {self.model_path}; run `python edge/train_classifier.py`"
            )
        artifact = joblib.load(self.model_path)
        self._vectorizer = artifact["vectorizer"]
        self._classifier = artifact["classifier"]
        self.meta.update(artifact.get("meta", {}))
        self.threshold = float(self.meta.get("threshold", self.threshold))
        self.backend = "tfidf_logreg"

    def _load_onnx(self) -> None:
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self._session = ort.InferenceSession(
            str(self.onnx_path), providers=["CPUExecutionProvider"]
        )
        self._tokenizer = Tokenizer.from_file(str(self.tokenizer_path))
        self._tokenizer.enable_truncation(max_length=int(self.meta.get("max_length", 128)))
        self._tokenizer.enable_padding(length=int(self.meta.get("max_length", 128)))
        if self.meta_path.exists():
            meta = json.loads(self.meta_path.read_text(encoding="utf-8"))
            self._onnx_labels = meta.get("onnx_labels", self._onnx_labels)
        self.backend = "onnx_int8"

    @property
    def backend_name(self) -> str:
        return self.backend

    def predict_proba(self, text: str) -> float:
        norm = normalise(text)
        if self.backend == "onnx_int8":
            return self._predict_onnx(norm)
        if not norm:
            return 0.0
        matrix = self._vectorizer.transform([norm])
        return float(self._classifier.predict_proba(matrix)[0, 1])

    def _predict_onnx(self, text: str) -> float:
        import numpy as np

        encodings = self._tokenizer.encode_batch([text])
        ids = np.array([encodings[0].ids], dtype=np.int64)
        mask = np.array([encodings[0].attention_mask], dtype=np.int64)
        feed = {"input_ids": ids, "attention_mask": mask}
        if encodings[0].type_ids and any(encodings[0].type_ids):
            feed["token_type_ids"] = np.array([encodings[0].type_ids], dtype=np.int64)
        logits = self._session.run(None, feed)[0]
        shifted = logits - logits.max(axis=-1, keepdims=True)
        exp = np.exp(shifted)
        probs = exp / exp.sum(axis=-1, keepdims=True)
        scam_index = self._onnx_labels.index("scam") if "scam" in self._onnx_labels else 1
        return float(probs[0, scam_index])

    def predict(self, text: str) -> dict[str, Any]:
        proba = self.predict_proba(text)
        label = "scam" if proba >= self.threshold else "safe"
        return {
            "label": label,
            "scam_probability": round(proba, 4),
            "risk": int(round(proba * 100)),
            "threshold": self.threshold,
            "backend": self.backend,
        }

    def predict_batch(self, texts: list[str]) -> list[dict[str, Any]]:
        return [self.predict(text) for text in texts]


def load_classifier(**kwargs) -> ScamTextClassifier:
    return ScamTextClassifier(**kwargs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Classify one transcript offline")
    parser.add_argument("text", nargs="*", help="text to classify")
    parser.add_argument("--model", default=str(DEFAULT_MODEL))
    parser.add_argument("--meta", default=str(DEFAULT_META))
    parser.add_argument("--backend", default="auto", choices=["auto", "joblib", "onnx"])
    args = parser.parse_args()
    clf = ScamTextClassifier(model_path=args.model, meta_path=args.meta, backend=args.backend)
    text = " ".join(args.text) if args.text else input("transcript> ")
    print(json.dumps(clf.predict(text), ensure_ascii=False, indent=2))
