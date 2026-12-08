from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.auth_service import create_access_token, hash_password
from app.database import SessionLocal
from app.main import app
from app.models import Incident, User


def create_user(role: str = "engineer") -> User:
    db = SessionLocal()
    user = User(
        email=f"pagination-test-{uuid4()}@example.com",
        full_name="Pagination Test User",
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
    service_name: str = "pagination-test",
    status: str = "open",
    severity: str = "medium",
    predicted_severity: str = "medium",
    reported_by_user_id=None,
    sla_due_at=None,
    created_at=None,
) -> Incident:
    db = SessionLocal()
    incident = Incident(
        title=title,
        description="Pagination fixture.",
        service_name=service_name,
        status=status,
        severity=severity,
        predicted_severity=predicted_severity,
        reported_by_user_id=reported_by_user_id,
        sla_due_at=sla_due_at,
        created_at=created_at or datetime.now(timezone.utc),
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


def cleanup(incident_ids, user_ids) -> None:
    db = SessionLocal()
    db.execute(delete(Incident).where(Incident.id.in_(incident_ids)))
    db.execute(delete(User).where(User.id.in_(user_ids)))
    db.commit()
    db.close()


def test_pagination_returns_total_and_page_slice() -> None:
    engineer = create_user()
    client = TestClient(app)
    prefix = f"Pagination fixture {uuid4().hex[:6]}"
    now = datetime.now(timezone.utc)
    incidents = [
        create_incident(
            f"{prefix} {index}",
            created_at=now - timedelta(minutes=index),
        )
        for index in range(5)
    ]

    try:
        response = client.get(
            "/incidents/page",
            params={
                "search": prefix,
                "limit": 2,
                "offset": 0,
            },
            headers=get_headers(engineer),
        )

        assert response.status_code == 200
        payload = response.json()
        assert payload["total"] == 5
        assert payload["limit"] == 2
        assert payload["offset"] == 0
        assert len(payload["items"]) == 2
        assert payload["items"][0]["title"] == f"{prefix} 0"
        assert payload["items"][1]["title"] == f"{prefix} 1"
        assert "pagination-test" in payload["services"]

        second_page = client.get(
            "/incidents/page",
            params={
                "search": prefix,
                "limit": 2,
                "offset": 2,
            },
            headers=get_headers(engineer),
        ).json()

        assert second_page["total"] == 5
        assert second_page["offset"] == 2
        assert len(second_page["items"]) == 2
        assert second_page["items"][0]["title"] == f"{prefix} 2"
    finally:
        cleanup(
            [incident.id for incident in incidents],
            [engineer.id],
        )


def test_pagination_applies_status_and_service_filters() -> None:
    engineer = create_user()
    client = TestClient(app)
    prefix = f"Filtered fixture {uuid4().hex[:6]}"
    service_name = f"service-{uuid4().hex[:6]}"
    incidents = [
        create_incident(f"{prefix} open", service_name=service_name),
        create_incident(
            f"{prefix} resolved",
            service_name=service_name,
            status="resolved",
        ),
        create_incident(
            f"{prefix} other",
            service_name=f"other-{uuid4().hex[:6]}",
        ),
    ]

    try:
        response = client.get(
            "/incidents/page",
            params={
                "search": prefix,
                "status": "open",
                "service_name": service_name,
            },
            headers=get_headers(engineer),
        )

        assert response.status_code == 200
        payload = response.json()
        assert payload["total"] == 1
        assert payload["items"][0]["title"] == f"{prefix} open"
    finally:
        cleanup(
            [incident.id for incident in incidents],
            [engineer.id],
        )


def test_pagination_filters_by_computed_sla_status() -> None:
    engineer = create_user()
    client = TestClient(app)
    prefix = f"SLA fixture {uuid4().hex[:6]}"
    now = datetime.now(timezone.utc)
    incidents = [
        create_incident(
            f"{prefix} breached",
            predicted_severity="critical",
            sla_due_at=now - timedelta(hours=1),
        ),
        create_incident(
            f"{prefix} open",
            predicted_severity="low",
            sla_due_at=now + timedelta(hours=24),
        ),
        create_incident(
            f"{prefix} resolved",
            status="resolved",
            predicted_severity="critical",
            sla_due_at=now - timedelta(hours=1),
        ),
    ]

    try:
        breached = client.get(
            "/incidents/page",
            params={
                "search": prefix,
                "sla_status": "breached",
            },
            headers=get_headers(engineer),
        ).json()
        resolved = client.get(
            "/incidents/page",
            params={
                "search": prefix,
                "sla_status": "resolved",
            },
            headers=get_headers(engineer),
        ).json()

        assert breached["total"] == 1
        assert breached["items"][0]["title"] == f"{prefix} breached"
        assert resolved["total"] == 1
        assert resolved["items"][0]["title"] == f"{prefix} resolved"
    finally:
        cleanup(
            [incident.id for incident in incidents],
            [engineer.id],
        )


def test_pagination_filters_by_predicted_severity() -> None:
    engineer = create_user()
    client = TestClient(app)
    prefix = f"Severity fixture {uuid4().hex[:6]}"
    incidents = [
        create_incident(
            f"{prefix} classified",
            severity="unknown",
            predicted_severity="critical",
        ),
        create_incident(
            f"{prefix} reported",
            severity="low",
            predicted_severity=None,
        ),
    ]

    try:
        headers = get_headers(engineer)
        critical = client.get(
            "/incidents/page",
            params={"search": prefix, "severity": "critical"},
            headers=headers,
        ).json()
        low = client.get(
            "/incidents/page",
            params={"search": prefix, "severity": "low"},
            headers=headers,
        ).json()
        listed = client.get(
            "/incidents",
            params={"severity": "critical", "limit": 100},
            headers=headers,
        ).json()

        assert critical["total"] == 1
        assert critical["items"][0]["title"] == f"{prefix} classified"
        assert low["total"] == 1
        assert low["items"][0]["title"] == f"{prefix} reported"
        assert any(
            incident["title"] == f"{prefix} classified"
            for incident in listed
        )
        assert all(
            incident["title"] != f"{prefix} reported"
            for incident in listed
        )
    finally:
        cleanup(
            [incident.id for incident in incidents],
            [engineer.id],
        )


def test_pagination_scopes_normal_users_to_their_own_reports() -> None:
    user = create_user(role="user")
    other_user = create_user(role="user")
    client = TestClient(app)
    prefix = f"Scoped fixture {uuid4().hex[:6]}"
    incidents = [
        create_incident(
            f"{prefix} mine",
            reported_by_user_id=user.id,
        ),
        create_incident(
            f"{prefix} theirs",
            reported_by_user_id=other_user.id,
        ),
    ]

    try:
        response = client.get(
            "/incidents/page",
            params={"search": prefix},
            headers=get_headers(user),
        )

        assert response.status_code == 200
        payload = response.json()
        assert payload["total"] == 1
        assert payload["items"][0]["title"] == f"{prefix} mine"
    finally:
        cleanup(
            [incident.id for incident in incidents],
            [user.id, other_user.id],
        )
