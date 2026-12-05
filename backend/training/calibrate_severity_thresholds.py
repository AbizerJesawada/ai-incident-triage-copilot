"""Evaluate and write a cost-sensitive severity calibration.

The script trains the same calibrated severity model as the training pipeline,
compares plain argmax against the cost-sensitive decision on a holdout split,
and writes ``severity_calibration.json`` for the API to consume.

Usage (inside the backend container):

    python training/calibrate_severity_thresholds.py

The calibration is only written when it does not increase expected cost on the
validation split. Engineer-confirmed feedback rows are included automatically
if ``artifacts/engineer_feedback_training.csv`` exists.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import joblib
from sklearn.metrics import accuracy_score
from sklearn.model_selection import train_test_split

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.severity_calibration import (  # noqa: E402
    DEFAULT_COSTS,
    SEVERITY_ORDER,
    choose_severity,
)
from training.train_incident_classifier import (  # noqa: E402
    FEEDBACK_DATASET_PATH,
    build_incident_text,
    create_calibrated_linear_svm_model,
    load_csv_rows,
)


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--dataset",
        default="/data/incidents_training.csv",
    )
    parser.add_argument(
        "--output",
        default="/app/artifacts/severity_calibration.json",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Write the calibration even when validation cost increases.",
    )

    return parser.parse_args()


def average_cost(
    actual_labels: list[str],
    predicted_labels: list[str],
    costs: dict,
) -> float:
    total = 0.0

    for actual, predicted in zip(actual_labels, predicted_labels):
        total += costs[predicted][actual]

    return total / max(1, len(actual_labels))


def main() -> None:
    arguments = parse_arguments()
    dataset_path = Path(arguments.dataset)
    rows = load_csv_rows(dataset_path)

    if FEEDBACK_DATASET_PATH.exists():
        rows += load_csv_rows(FEEDBACK_DATASET_PATH)

    if len(rows) < 20:
        raise SystemExit(
            "Need at least 20 labeled rows to calibrate severity."
        )

    texts = [build_incident_text(row) for row in rows]
    labels = [row["severity"] for row in rows]

    label_counts: dict[str, int] = {}

    for label in labels:
        label_counts[label] = label_counts.get(label, 0) + 1

    stratify = (
        labels
        if min(label_counts.values()) >= 2
        else None
    )

    train_texts, test_texts, train_labels, test_labels = (
        train_test_split(
            texts,
            labels,
            test_size=0.25,
            random_state=42,
            stratify=stratify,
        )
    )

    model = create_calibrated_linear_svm_model()
    model.fit(train_texts, train_labels)
    classes = [str(label) for label in model.classes_]
    raw_probabilities = model.predict_proba(test_texts)
    distributions = [
        {
            str(label): float(probability)
            for label, probability in zip(classes, row)
        }
        for row in raw_probabilities
    ]

    baseline_labels = [
        max(distribution, key=distribution.get)
        for distribution in distributions
    ]
    calibrated_labels = [
        choose_severity(distribution, DEFAULT_COSTS)["severity"]
        for distribution in distributions
    ]

    baseline_accuracy = accuracy_score(test_labels, baseline_labels)
    calibrated_accuracy = accuracy_score(test_labels, calibrated_labels)
    baseline_cost = average_cost(
        test_labels,
        baseline_labels,
        DEFAULT_COSTS,
    )
    calibrated_cost = average_cost(
        test_labels,
        calibrated_labels,
        DEFAULT_COSTS,
    )

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "dataset_path": str(dataset_path),
        "feedback_dataset_path": (
            str(FEEDBACK_DATASET_PATH)
            if FEEDBACK_DATASET_PATH.exists()
            else None
        ),
        "row_count": len(rows),
        "test_row_count": len(test_labels),
        "cost_matrix": DEFAULT_COSTS,
        "metrics": {
            "argmax_accuracy": round(float(baseline_accuracy), 4),
            "cost_sensitive_accuracy": round(
                float(calibrated_accuracy),
                4,
            ),
            "expected_cost": round(float(calibrated_cost), 4),
            "baseline_expected_cost": round(
                float(baseline_cost),
                4,
            ),
        },
        "severity_order": SEVERITY_ORDER,
    }

    output_path = Path(arguments.output)

    if (
        calibrated_cost > baseline_cost
        and not arguments.force
    ):
        raise SystemExit(
            "Cost-sensitive calibration increased validation cost. "
            "Use --force to write it anyway."
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(payload, indent=2),
        encoding="utf-8",
    )

    # Keep the candidate model next to the calibration for reproducibility.
    joblib.dump(
        {"severity_model": model},
        output_path.with_name("severity_calibration_model.joblib"),
    )

    print(f"Wrote calibration: {output_path}")
    print(
        "Validation accuracy:",
        round(float(baseline_accuracy), 4),
        "->",
        round(float(calibrated_accuracy), 4),
    )
    print(
        "Expected cost:",
        round(float(baseline_cost), 4),
        "->",
        round(float(calibrated_cost), 4),
    )


if __name__ == "__main__":
    main()
