"""Tests for the LLM observability aggregation endpoint."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi.testclient import TestClient

from app.auth_service import create_access_token, hash_password
from app.database import SessionLocal
from app.llm_observability import summarize_generation_logs
from app.main import app
from app.models import Incident, LLMGenerationLog, User


def create_user(role: str = "engineer") -> User:
    db = SessionLocal()
    user = User(
        email=f"llm-ops-test-{uuid4()}@example.com",
        full_name=f"LLM Ops {role.title()}",
        password_hash=hash_password("secure-test-password"),
        role=role,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    db.expunge(user)
    db.close()
    return user


def headers(user: User) -> dict[str, str]:
    token = create_access_token(user_id=user.id, role=user.role)
    return {"Authorization": f"Bearer {token}"}


def _make_incident() -> Incident:
    incident_id = uuid4()

    with SessionLocal() as db:
        incident = Incident(
            id=incident_id,
            title="LLM observability incident",
            description="Fixture incident for generation-log aggregation.",
            service_name="observability-service",
            severity="high",
            status="open",
            source="test",
            sla_status="on_track",
        )
        db.add(incident)
        db.commit()
        db.expunge(incident)

    with SessionLocal() as db:
        fetched = db.get(Incident, incident_id)
        db.expunge(fetched)

    return fetched


def _delete_incident(incident_id) -> None:
    with SessionLocal() as db:
        incident = db.get(Incident, incident_id)
        if incident is not None:
            db.delete(incident)
            db.commit()


def _add_log(
    incident_id,
    *,
    surface: str | None,
    model: str,
    status: str,
    latency: float,
    prompt: int | None = None,
    response: int | None = None,
    grounding: str | None = None,
    created_at: datetime | None = None,
) -> None:
    with SessionLocal() as db:
        db.add(
            LLMGenerationLog(
                incident_id=incident_id,
                surface=surface,
                model_name=model,
                status=status,
                grounding_status=grounding,
                latency_ms=latency,
                prompt_token_count=prompt,
                response_token_count=response,
                created_at=created_at or datetime.now(timezone.utc),
            )
        )
        db.commit()


def test_summary_aggregates_models_surfaces_and_fallback() -> None:
    incident = _make_incident()

    try:
        _add_log(
            incident.id,
            surface="briefing",
            model="gemini-3.5-flash",
            status="success",
            latency=1000.0,
            prompt=100,
            response=50,
            grounding="verified",
        )
        _add_log(
            incident.id,
            surface="briefing",
            model="gemini-3.5-flash-lite",
            status="success",
            latency=3000.0,
            prompt=100,
            response=50,
        )
        _add_log(
            incident.id,
            surface="post_incident_review",
            model="unknown",
            status="error",
            latency=500.0,
        )
        _add_log(
            incident.id,
            surface=None,
            model="gemini-3.5-flash",
            status="success",
            latency=2000.0,
        )

        with SessionLocal() as db:
            summary = summarize_generation_logs(db=db, hours=24)

        assert summary["window_hours"] == 24
        totals = summary["totals"]
        assert totals["calls"] == 4
        assert totals["successful_calls"] == 3
        assert totals["failed_calls"] == 1
        assert totals["success_rate"] == 0.75
        assert totals["average_latency_ms"] == 1625.0
        assert totals["total_prompt_tokens"] == 200
        assert totals["total_response_tokens"] == 100
        assert totals["grounded_calls"] == 1

        by_model = summary["by_model"]
        assert set(by_model) == {
            "gemini-3.5-flash",
            "gemini-3.5-flash-lite",
            "unknown",
        }
        assert by_model["gemini-3.5-flash"]["calls"] == 2
        assert by_model["gemini-3.5-flash-lite"]["calls"] == 1
        assert by_model["unknown"]["failed_calls"] == 1

        by_surface = summary["by_surface"]
        assert by_surface["briefing"]["calls"] == 2
        assert by_surface["post_incident_review"]["failed_calls"] == 1
        assert by_surface["unlabeled"]["calls"] == 1

        # Fallback = successful calls that did not land on the primary model.
        # "unknown" rows are provider errors, not a fallback delivery.
        assert summary["fallback_calls"] == 1
        assert summary["fallback_rate"] == 0.25

        # p95 of [500, 1000, 2000, 3000]
        assert totals["p95_latency_ms"] == 3000.0
    finally:
        _delete_incident(incident.id)


def test_summary_excludes_rows_outside_the_window() -> None:
    incident = _make_incident()

    try:
        old_time = datetime.now(timezone.utc) - timedelta(hours=48)
        _add_log(
            incident.id,
            surface="briefing",
            model="gemini-3.5-flash",
            status="success",
            latency=9000.0,
            created_at=old_time,
        )

        with SessionLocal() as db:
            summary = summarize_generation_logs(db=db, hours=24)

        assert summary["totals"]["calls"] == 0
        assert summary["fallback_rate"] is None
        assert summary["by_model"] == {}

        with SessionLocal() as db:
            wide = summarize_generation_logs(db=db, hours=72)
        assert wide["totals"]["calls"] == 1
    finally:
        _delete_incident(incident.id)


def test_operations_endpoint_requires_engineer_role() -> None:
    client = TestClient(app)

    unauthenticated = client.get("/llm-operations/summary")
    assert unauthenticated.status_code in {401, 403}

    user = create_user(role="user")
    denied = client.get(
        "/llm-operations/summary",
        headers=headers(user),
    )
    assert denied.status_code == 403


def test_operations_endpoint_returns_schema() -> None:
    client = TestClient(app)
    engineer = create_user()

    response = client.get(
        "/llm-operations/summary?hours=48",
        headers=headers(engineer),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["window_hours"] == 48
    assert set(body) == {
        "window_hours",
        "totals",
        "fallback_calls",
        "fallback_rate",
        "by_model",
        "by_surface",
    }
    assert set(body["totals"]) == {
        "calls",
        "successful_calls",
        "failed_calls",
        "average_latency_ms",
        "p95_latency_ms",
        "total_prompt_tokens",
        "total_response_tokens",
        "grounded_calls",
        "success_rate",
    }

    invalid = client.get(
        "/llm-operations/summary?hours=0",
        headers=headers(engineer),
    )
    assert invalid.status_code == 422
