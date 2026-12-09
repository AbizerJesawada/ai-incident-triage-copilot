import json
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import delete

import app.main  # noqa: F401 - keeps router modules registered
from app.auth_service import create_access_token, hash_password
from app.database import SessionLocal
from app.main import app
from app.models import (
    BriefingSnapshot,
    Incident,
    LLMGenerationLog,
    User,
)


def create_engineer() -> User:
    db = SessionLocal()

    user = User(
        email=f"briefing-test-{uuid4()}@example.com",
        full_name="Briefing Test Engineer",
        password_hash=hash_password("secure-test-password"),
        role="engineer",
    )

    db.add(user)
    db.commit()
    db.refresh(user)
    db.expunge(user)
    db.close()

    return user


def create_incident() -> Incident:
    db = SessionLocal()

    incident = Incident(
        title="Briefing history test",
        description="Checkout requests fail intermittently.",
        service_name="payment-api",
        status="open",
        source="test",
    )

    db.add(incident)
    db.commit()
    db.refresh(incident)
    db.expunge(incident)
    db.close()

    return incident


def get_headers(user: User) -> dict[str, str]:
    token = create_access_token(
        user_id=user.id,
        role=user.role,
    )

    return {"Authorization": f"Bearer {token}"}


def delete_test_data(incident_id, user_id) -> None:
    db = SessionLocal()

    db.execute(
        delete(BriefingSnapshot).where(
            BriefingSnapshot.incident_id == incident_id,
        )
    )
    db.execute(
        delete(LLMGenerationLog).where(
            LLMGenerationLog.incident_id == incident_id,
        )
    )

    incident = db.get(Incident, incident_id)

    if incident is not None:
        db.delete(incident)

    user = db.get(User, user_id)

    if user is not None:
        db.delete(user)

    db.commit()
    db.close()


def test_briefing_generation_saves_a_comparable_snapshot(
    monkeypatch,
) -> None:
    engineer = create_engineer()
    incident = create_incident()
    client = TestClient(app)

    def fake_generate(incident_context: str) -> dict[str, object]:
        assert "Briefing history test" in incident_context
        return {
            "briefing": (
                "Checkout failures are consistent with the payment-api "
                "deployment. Verify the rollout and roll back if needed."
            ),
            "model_name": "test-gemini",
            "prompt_token_count": 120,
            "response_token_count": 40,
        }

    monkeypatch.setattr(
        "app.routers.investigation.generate_incident_briefing",
        fake_generate,
    )

    try:
        response = client.get(
            f"/incidents/{incident.id}/briefing",
            headers=get_headers(engineer),
        )

        assert response.status_code == 200
        assert response.json()["grounding_status"] == "verified"

        history = client.get(
            f"/incidents/{incident.id}/briefings",
            headers=get_headers(engineer),
        )

        assert history.status_code == 200
        snapshots = history.json()
        assert len(snapshots) == 1
        assert snapshots[0]["model_name"] == "test-gemini"
        assert "payment-api deployment" in snapshots[0]["briefing"]
        assert snapshots[0]["grounding_status"] == "verified"
        assert snapshots[0]["evidence_sources"] == []
        assert snapshots[0]["unsupported_reference_ids"] == []
    finally:
        delete_test_data(incident.id, engineer.id)


def test_briefing_falls_back_to_stored_facts(monkeypatch) -> None:
    engineer = create_engineer()
    incident = create_incident()
    client = TestClient(app)

    def failing_generate(incident_context: str) -> dict[str, object]:
        raise RuntimeError("provider unavailable")

    monkeypatch.setattr(
        "app.routers.investigation.generate_incident_briefing",
        failing_generate,
    )

    try:
        response = client.get(
            f"/incidents/{incident.id}/briefing",
            headers=get_headers(engineer),
        )

        assert response.status_code == 200
        payload = response.json()
        assert payload["grounding_status"] == "unverified"
        assert "AI generation is temporarily unavailable" in payload["briefing"]
        assert "Briefing history test" in payload["briefing"]

        history = client.get(
            f"/incidents/{incident.id}/briefings",
            headers=get_headers(engineer),
        )

        snapshots = history.json()
        assert len(snapshots) == 1
        assert snapshots[0]["model_name"] == "deterministic-fallback"
    finally:
        delete_test_data(incident.id, engineer.id)


def test_briefing_history_is_engineer_only_and_parses_evidence() -> None:
    engineer = create_engineer()
    incident = create_incident()
    client = TestClient(app)
    snapshot_id = uuid4()

    db = SessionLocal()
    db.add(
        BriefingSnapshot(
            id=snapshot_id,
            incident_id=incident.id,
            model_name="test-gemini",
            briefing="Evidence points at deploy 42.",
            evidence_sources_json=json.dumps([]),
            unsupported_reference_ids_json=json.dumps([]),
            grounding_status="verified",
        )
    )
    db.commit()
    db.close()

    try:
        response = client.get(
            f"/incidents/{incident.id}/briefings",
            headers=get_headers(engineer),
        )

        assert response.status_code == 200
        assert len(response.json()) == 1

        user = User(
            email=f"briefing-user-{uuid4()}@example.com",
            full_name="Normal User",
            password_hash=hash_password("secure-test-password"),
            role="user",
        )
        db = SessionLocal()
        db.add(user)
        db.commit()
        db.refresh(user)
        db.close()

        try:
            forbidden = client.get(
                f"/incidents/{incident.id}/briefings",
                headers=get_headers(user),
            )
            assert forbidden.status_code == 403
        finally:
            db = SessionLocal()
            db.delete(db.get(User, user.id))
            db.commit()
            db.close()
    finally:
        delete_test_data(incident.id, engineer.id)
