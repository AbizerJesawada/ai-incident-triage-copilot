import csv
import json
import os
from pathlib import Path

import joblib
from sklearn.metrics import accuracy_score


TRAINING_DIR = Path(__file__).resolve().parent
BACKEND_DIR = TRAINING_DIR.parent
REPO_DIR = BACKEND_DIR.parent
ARTIFACTS_DIR = BACKEND_DIR / "artifacts"

EVALUATION_DATASET_CANDIDATES = [
    Path("/data/incident_evaluation.csv"),
    REPO_DIR / "sample-data" / "incident_evaluation.csv",
]

METADATA_CANDIDATES = [
    Path("/app/artifacts/candidate_incident_classifier_metadata.json"),
    ARTIFACTS_DIR / "candidate_incident_classifier_metadata.json",
    Path("/app/artifacts/incident_classifier_metadata.json"),
    ARTIFACTS_DIR / "incident_classifier_metadata.json",
]

MODEL_CANDIDATES = [
    Path("/app/artifacts/incident_classifier.joblib"),
    ARTIFACTS_DIR / "incident_classifier.joblib",
]


def resolve_evaluation_dataset_path() -> Path:
    override = os.getenv("EVALUATION_DATASET_PATH")

    if override:
        return Path(override)

    for candidate in EVALUATION_DATASET_CANDIDATES:
        if candidate.exists():
            return candidate

    raise FileNotFoundError(
        "Evaluation dataset not found. Set EVALUATION_DATASET_PATH or run "
        "from a checkout that contains sample-data/incident_evaluation.csv."
    )


def build_incident_text(row: dict[str, str]) -> str:
    return " ".join(
        [
            row["title"],
            row["description"],
            row["service_name"],
        ]
    )


def load_evaluation_rows() -> list[dict[str, str]]:
    evaluation_dataset_path = resolve_evaluation_dataset_path()

    if not evaluation_dataset_path.exists():
        raise FileNotFoundError(
            f"Evaluation dataset not found: {evaluation_dataset_path}"
        )

    with evaluation_dataset_path.open(
        encoding="utf-8",
        newline="",
    ) as file:
        return list(csv.DictReader(file))


def load_candidate_model_path() -> Path:
    model_path = os.getenv("MODEL_PATH")

    if model_path:
        return Path(model_path)

    for metadata_path in METADATA_CANDIDATES:
        if not metadata_path.exists():
            continue

        metadata = json.loads(
            metadata_path.read_text(encoding="utf-8")
        )

        for key in ("candidate_model_path", "active_model_path"):
            candidate = metadata.get(key)

            if candidate and Path(candidate).exists():
                return Path(candidate)

    for candidate in MODEL_CANDIDATES:
        if candidate.exists():
            return candidate

    raise FileNotFoundError(
        "No trained model found. Run training/train_incident_classifier.py "
        "or set MODEL_PATH."
    )


def main() -> None:
    rows = load_evaluation_rows()
    candidate_model_path = load_candidate_model_path()

    model_bundle = joblib.load(candidate_model_path)

    texts = [
        build_incident_text(row)
        for row in rows
    ]

    actual_categories = [
        row["category"]
        for row in rows
    ]

    actual_severities = [
        row["severity"]
        for row in rows
    ]

    predicted_categories = model_bundle[
        "category_model"
    ].predict(texts)

    predicted_severities = model_bundle[
        "severity_model"
    ].predict(texts)

    category_accuracy = accuracy_score(
        actual_categories,
        predicted_categories,
    )

    severity_accuracy = accuracy_score(
        actual_severities,
        predicted_severities,
    )

    print(f"Candidate model: {candidate_model_path}")
    print(f"Evaluation rows: {len(rows)}")
    print(
        "Category accuracy:",
        round(float(category_accuracy), 4),
    )
    print(
        "Severity accuracy:",
        round(float(severity_accuracy), 4),
    )
    print()
    print("Predictions:")

    for index, row in enumerate(rows):
        print(f"- {row['title']}")
        print(
            f"  Category: actual={actual_categories[index]}, "
            f"predicted={predicted_categories[index]}"
        )
        print(
            f"  Severity: actual={actual_severities[index]}, "
            f"predicted={predicted_severities[index]}"
        )


if __name__ == "__main__":
    main()