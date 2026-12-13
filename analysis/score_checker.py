"""Phase 9 Blind Detector Score Checker (F1 and switch-localization accuracy)."""

from __future__ import annotations

import json
from pathlib import Path


def score_predictions(y_true: list[bool], y_pred: list[bool]) -> dict[str, float]:
    if len(y_true) != len(y_pred):
        raise ValueError("Length mismatch between y_true and y_pred")
    tp = sum(1 for t, p in zip(y_true, y_pred) if t and p)
    fp = sum(1 for t, p in zip(y_true, y_pred) if (not t) and p)
    fn = sum(1 for t, p in zip(y_true, y_pred) if t and (not p))
    tn = sum(1 for t, p in zip(y_true, y_pred) if (not t) and (not p))

    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    acc = (tp + tn) / len(y_true) if y_true else 0.0
    return {"accuracy": acc, "precision": precision, "recall": recall, "f1": f1}


def score_session_labels(labels_json: Path, y_pred: list[bool]) -> dict[str, float]:
    rows = json.loads(labels_json.read_text(encoding="utf-8"))
    y_true = [r["source"] != "real" for r in rows]
    return score_predictions(y_true, y_pred)

