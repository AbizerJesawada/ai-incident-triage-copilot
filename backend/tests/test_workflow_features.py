"""Assignment, comments, merge, PIR, on-call, and SLO burn-rate tests."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.auth_service import create_access_token, hash_password
from app.database import SessionLocal
from app.main import app
from app.models import (
    BriefingSnapshot,
    EngineerNotification,
    Incident,
    IncidentChangeCorrelation,
    IncidentComment,
    LLMGenerationLog,
    OnCallSchedule,
    PostIncidentReview,
    RemediationRecommendation,
    User,
)


def create_user(role: str = "engineer") -> User:
    db = SessionLocal()
    user = User(
        email=f"workflow-test-{uuid4()}@example.com",
        full_name=f"Workflow {role.title()}",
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
    title: str,
    *,
    service_name: str = "workflow-test",
    status: str = "open",
    resolved_at: datetime | None = None,
    resolution_note: str | None = None,
    sla_due_at: datetime | None = None,
    created_at: datetime | None = None,
) -> Incident:
    db = SessionLocal()
    incident = Incident(
        title=title,
        description=f"{title} description with checkout failures.",
        service_name=service_name,
        status=status,
        severity="high",
        predicted_severity="high",
        source="test",
        sla_due_at=sla_due_at,
        sla_status="on_track",
        resolved_at=resolved_at,
        resolution_note=resolution_note,
        created_at=created_at or datetime.now(timezone.utc),
    )
    db.add(incident)
    db.commit()
    db.refresh(incident)
    db.expunge(incident)
    db.close()
    return incident


def headers(user: User) -> dict[str, str]:
    token = create_access_token(user_id=user.id, role=user.role)
    return {"Authorization": f"Bearer {token}"}


def cleanup(
    incident_ids: list | None = None,
    user_ids: list | None = None,
    notification_ids: list | None = None,
) -> None:
    incident_ids = incident_ids or []
    user_ids = user_ids or []
    notification_ids = notification_ids or []
    db = SessionLocal()

    try:
        if notification_ids:
            db.execute(
                delete(EngineerNotification).where(
                    EngineerNotification.id.in_(notification_ids)
                )
            )

        if incident_ids:
            db.execute(
                delete(IncidentComment).where(
                    IncidentComment.incident_id.in_(incident_ids)
                )
            )
            db.execute(
                delete(PostIncidentReview).where(
                    PostIncidentReview.incident_id.in_(incident_ids)
                )
            )
            db.execute(
                delete(LLMGenerationLog).where(
                    LLMGenerationLog.incident_id.in_(incident_ids)
                )
            )
            db.execute(
                delete(BriefingSnapshot).where(
                    BriefingSnapshot.incident_id.in_(incident_ids)
                )
            )
            db.execute(
                delete(IncidentChangeCorrelation).where(
                    IncidentChangeCorrelation.incident_id.in_(incident_ids)
                )
            )
            db.execute(
                delete(RemediationRecommendation).where(
                    RemediationRecommendation.incident_id.in_(incident_ids)
                )
            )
            db.execute(
                delete(OnCallSchedule).where(
                    OnCallSchedule.service_name.like("workflow-test%")
                )
            )
            db.execute(
                delete(Incident).where(Incident.id.in_(incident_ids))
            )

        if user_ids:
            db.execute(delete(User).where(User.id.in_(user_ids)))

        db.commit()
    finally:
        db.close()


def test_assignment_and_comment_timeline() -> None:
    engineer = create_user()
    other_user = create_user(role="user")
    incident = create_incident("Assignment fixture")
    client = TestClient(app)

    try:
        engineers = client.get(
            "/engineers",
            headers=headers(engineer),
        )
        assert engineers.status_code == 200
        assert any(
            item["id"] == str(engineer.id)
            for item in engineers.json()
        )

        assigned = client.patch(
            f"/incidents/{incident.id}/assignee",
            headers=headers(engineer),
            json={"assigned_to_user_id": str(engineer.id)},
        )
        assert assigned.status_code == 200
        assert assigned.json()["assigned_to_name"] == engineer.full_name

        denied = client.patch(
            f"/incidents/{incident.id}/assignee",
            headers=headers(other_user),
            json={"assigned_to_user_id": str(engineer.id)},
        )
        assert denied.status_code == 403

        created = client.post(
            f"/incidents/{incident.id}/comments",
            headers=headers(engineer),
            json={"body": "Rolled back the deployment and saw recovery."},
        )
        assert created.status_code == 201
        assert created.json()["author_name"] == engineer.full_name

        listed = client.get(
            f"/incidents/{incident.id}/comments",
            headers=headers(engineer),
        )
        assert listed.status_code == 200
        assert len(listed.json()) == 1
    finally:
        cleanup(
            incident_ids=[incident.id],
            user_ids=[engineer.id, other_user.id],
        )


def test_duplicate_detection_and_merge() -> None:
    engineer = create_user()
    canonical = create_incident(
        "Checkout latency spike in payment service"
    )
    duplicate = create_incident(
        "Checkout latency spike in payment service"
    )
    client = TestClient(app)

    try:
        candidates = client.get(
            f"/incidents/{canonical.id}/duplicates",
            headers=headers(engineer),
        )
        assert candidates.status_code == 200
        candidate_ids = [
            item["id"] for item in candidates.json()
        ]
        assert str(duplicate.id) in candidate_ids

        merged = client.post(
            f"/incidents/{canonical.id}/merge",
            headers=headers(engineer),
            json={"duplicate_incident_id": str(duplicate.id)},
        )
        assert merged.status_code == 200
        assert merged.json()["id"] == str(canonical.id)

        db = SessionLocal()
        try:
            stored = db.get(Incident, duplicate.id)
            assert stored.status == "resolved"
            assert stored.duplicate_of_incident_id == canonical.id
            assert "Merged into incident" in stored.resolution_note
            comments = db.query(IncidentComment).filter(
                IncidentComment.incident_id == canonical.id
            ).all()
            assert len(comments) == 1
        finally:
            db.close()

        again = client.post(
            f"/incidents/{canonical.id}/merge",
            headers=headers(engineer),
            json={"duplicate_incident_id": str(duplicate.id)},
        )
        assert again.status_code == 409
    finally:
        cleanup(
            incident_ids=[canonical.id, duplicate.id],
            user_ids=[engineer.id],
        )


def test_post_incident_review_requires_resolution_and_persists(
    monkeypatch,
) -> None:
    engineer = create_user()
    open_incident = create_incident("PIR open fixture")
    resolved_incident = create_incident(
        "PIR resolved fixture",
        status="resolved",
        resolved_at=datetime.now(timezone.utc),
        resolution_note="Rolled back deploy-42 and traffic recovered.",
    )
    client = TestClient(app)

    def fake_generate(context: str) -> dict[str, object]:
        assert "Rolled back deploy-42" in context
        return {
            "content": "PIR: summary, impact, timeline, and follow-ups.",
            "model_name": "test-model",
            "prompt_token_count": 10,
            "response_token_count": 20,
        }

    monkeypatch.setattr(
        "app.routers.reviews.generate_post_incident_review",
        fake_generate,
    )

    try:
        rejected = client.post(
            f"/incidents/{open_incident.id}/post-incident-review",
            headers=headers(engineer),
        )
        assert rejected.status_code == 400

        created = client.post(
            f"/incidents/{resolved_incident.id}/post-incident-review",
            headers=headers(engineer),
        )
        assert created.status_code == 201
        payload = created.json()
        assert payload["content"].startswith("PIR")
        assert payload["generated_by"] == engineer.full_name
        assert payload["grounding_status"] == "unverified"

        history = client.get(
            f"/incidents/{resolved_incident.id}/post-incident-reviews",
            headers=headers(engineer),
        )
        assert history.status_code == 200
        assert len(history.json()) == 1
    finally:
        cleanup(
            incident_ids=[open_incident.id, resolved_incident.id],
            user_ids=[engineer.id],
        )


def test_post_incident_review_falls_back_to_stored_facts(
    monkeypatch,
) -> None:
    engineer = create_user()
    resolved_incident = create_incident(
        "PIR fallback fixture",
        status="resolved",
        resolved_at=datetime.now(timezone.utc),
        resolution_note="Rolled back deploy-42 and traffic recovered.",
    )
    client = TestClient(app)

    def failing_generate(context: str) -> dict[str, object]:
        raise RuntimeError("provider unavailable")

    monkeypatch.setattr(
        "app.routers.reviews.generate_post_incident_review",
        failing_generate,
    )

    try:
        created = client.post(
            f"/incidents/{resolved_incident.id}/post-incident-review",
            headers=headers(engineer),
        )

        assert created.status_code == 201
        payload = created.json()
        assert payload["model_name"] == "deterministic-fallback"
        assert payload["grounding_status"] == "unverified"
        assert (
            "AI generation is temporarily unavailable"
            in payload["content"]
        )
        assert "Rolled back deploy-42" in payload["content"]
    finally:
        cleanup(
            incident_ids=[resolved_incident.id],
            user_ids=[engineer.id],
        )


def test_slo_burn_rate_includes_on_call_owner() -> None:
    engineer = create_user()
    now = datetime.now(timezone.utc)
    service_name = f"workflow-test-{uuid4().hex[:6]}"
    breached = create_incident(
        "SLO breach fixture",
        service_name=service_name,
        sla_due_at=now - timedelta(hours=2),
        created_at=now - timedelta(minutes=30),
    )
    healthy = create_incident(
        "SLO healthy fixture",
        service_name=service_name,
        sla_due_at=now + timedelta(hours=4),
        created_at=now - timedelta(minutes=20),
    )
    client = TestClient(app)

    try:
        schedule = client.post(
            "/on-call",
            headers=headers(engineer),
            json={
                "service_name": service_name,
                "engineer_user_id": str(engineer.id),
                "starts_at": (now - timedelta(hours=1)).isoformat(),
                "ends_at": (now + timedelta(hours=1)).isoformat(),
            },
        )
        assert schedule.status_code == 201

        burn = client.get(
            "/analytics/sla-burn",
            headers=headers(engineer),
        )
        assert burn.status_code == 200
        entry = next(
            item
            for item in burn.json()["services"]
            if item["service_name"] == service_name
        )
        assert entry["breached"] == 1
        assert entry["open_incidents"] == 2
        assert entry["current_on_call"] == engineer.full_name
        assert entry["status"] in {"warning", "critical"}

        invalid = client.post(
            "/on-call",
            headers=headers(engineer),
            json={
                "service_name": service_name,
                "engineer_user_id": str(engineer.id),
                "starts_at": now.isoformat(),
                "ends_at": (now - timedelta(hours=1)).isoformat(),
            },
        )
        assert invalid.status_code == 400

        deleted = client.delete(
            f"/on-call/{schedule.json()['id']}",
            headers=headers(engineer),
        )
        assert deleted.status_code == 204
    finally:
        cleanup(
            incident_ids=[breached.id, healthy.id],
            user_ids=[engineer.id],
        )


def test_bulk_notification_read() -> None:
    engineer = create_user()
    incident = create_incident("Notification fixture")
    db = SessionLocal()
    notifications = [
        EngineerNotification(
            incident_id=incident.id,
            notification_type="review_required",
            message=f"Bulk notification {index}",
            status="pending",
        )
        for index in range(3)
    ]
    db.add_all(notifications)
    db.commit()
    notification_ids = [item.id for item in notifications]
    db.close()
    client = TestClient(app)

    try:
        response = client.patch(
            "/engineer-notifications/read-all",
            headers=headers(engineer),
        )
        assert response.status_code == 200
        assert response.json()["marked_read"] >= 3

        listed = client.get(
            "/engineer-notifications?status=pending",
            headers=headers(engineer),
        )
        assert listed.status_code == 200
        remaining_ids = {item["id"] for item in listed.json()}
        assert remaining_ids.isdisjoint(
            {str(notification_id) for notification_id in notification_ids}
        )
    finally:
        cleanup(
            incident_ids=[incident.id],
            user_ids=[engineer.id],
            notification_ids=notification_ids,
        )
