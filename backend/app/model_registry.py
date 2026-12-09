"""Model registry operations: the shared record of the active classifier.

The joblib file inside the image remains the load mechanism; the registry row
is the source of truth for which version is active, when it was promoted, and
with which metrics. Promotion is a human-approved script step — nothing in
the request path ever promotes a model.
"""

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models import ModelRegistry

ACTIVE_ARTIFACT_FILENAME = "incident_classifier.joblib"


def record_promotion(
    db: Session,
    *,
    version: str,
    metadata: dict,
    promoted_by: str = "promote_candidate_model",
) -> ModelRegistry:
    """Mark `version` active and retire the previous active row.

    Re-promoting an already-registered version updates that row instead of
    violating the unique constraint. Caller commits.
    """

    db.execute(
        update(ModelRegistry)
        .where(ModelRegistry.status == "active")
        .where(ModelRegistry.version != version)
        .values(status="retired")
    )

    category_metrics = metadata.get("category_metrics") or {}
    severity_metrics = metadata.get("severity_metrics") or {}

    existing = db.scalar(
        select(ModelRegistry).where(ModelRegistry.version == version)
    )

    if existing is not None:
        existing.artifact_filename = ACTIVE_ARTIFACT_FILENAME
        existing.status = "active"
        existing.category_accuracy = category_metrics.get("accuracy")
        existing.severity_accuracy = severity_metrics.get("accuracy")
        existing.training_row_count = metadata.get("dataset_row_count")
        existing.dataset_path = metadata.get("dataset_path")
        existing.trained_at = _parse_timestamp(metadata.get("trained_at"))
        existing.promoted_at = datetime.now(timezone.utc)
        existing.promoted_by = promoted_by
        db.flush()
        return existing

    row = ModelRegistry(
        version=version,
        artifact_filename=ACTIVE_ARTIFACT_FILENAME,
        status="active",
        category_accuracy=category_metrics.get("accuracy"),
        severity_accuracy=severity_metrics.get("accuracy"),
        training_row_count=metadata.get("dataset_row_count"),
        dataset_path=metadata.get("dataset_path"),
        trained_at=_parse_timestamp(metadata.get("trained_at")),
        promoted_at=datetime.now(timezone.utc),
        promoted_by=promoted_by,
    )
    db.add(row)
    db.flush()
    return row


def get_active_model(db: Session) -> ModelRegistry | None:
    """The currently active registry row, or None when never promoted."""

    return db.scalar(
        select(ModelRegistry)
        .where(ModelRegistry.status == "active")
        .order_by(ModelRegistry.promoted_at.desc())
        .limit(1)
    )


def active_model_info(db: Session) -> dict[str, object] | None:
    """A small dict for API responses, or None when no registry entry."""

    active = get_active_model(db)

    if active is None:
        return None

    return {
        "version": active.version,
        "artifact_filename": active.artifact_filename,
        "promoted_at": active.promoted_at.isoformat()
        if active.promoted_at
        else None,
        "promoted_by": active.promoted_by,
    }


def _parse_timestamp(raw: object) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None

    try:
        return datetime.fromisoformat(raw.strip())
    except ValueError:
        return None
