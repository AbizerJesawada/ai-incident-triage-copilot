from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import or_, select

from app.auth_service import create_access_token, hash_password
from app.database import SessionLocal
from app.main import app
from app.models import FixMemoryReuse, Incident, User


def create_user(role: str = "engineer") -> User:
    db = SessionLocal()

    user = User(
        email=f"fix-memory-test-{uuid4()}@example.com",
        full_name="Fix Memory Tester",
        password_hash=hash_password("secure-test-password"),
        role=role,
    )

    db.add(user)
    db.commit()
    db.refresh(user)
    db.expunge(user)
    db.close()

    return user


def create_resolved_incident(
    title: str,
    description: str,
    resolution_note: str,
) -> Incident:
    db = SessionLocal()
    resolved_at = datetime.now(timezone.utc) - timedelta(hours=1)

    incident = Incident(
        title=title,
        description=description,
        service_name="payment-api",
        predicted_category="application_error",
        predicted_severity="high",
        status="resolved",
        source="test",
        resolution_note=resolution_note,
        resolved_by="Prior Engineer",
        resolved_at=resolved_at,
        created_at=resolved_at - timedelta(minutes=30),
    )

    db.add(incident)
    db.commit()
    db.refresh(incident)
    db.expunge(incident)
    db.close()

    return incident


def create_open_incident() -> Incident:
    db = SessionLocal()

    incident = Incident(
        title="Checkout payment failures after deployment",
        description=(
            "Customers cannot complete card payments. "
            "Checkout requests are timing out."
        ),
        service_name="payment-api",
        predicted_category="application_error",
        predicted_severity="high",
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

    return {
        "Authorization": f"Bearer {token}",
    }


def delete_test_data(
    incident_ids: list[object],
    user_ids: list[object],
) -> None:
    db = SessionLocal()

    for reuse in db.scalars(
        select(FixMemoryReuse).where(
            or_(
                FixMemoryReuse.incident_id.in_(incident_ids),
                FixMemoryReuse.source_incident_id.in_(incident_ids),
            )
        )
    ).all():
        db.delete(reuse)

    for incident_id in incident_ids:
        incident = db.get(Incident, incident_id)

        if incident is not None:
            db.delete(incident)

    for user_id in user_ids:
        user = db.get(User, user_id)

        if user is not None:
            db.delete(user)

    db.commit()
    db.close()


def test_fix_memory_endpoint_returns_known_fix() -> None:
    engineer = create_user()
    source_incident = create_resolved_incident(
        title="Payment checkout outage after deployment",
        description=(
            "Customers could not complete card payments. "
            "Checkout requests timed out."
        ),
        resolution_note=(
            "Rolled back deployment deploy-42 and restarted the payment "
            "worker. Verified successful card payments."
        ),
    )
    incident = create_open_incident()
    client = TestClient(app)

    try:
        response = client.get(
            f"/incidents/{incident.id}/fix-memory",
            headers=get_headers(engineer),
        )

        assert response.status_code == 200

        memory = response.json()

        assert memory["recurrence_status"] in {"repeat", "chronic"}
        assert memory["known_fix_available"] is True
        assert memory["known_fix"]["incident_id"] == str(
            source_incident.id,
        )
        assert memory["known_fix_steps"]
        assert memory["reuse_count"] == 0
    finally:
        delete_test_data(
            incident_ids=[incident.id, source_incident.id],
            user_ids=[engineer.id],
        )


def test_fix_memory_reuse_is_idempotent() -> None:
    engineer = create_user()
    source_incident = create_resolved_incident(
        title="Payment checkout outage",
        description="Checkout payments failed for customers.",
        resolution_note="Rolled back deploy-42 and verified checkout.",
    )
    incident = create_open_incident()
    client = TestClient(app)

    try:
        payload = {
            "source_incident_id": str(source_incident.id),
        }

        first_response = client.post(
            f"/incidents/{incident.id}/fix-memory/reuse",
            headers=get_headers(engineer),
            json=payload,
        )
        second_response = client.post(
            f"/incidents/{incident.id}/fix-memory/reuse",
            headers=get_headers(engineer),
            json=payload,
        )

        assert first_response.status_code == 200
        assert second_response.status_code == 200
        assert first_response.json()["reuse_count"] == 1
        assert second_response.json()["reuse_count"] == 1
        assert (
            first_response.json()["engineer_name"] == "Fix Memory Tester"
        )
    finally:
        delete_test_data(
            incident_ids=[incident.id, source_incident.id],
            user_ids=[engineer.id],
        )


def test_normal_user_cannot_read_fix_memory() -> None:
    normal_user = create_user(role="user")
    incident = create_open_incident()
    client = TestClient(app)

    try:
        response = client.get(
            f"/incidents/{incident.id}/fix-memory",
            headers=get_headers(normal_user),
        )

        assert response.status_code == 403
    finally:
        delete_test_data(
            incident_ids=[incident.id],
            user_ids=[normal_user.id],
        )
