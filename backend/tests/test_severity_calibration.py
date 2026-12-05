"""Cost-sensitive severity calibration tests."""

import json
from pathlib import Path

from app.severity_calibration import (
    DEFAULT_COSTS,
    choose_severity,
    cost_sensitive_prediction,
    load_calibration,
)


def test_under_estimation_is_more_expensive_than_over_estimation() -> None:
    decision = choose_severity(
        {
            "low": 0.5,
            "medium": 0.3,
            "high": 0.15,
            "critical": 0.05,
        }
    )

    # Even though "low" is the most likely single label, choosing it is more
    # expensive than choosing "high" because missing a severe incident costs
    # far more.
    assert decision["severity"] == "high"
    assert decision["confidence"] == 0.15
    assert decision["expected_costs"]["low"] > decision["expected_costs"][
        "high"
    ]


def test_uniform_probabilities_are_safe() -> None:
    decision = choose_severity(
        {
            "low": 0.25,
            "medium": 0.25,
            "high": 0.25,
            "critical": 0.25,
        }
    )

    assert decision["severity"] in DEFAULT_COSTS
    assert decision["confidence"] > 0


def test_empty_probabilities_default_to_medium() -> None:
    decision = choose_severity({})

    assert decision["severity"] == "medium"
    assert decision["confidence"] == 0.0


def test_calibration_file_overrides_cost_matrix(
    tmp_path: Path,
    monkeypatch,
) -> None:
    calibration_path = tmp_path / "severity_calibration.json"
    calibration_path.write_text(
        json.dumps(
            {
                "cost_matrix": {
                    "low": {
                        "low": 0,
                        "medium": 100,
                        "high": 100,
                        "critical": 100,
                    },
                    "medium": {
                        "low": 100,
                        "medium": 0,
                        "high": 100,
                        "critical": 100,
                    },
                    "high": {
                        "low": 100,
                        "medium": 100,
                        "high": 0,
                        "critical": 100,
                    },
                    "critical": {
                        "low": 100,
                        "medium": 100,
                        "high": 100,
                        "critical": 0,
                    },
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv(
        "SEVERITY_CALIBRATION_PATH",
        str(calibration_path),
    )
    load_calibration.cache_clear()

    try:
        assert load_calibration() is not None

        decision = cost_sensitive_prediction(
            classes=["low", "medium", "high", "critical"],
            probabilities=[0.4, 0.35, 0.2, 0.05],
        )

        # With a symmetric (argmax-like) cost matrix the highest probability
        # wins instead of the safety-biased default.
        assert decision["severity"] == "low"
    finally:
        load_calibration.cache_clear()
        monkeypatch.delenv("SEVERITY_CALIBRATION_PATH", raising=False)


def test_invalid_calibration_file_falls_back_to_defaults(
    tmp_path: Path,
    monkeypatch,
) -> None:
    calibration_path = tmp_path / "broken.json"
    calibration_path.write_text("{not-json", encoding="utf-8")
    monkeypatch.setenv(
        "SEVERITY_CALIBRATION_PATH",
        str(calibration_path),
    )
    load_calibration.cache_clear()

    try:
        assert load_calibration() is None

        decision = cost_sensitive_prediction(
            classes=["low", "medium"],
            probabilities=[0.5, 0.5],
        )

        assert decision["severity"] == "medium"
    finally:
        load_calibration.cache_clear()
        monkeypatch.delenv("SEVERITY_CALIBRATION_PATH", raising=False)
