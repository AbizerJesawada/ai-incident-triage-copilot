import json
import shutil
from datetime import datetime, timezone
from pathlib import Path


ARTIFACTS_DIR = Path("/app/artifacts")
CANDIDATE_METADATA_PATH = (
    ARTIFACTS_DIR / "candidate_incident_classifier_metadata.json"
)
ACTIVE_MODEL_PATH = ARTIFACTS_DIR / "incident_classifier.joblib"
ACTIVE_METADATA_PATH = (
    ARTIFACTS_DIR / "incident_classifier_metadata.json"
)


def main() -> None:
    if not CANDIDATE_METADATA_PATH.exists():
        raise FileNotFoundError(
            "Candidate metadata file was not found."
        )

    candidate_metadata = json.loads(
        CANDIDATE_METADATA_PATH.read_text(encoding="utf-8")
    )

    candidate_model_path = Path(
        candidate_metadata["candidate_model_path"]
    )

    if not candidate_model_path.exists():
        raise FileNotFoundError(
            f"Candidate model was not found: {candidate_model_path}"
        )

    approved_at = datetime.now(timezone.utc).isoformat()

    shutil.copy2(candidate_model_path, ACTIVE_MODEL_PATH)

    active_metadata = {
        **candidate_metadata,
        "promotion_status": "active",
        "promoted_at": approved_at,
        "active_model_path": str(ACTIVE_MODEL_PATH),
    }

    ACTIVE_METADATA_PATH.write_text(
        json.dumps(active_metadata, indent=2),
        encoding="utf-8",
    )

    _record_in_registry(candidate_metadata)

    print(
        "Promoted candidate model to active model:"
        f" {candidate_metadata['model_version']}"
    )
    print(f"Active model path: {ACTIVE_MODEL_PATH}")
    print(f"Active metadata path: {ACTIVE_METADATA_PATH}")


def _record_in_registry(candidate_metadata: dict) -> None:
    """Write the promotion to the model registry (best-effort).

    The artifact file promotion has already happened, so a database problem
    must not fail the script; it is retried by the next promotion. The
    registry exists so every replica and operator agrees on which version is
    active without reading files.
    """

    from app.database import SessionLocal
    from app.model_registry import record_promotion

    try:
        with SessionLocal() as db:
            row = record_promotion(
                db,
                version=str(candidate_metadata["model_version"]),
                metadata=candidate_metadata,
            )
            db.commit()
            active_version = row.version

        print(f"Registry updated: {active_version} is active")
    except Exception as error:  # noqa: BLE001 - promotion already succeeded
        print(
            "WARNING: could not update the model registry"
            f" ({type(error).__name__}: {error})"
        )


if __name__ == "__main__":
    main()