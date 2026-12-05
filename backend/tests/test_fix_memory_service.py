from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

from app.fix_memory_service import (
    build_fix_memory,
    build_fix_memory_insights,
    build_problem_signature,
    extract_fix_steps,
)


def make_incident(
    title: str,
    description: str,
    service_name: str,
    category: str | None = None,
    status: str = "open",
    resolution_note: str | None = None,
    resolved_minutes_ago: int = 60,
    resolution_minutes: int = 40,
) -> SimpleNamespace:
    resolved_at = datetime.now(timezone.utc) - timedelta(
        minutes=resolved_minutes_ago,
    )

    return SimpleNamespace(
        id=uuid4(),
        title=title,
        description=description,
        service_name=service_name,
        predicted_category=category,
        status=status,
        resolution_note=resolution_note,
        resolved_by="Test Engineer" if resolution_note else None,
        resolved_at=resolved_at if resolution_note else None,
        created_at=resolved_at - timedelta(minutes=resolution_minutes),
    )


def test_recurring_payment_incident_returns_known_fix() -> None:
    incident = make_incident(
        title="Checkout payment failures after deployment",
        description=(
            "Customers cannot complete card payments. "
            "Checkout requests fail with timeouts."
        ),
        service_name="payment-api",
        category="application_error",
    )

    resolved_incidents = [
        make_incident(
            title="Payment checkout outage after deployment",
            description=(
                "Customers could not complete card payments. "
                "Checkout requests timed out."
            ),
            service_name="payment-api",
            category="application_error",
            status="resolved",
            resolution_note=(
                "Rolled back deployment deploy-42 and confirmed checkout. "
                "Restarted the payment worker; verified successful card "
                "payments."
            ),
            resolution_minutes=35,
        ),
        make_incident(
            title="Card payment checkout errors",
            description=(
                "Card checkout requests were failing for customers."
            ),
            service_name="payment-api",
            category="application_error",
            status="resolved",
            resolution_note=(
                "Cleared the stale connection pool and restarted the "
                "payment worker."
            ),
            resolution_minutes=65,
        ),
        make_incident(
            title="Office Wi-Fi is slow",
            description="Laptops in the office lose connectivity.",
            service_name="office-network",
            category="network",
            status="resolved",
            resolution_note="Replaced the access point.",
        ),
    ]

    memory = build_fix_memory(
        incident=incident,
        resolved_incidents=resolved_incidents,
    )

    assert memory["recurrence_status"] == "chronic"
    assert memory["recurrence_count"] >= 2
    assert memory["known_fix_available"] is True
    assert memory["recurrence_risk_score"] >= 60
    assert memory["known_fix"] is not None
    assert memory["known_fix"]["service_name"] == "payment-api"
    assert memory["known_fix"]["same_service"] is True
    assert len(memory["known_fix_steps"]) >= 2
    assert memory["median_resolution_minutes"] is not None


def test_unrelated_resolved_incident_is_not_suggested() -> None:
    incident = make_incident(
        title="Database replica lag",
        description="Read replicas are several minutes behind.",
        service_name="orders-db",
        category="database",
    )

    resolved_incidents = [
        make_incident(
            title="Marketing page typo",
            description="A heading on the pricing page was misspelled.",
            service_name="marketing-site",
            category="application_error",
            status="resolved",
            resolution_note="Corrected the heading and redeployed the page.",
        )
    ]

    memory = build_fix_memory(
        incident=incident,
        resolved_incidents=resolved_incidents,
    )

    assert memory["recurrence_status"] == "new"
    assert memory["known_fix_available"] is False
    assert memory["matches"] == []
    assert memory["recurrence_risk_score"] == 0


def test_no_resolved_memories_returns_guidance() -> None:
    incident = make_incident(
        title="Login failure",
        description="Users cannot sign in.",
        service_name="auth-api",
        category="authentication",
    )

    memory = build_fix_memory(
        incident=incident,
        resolved_incidents=[],
    )

    assert memory["recurrence_status"] == "new"
    assert "No reusable fix" in str(memory["summary"])


def test_stop_word_only_text_returns_empty_memory() -> None:
    incident = make_incident(
        title="the and",
        description="a of",
        service_name="payment-api",
    )
    resolved_incident = make_incident(
        title="the",
        description="a",
        service_name="payment-api",
        status="resolved",
        resolution_note="Rolled back deploy-42 and verified checkout.",
    )

    memory = build_fix_memory(
        incident=incident,
        resolved_incidents=[resolved_incident],
    )

    assert memory["recurrence_status"] == "new"
    assert memory["matches"] == []
    assert memory["known_fix_available"] is False


def test_extract_fix_steps_deduplicates_and_trims() -> None:
    steps = extract_fix_steps(
        "1. Roll back deploy-42; 2. Restart the worker. "
        "Restart the worker.\nConfirm checkout succeeds."
    )

    assert steps[0] == "Roll back deploy-42."
    assert any("Restart the worker." in step for step in steps)
    assert len(steps) == 3


def test_problem_signature_removes_noise_and_stop_words() -> None:
    signature = build_problem_signature(
        title="Payment API fails for order 12345",
        description=(
            "Request 550e8400-e29b-41d4-a716-446655440000 "
            "times out at checkout"
        ),
    )

    assert "payment" in signature
    assert "checkout" in signature
    assert "12345" not in signature
    assert "550e8400" not in signature


def test_fix_memory_insights_reports_coverage_and_top_fix() -> None:
    first = make_incident(
        title="Payment outage",
        description="Checkout failed.",
        service_name="payment-api",
        status="resolved",
        resolution_note="Rolled back deploy-42 and verified checkout.",
    )
    second = make_incident(
        title="Search outage",
        description="Search returned errors.",
        service_name="search-api",
        status="resolved",
        resolution_note="",
    )

    reuses = [
        SimpleNamespace(
            source_incident_id=first.id,
            reused_at=datetime.now(timezone.utc),
        ),
        SimpleNamespace(
            source_incident_id=first.id,
            reused_at=datetime.now(timezone.utc),
        ),
    ]

    insights = build_fix_memory_insights(
        resolved_incidents=[first, second],
        reuses=reuses,
    )

    assert insights["total_resolved_incidents"] == 2
    assert insights["memories_available"] == 1
    assert insights["coverage_percent"] == 50.0
    assert insights["total_reuses"] == 2
    assert insights["top_fixes"][0]["incident_id"] == first.id
    assert insights["top_fixes"][0]["reuse_count"] == 2
