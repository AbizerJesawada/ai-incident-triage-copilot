"""Semantic-search fallback tests."""

from types import SimpleNamespace

from app.database import SessionLocal
from app.semantic_search_service import (
    find_semantic_similar_incidents,
    semantic_search_enabled,
    semantic_search_status,
    store_incident_embeddings,
)


def test_semantic_search_can_be_disabled() -> None:
    incident = SimpleNamespace(
        id="00000000-0000-0000-0000-000000000000",
        title="Checkout outage",
        description="Customers cannot pay.",
        service_name="checkout",
    )
    db = SessionLocal()

    try:
        assert semantic_search_enabled() is False
        assert (
            find_semantic_similar_incidents(db, incident)
            is None
        )
        assert store_incident_embeddings(db, [incident]) is False

        status = semantic_search_status(db)

        assert status["enabled"] is False
        assert status["available"] is False
        assert status["embedded_incidents"] == 0
    finally:
        db.close()


def test_semantic_status_reports_configuration() -> None:
    db = SessionLocal()

    try:
        status = semantic_search_status(db)

        assert "configured" in status
        assert "model" in status
        assert "dimension" in status
        assert isinstance(status["dimension"], int)
        assert status["dimension"] > 0
    finally:
        db.close()
