# backend/core/finding_classifier.py
"""
Learned detector of abnormal report sentences, next to the rules of grounding.finding_status.

The rules recognise the words they list; reports from other centres use words they do not.
This detector works on meaning: each sentence is embedded with the model LexiCare already uses
for its history (bge-m3) and scored by a linear classifier trained on labelled report sentences
(rag_evaluation/train_finding_classifier.py). The weights are plain numbers in
data/finding_classifier.npz — no machine-learning library is needed at runtime.

Fail-safe: if the weights or the embedding service are unavailable, probabilities() returns None
and the findings list is built by the rules alone, exactly as before.
"""
from __future__ import annotations

import logging
import os
from functools import lru_cache
from typing import Optional

import numpy as np

logger = logging.getLogger(__name__)
WEIGHTS = os.path.join(os.path.dirname(__file__), "data", "finding_classifier.npz")


@lru_cache(maxsize=1)
def _model() -> Optional[dict]:
    if os.getenv("FINDING_CLASSIFIER", "on") == "off" or not os.path.exists(WEIGHTS):
        return None
    try:
        d = np.load(WEIGHTS, allow_pickle=False)
        return {"w": d["w"], "b": float(d["b"]), "threshold": float(d["threshold"]),
                "embedding_model": str(d["embedding_model"]), "version": str(d["version"])}
    except Exception as e:                                  # never fatal
        logger.warning(f"Finding classifier not loaded: {type(e).__name__}")
        return None


def threshold() -> Optional[float]:
    m = _model()
    return m["threshold"] if m else None


def version() -> Optional[str]:
    m = _model()
    return m["version"] if m else None


def probabilities(sentences: list[str]) -> Optional[list[float]]:
    """P(abnormal) for each sentence, or None when the detector is unavailable."""
    m = _model()
    if m is None or not sentences:
        return None
    try:
        import ollama
        resp = ollama.embed(model=m["embedding_model"], input=list(sentences))
        x = np.asarray(resp["embeddings"], dtype=np.float32)
        x = x / np.maximum(np.linalg.norm(x, axis=1, keepdims=True), 1e-9)
        z = x @ m["w"] + m["b"]
        return [float(p) for p in 1.0 / (1.0 + np.exp(-z))]
    except Exception as e:                                  # embedding service down: rules only
        logger.warning(f"Finding classifier skipped: {type(e).__name__}")
        return None
