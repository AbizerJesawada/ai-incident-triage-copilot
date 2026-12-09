"""Tests for connection-pool configuration and the model registry."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import QueuePool

from app.database import engine
from app.model_registry import (
    active_model_info,
    get_active_model,
    record_promotion,
)
from app.database import SessionLocal
from app.models import ModelRegistry


def test_postgres_engine_uses_pooled_pre_ping_connections() -> None:
    url = str(engine.url)
    if url.startswith("postgresql"):
        assert isinstance(engine.pool, QueuePool)
        assert engine.pool._pre_ping is True
        assert engine.pool.size() >= 1


def test_promotion_sets_active_and_retires_previous() -> None:
    with SessionLocal() as db:
        db.query(ModelRegistry).delete()
        db.commit()

        first = record_promotion(
            db,
            version="candidate-2026-01-01-000000",
            metadata={
                "category_metrics": {"accuracy": 0.75},
                "severity_metrics": {"accuracy": 0.25},
                "dataset_row_count": 50,
                "dataset_path": "/data/incidents_training.csv",
                "trained_at": "2026-01-01T00:00:00+00:00",
            },
        )
        db.commit()

        assert first.status == "active"
        assert first.category_accuracy == 0.75
        assert first.severity_accuracy == 0.25
        assert first.training_row_count == 50
        assert first.trained_at == datetime.fromisoformat(
            "2026-01-01T00:00:00+00:00"
        )

        second = record_promotion(
            db,
            version="candidate-2026-02-02-000000",
            metadata={
                "category_metrics": {"accuracy": 0.80},
                "severity_metrics": {"accuracy": 0.30},
            },
        )
        db.commit()

        db.expire_all()
        assert first.status == "retired"
        assert second.status == "active"

        active = get_active_model(db)
        assert active is not None
        assert active.version == "candidate-2026-02-02-000000"

        info = active_model_info(db)
        assert info["version"] == "candidate-2026-02-02-000000"
        assert info["artifact_filename"] == "incident_classifier.joblib"

        db.query(ModelRegistry).delete()
        db.commit()

    assert active_model_info(SessionLocal()) is None


def test_repromoting_same_version_updates_row() -> None:
    with SessionLocal() as db:
        db.query(ModelRegistry).delete()
        db.commit()

        version = "candidate-2026-03-03-000000"
        first = record_promotion(
            db, version=version, metadata={}
        )
        db.commit()

        later = datetime.now(timezone.utc) + timedelta(seconds=5)
        first.promoted_at = later
        db.commit()

        again = record_promotion(db, version=version, metadata={})
        db.commit()

        assert again.id == first.id
        assert again.status == "active"
        assert db.query(ModelRegistry).count() == 1

        db.query(ModelRegistry).delete()
        db.commit()
