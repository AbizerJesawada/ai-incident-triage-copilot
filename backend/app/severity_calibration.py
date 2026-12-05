"""Cost-sensitive severity decisions.

Under-estimating an incident is more expensive than over-estimating it. The
calibration file produced by ``training/calibrate_severity_thresholds.py``
defines that cost matrix; this module turns predicted class probabilities into
the lowest-expected-cost severity. Without a calibration file the behaviour is
the plain argmax prediction.
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path

SEVERITY_ORDER = ["low", "medium", "high", "critical"]

DEFAULT_COSTS = {
    "low": {
        "low": 0,
        "medium": 3,
        "high": 10,
        "critical": 20,
    },
    "medium": {
        "low": 1,
        "medium": 0,
        "high": 4,
        "critical": 10,
    },
    "high": {
        "low": 2,
        "medium": 1,
        "high": 0,
        "critical": 3,
    },
    "critical": {
        "low": 3,
        "medium": 2,
        "high": 1,
        "critical": 0,
    },
}


def get_calibration_path() -> Path:
    configured = os.getenv("SEVERITY_CALIBRATION_PATH", "").strip()

    if configured:
        return Path(configured)

    # Imported lazily to avoid a circular import: ml_classifier imports this
    # module to make cost-sensitive severity decisions.
    from app.ml_classifier import get_artifact_dir

    return get_artifact_dir() / "severity_calibration.json"


@lru_cache
def load_calibration() -> dict | None:
    path = get_calibration_path()

    if not path.exists():
        return None

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None

    if not isinstance(payload, dict):
        return None

    costs = payload.get("cost_matrix")

    if not isinstance(costs, dict):
        return None

    return payload


def _normalize_costs(costs: dict | None) -> dict[str, dict[str, float]]:
    if not costs:
        return DEFAULT_COSTS

    normalized: dict[str, dict[str, float]] = {}

    for predicted in SEVERITY_ORDER:
        row = costs.get(predicted)

        if not isinstance(row, dict):
            row = DEFAULT_COSTS[predicted]

        normalized[predicted] = {
            actual: float(row.get(actual, 0))
            for actual in SEVERITY_ORDER
        }

    return normalized


def choose_severity(
    probabilities: dict[str, float],
    costs: dict | None = None,
) -> dict[str, object]:
    """Return the lowest-expected-cost severity for the given probabilities."""

    matrix = _normalize_costs(costs)
    total = sum(max(0.0, float(value)) for value in probabilities.values())

    if total <= 0:
        return {
            "severity": "medium",
            "confidence": 0.0,
            "expected_costs": {},
        }

    normalized = {
        label: max(0.0, float(value)) / total
        for label, value in probabilities.items()
        if label in SEVERITY_ORDER
    }

    expected_costs = {}

    for predicted in SEVERITY_ORDER:
        expected_costs[predicted] = round(
            sum(
                probability * matrix[predicted][actual]
                for actual, probability in normalized.items()
            ),
            4,
        )

    # Prefer the higher severity on an exact tie.
    best = min(
        SEVERITY_ORDER,
        key=lambda label: (
            expected_costs[label],
            -SEVERITY_ORDER.index(label),
        ),
    )

    return {
        "severity": best,
        "confidence": round(normalized.get(best, 0.0), 4),
        "expected_costs": expected_costs,
    }


def cost_sensitive_prediction(
    classes: list[str],
    probabilities: list[float],
) -> dict[str, object]:
    calibration = load_calibration()
    costs = calibration.get("cost_matrix") if calibration else None

    return choose_severity(
        {
            str(label): float(probability)
            for label, probability in zip(classes, probabilities)
        },
        costs=costs,
    )
