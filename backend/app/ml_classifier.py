import json
import os
from functools import lru_cache
from pathlib import Path

import joblib

from app.severity_calibration import cost_sensitive_prediction


BACKEND_DIR = Path(__file__).resolve().parent.parent


def get_artifact_dir() -> Path:
    """Resolve the model directory for Docker, local runs, and tests."""

    configured_dir = os.getenv("MODEL_ARTIFACT_DIR", "").strip()

    if configured_dir:
        return Path(configured_dir)

    docker_artifact_dir = Path("/app/artifacts")

    if docker_artifact_dir.exists():
        return docker_artifact_dir

    return BACKEND_DIR / "artifacts"


def get_model_path() -> Path:
    return get_artifact_dir() / "incident_classifier.joblib"


def get_metadata_path() -> Path:
    return get_artifact_dir() / "incident_classifier_metadata.json"


@lru_cache
def load_models() -> dict:
    model_path = get_model_path()

    if not model_path.exists():
        raise FileNotFoundError(
            "Incident classifier model was not found. "
            "Run the training script first."
        )

    return joblib.load(model_path)


def build_incident_text(
    title: str,
    description: str,
    service_name: str,
) -> str:
    return " ".join([title, description, service_name])


def predict_incident(
    title: str,
    description: str,
    service_name: str,
) -> dict[str, object]:
    models = load_models()
    incident_text = build_incident_text(
        title=title,
        description=description,
        service_name=service_name,
    )

    category_model = models["category_model"]
    severity_model = models["severity_model"]

    category_prediction = category_model.predict([incident_text])[0]
    severity_probabilities = severity_model.predict_proba(
        [incident_text]
    )[0]
    calibrated_severity = cost_sensitive_prediction(
        classes=[str(label) for label in severity_model.classes_],
        probabilities=[
            float(probability)
            for probability in severity_probabilities
        ],
    )

    category_confidence = float(
        category_model.predict_proba([incident_text]).max()
    )
    severity_confidence = float(
        calibrated_severity["confidence"]
    )

    return {
        "predicted_category": category_prediction,
        "predicted_severity": calibrated_severity["severity"],
        "category_confidence": round(category_confidence, 4),
        "severity_confidence": round(severity_confidence, 4),
    }


def get_model_metadata() -> dict:
    metadata_path = get_metadata_path()

    if not metadata_path.exists():
        raise FileNotFoundError(
            "Incident classifier metadata was not found. "
            "Run the training script first."
        )

    return json.loads(metadata_path.read_text(encoding="utf-8"))
