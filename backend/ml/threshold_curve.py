from __future__ import annotations

from datetime import datetime, timezone

import numpy as np
import pandas as pd
from sklearn.model_selection import train_test_split

from backend.ml.preprocessing import LABEL_COLUMN, clean_dataframe, prepare_features


def _metrics_at(threshold: float, labels: np.ndarray, probabilities: np.ndarray) -> dict:
    predicted = probabilities >= threshold
    positive = labels == 1
    true_positive = int(np.sum(predicted & positive))
    false_positive = int(np.sum(predicted & ~positive))
    false_negative = int(np.sum(~predicted & positive))
    recall = true_positive / (true_positive + false_negative) if true_positive + false_negative else 0.0
    precision = true_positive / (true_positive + false_positive) if true_positive + false_positive else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "threshold": round(float(threshold), 4),
        "recall": round(float(recall), 4),
        "precision": round(float(precision), 4),
        "f1": round(float(f1), 4),
        "predicted_rate": round(float(predicted.mean()), 4),
    }


def build_threshold_curve(frame: pd.DataFrame, bundle: dict, step: float = 0.025) -> dict:
    cleaned, _ = clean_dataframe(frame)
    labels = pd.to_numeric(cleaned[LABEL_COLUMN], errors="raise").astype(int).to_numpy()
    features = prepare_features(cleaned)

    _, validation_x, _, validation_y = train_test_split(
        features, labels, test_size=0.25, random_state=42, stratify=labels
    )
    model = bundle["calibrated_model"]
    probabilities = model.predict_proba(validation_x)[:, 1]

    min_positive = max(5, int(round(len(validation_y) * 0.005)))
    grid = np.round(np.arange(0.05, 0.9 + step / 2, step), 4)
    curve = []
    for threshold in grid:
        predicted = probabilities >= threshold
        if int(predicted.sum()) < min_positive:
            continue
        curve.append(_metrics_at(float(threshold), validation_y, probabilities))

    metadata = bundle.get("metadata") or {}
    selected_threshold = float(metadata.get("threshold") or 0.5)
    return {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "model_version": metadata.get("version"),
        "validation_rows": int(len(validation_x)),
        "points": curve,
        "selected": _metrics_at(selected_threshold, validation_y, probabilities),
        "note": "阈值按 0.05–0.90 等距扫描，预测样本少于此区间的端点已略去；曲线仅反映该次随机划分下的召回率与精确率取舍，用于说明阈值决策依据，不代表业务最优阈值。",
    }
