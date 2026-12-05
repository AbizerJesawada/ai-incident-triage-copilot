from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.auth_service import create_access_token, hash_password
from app.database import SessionLocal
from app.main import app
from app.models import (
    EngineerNotification,
    Incident,
    IncidentReview,
    User,
)


def create_user(role: str = "engineer") -> User:
    db = SessionLocal()

    user = User(
        email=f"review-test-{uuid4()}@example.com",
        full_name="Review Test Engineer",
        password_hash=hash_password("secure-test-password"),
        role=role,
    )

    db.add(user)
    db.commit()
    db.refresh(user)
    db.expunge(user)
    db.close()

    return user


def create_incident(
    human_review_required: bool = False,
) -> Incident:
    db = SessionLocal()

    incident = Incident(
        title="Review persistence test",
        description="A test incident for review history.",
        service_name="payment-api",
        status="open",
        source="test",
        human_review_required=human_review_required,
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
    incident_id: object,
    user_id: object,
) -> None:
    db = SessionLocal()

    # Delete the dependent rows first. SQLite silently ignores foreign keys,
    # so relying on ORM flush ordering hid this failure until PostgreSQL ran.
    db.execute(
        delete(EngineerNotification).where(
            EngineerNotification.incident_id == incident_id,
        )
    )
    db.execute(
        delete(IncidentReview).where(
            IncidentReview.incident_id == incident_id,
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


def test_review_is_saved_and_returned_in_history() -> None:
    engineer = create_user()
    incident = create_incident()
    client = TestClient(app)

    try:
        response = client.post(
            f"/incidents/{incident.id}/reviews",
            headers=get_headers(engineer),
            json={
                "reviewer_name": "Review Test Engineer",
                "decision": "approved",
                "review_note": "Confirmed the triage label.",
                "actual_category": "application_error",
                "actual_severity": "high",
            },
        )

        assert response.status_code == 201

        review_id = response.json()["id"]

        history_response = client.get(
            f"/incidents/{incident.id}/reviews",
            headers=get_headers(engineer),
        )

        assert history_response.status_code == 200
        assert len(history_response.json()) == 1
        assert history_response.json()[0]["id"] == review_id
        assert (
            history_response.json()[0]["actual_category"]
            == "application_error"
        )
    finally:
        delete_test_data(incident.id, engineer.id)


def test_normal_user_cannot_submit_review() -> None:
    normal_user = create_user(role="user")
    incident = create_incident()
    client = TestClient(app)

    try:
        response = client.post(
            f"/incidents/{incident.id}/reviews",
            headers=get_headers(normal_user),
            json={
                "reviewer_name": "Normal User",
                "decision": "approved",
            },
        )

        assert response.status_code == 403
    finally:
        delete_test_data(incident.id, normal_user.id)


def test_approved_review_removes_incident_from_queue() -> None:
    engineer = create_user()
    incident = create_incident(human_review_required=True)
    client = TestClient(app)

    try:
        queue_before = client.get(
            "/review-queue",
            headers=get_headers(engineer),
        )

        assert queue_before.status_code == 200
        assert any(
            row["id"] == str(incident.id)
            for row in queue_before.json()
        )

        response = client.post(
            f"/incidents/{incident.id}/reviews",
            headers=get_headers(engineer),
            json={"decision": "approved"},
        )

        assert response.status_code == 201

        queue_after = client.get(
            "/review-queue",
            headers=get_headers(engineer),
        )

        assert all(
            row["id"] != str(incident.id)
            for row in queue_after.json()
        )

        db = SessionLocal()
        refreshed = db.get(Incident, incident.id)
        assert refreshed.human_review_required is False
        db.close()
    finally:
        delete_test_data(incident.id, engineer.id)


def test_needs_investigation_keeps_incident_in_queue_active() -> None:
    engineer = create_user()
    incident = create_incident(human_review_required=True)
    client = TestClient(app)

    try:
        response = client.post(
            f"/incidents/{incident.id}/reviews",
            headers=get_headers(engineer),
            json={
                "decision": "needs_investigation",
                "review_note": "More evidence is needed.",
            },
        )

        assert response.status_code == 201

        queue_after = client.get(
            "/review-queue",
            headers=get_headers(engineer),
        )

        assert any(
            row["id"] == str(incident.id)
            for row in queue_after.json()
        )

        db = SessionLocal()
        refreshed = db.get(Incident, incident.id)
        assert refreshed.human_review_required is True
        db.close()
    finally:
        delete_test_data(incident.id, engineer.id)


def test_review_uses_authenticated_name_and_acknowledges_alert() -> None:
    engineer = create_user()
    incident = create_incident()
    client = TestClient(app)
    db = SessionLocal()

    notification = EngineerNotification(
        incident_id=incident.id,
        notification_type="human_review_required",
        message="Engineer review required.",
    )

    db.add(notification)
    db.commit()
    db.refresh(notification)
    notification_id = notification.id
    db.close()

    try:
        response = client.post(
            f"/incidents/{incident.id}/reviews",
            headers=get_headers(engineer),
            json={
                "reviewer_name": "Spoofed Name",
                "decision": "approved",
            },
        )

        assert response.status_code == 201
        assert (
            response.json()["reviewer_name"]
            == "Review Test Engineer"
        )

        db = SessionLocal()
        stored_notification = db.get(
            EngineerNotification,
            notification_id,
        )

        assert stored_notification.status == "read"
        assert stored_notification.read_at is not None
        db.close()
    finally:
        delete_test_data(incident.id, engineer.id)
