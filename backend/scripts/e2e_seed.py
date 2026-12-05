"""Seed and clean deterministic data for the browser E2E suite.

Usage (inside the backend container):

    python scripts/e2e_seed.py seed
    python scripts/e2e_seed.py cleanup

The seed prints JSON with the credentials and IDs the browser test needs.
Every row it creates is marked ``source=e2e`` or an ``e2e-`` user so cleanup
can remove it without touching real data.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import delete, or_, select

from app.auth_service import hash_password
from app.database import SessionLocal
from app.models import (
    BriefingSnapshot,
    EngineerNotification,
    FixMemoryReuse,
    Incident,
    IncidentChangeCorrelation,
    IncidentComment,
    IncidentReview,
    LLMGenerationLog,
    OnCallSchedule,
    PostIncidentReview,
    RemediationRecommendation,
    User,
)

ENGINEER_PASSWORD = "E2e-test-password1!"
SERVICE_NAME = "e2e-checkout"


def seed() -> None:
    suffix = uuid4().hex[:6]
    email = f"e2e-engineer-{suffix}@example.com"
    now = datetime.now(timezone.utc)
    db = SessionLocal()

    try:
        engineer = User(
            email=email,
            full_name="E2E Engineer",
            password_hash=hash_password(ENGINEER_PASSWORD),
            role="engineer",
        )
        db.add(engineer)
        db.flush()

        target = Incident(
            title="E2E briefing history incident",
            description=(
                "Customers report intermittent checkout failures after a "
                "deployment."
            ),
            service_name=SERVICE_NAME,
            predicted_category="application_error",
            predicted_severity="high",
            category_confidence=0.71,
            severity_confidence=0.69,
            triage_route="uncertain_escalation",
            model_tier="strong",
            human_review_required=True,
            triage_reason="Confidence is below the auto-approve threshold.",
            triaged_at=now,
            sla_due_at=now + timedelta(hours=1),
            sla_status="on_track",
            status="open",
            source="e2e",
            created_at=now,
        )
        db.add(target)

        resolved = Incident(
            title="E2E resolved incident for PIR",
            description=(
                "Checkout errors stopped after the team rolled back the "
                "release."
            ),
            service_name=SERVICE_NAME,
            predicted_category="application_error",
            predicted_severity="high",
            triage_route="auto_approve",
            status="resolved",
            source="e2e",
            resolved_by="E2E Engineer",
            resolution_note=(
                "Rolled back deploy-42 and confirmed checkout recovered."
            ),
            resolved_at=now - timedelta(minutes=10),
            sla_due_at=now - timedelta(minutes=5),
            sla_status="resolved",
            created_at=now - timedelta(hours=2),
        )
        db.add(resolved)
        db.flush()

        duplicate_a = Incident(
            title="E2E duplicate checkout failures",
            description="Payment retries fail for a subset of customers.",
            service_name=SERVICE_NAME,
            predicted_severity="high",
            status="open",
            source="e2e",
            created_at=now - timedelta(minutes=5),
            sla_due_at=now + timedelta(hours=1),
            sla_status="on_track",
        )
        duplicate_b = Incident(
            title="E2E duplicate checkout failures",
            description="Payment retries fail for a subset of customers.",
            service_name=SERVICE_NAME,
            predicted_severity="high",
            status="open",
            source="e2e",
            created_at=now - timedelta(minutes=4),
            sla_due_at=now + timedelta(hours=1),
            sla_status="on_track",
        )
        db.add(duplicate_a)
        db.add(duplicate_b)

        breach = Incident(
            title="E2E breached incident",
            description="Critical checkout outage awaiting an engineer.",
            service_name=SERVICE_NAME,
            predicted_severity="critical",
            status="open",
            source="e2e",
            created_at=now - timedelta(minutes=30),
            sla_due_at=now - timedelta(hours=2),
            sla_status="breached",
        )
        db.add(breach)

        for index in range(10):
            db.add(
                Incident(
                    title=f"E2E page incident {index + 1:02d}",
                    description="Pagination fixture incident.",
                    service_name=SERVICE_NAME,
                    severity="medium",
                    predicted_severity="medium",
                    status="open",
                    source="e2e",
                    created_at=now - timedelta(minutes=index + 1),
                    sla_due_at=now + timedelta(hours=4),
                    sla_status="on_track",
                )
            )

        db.flush()

        for index, text in enumerate(
            (
                "Seeded briefing one: errors started after rollout.",
                "Seeded briefing two: deploy 42 preceded the failures.",
            )
        ):
            db.add(
                BriefingSnapshot(
                    incident_id=target.id,
                    model_name="seeded-gemini",
                    briefing=text,
                    evidence_sources_json=json.dumps(
                        [
                            {
                                "source_type": "change_event",
                                "source_id": str(uuid4()),
                                "reference_id": f"DEP-{42 + index}",
                                "description": "Deployment correlation.",
                            }
                        ]
                    ),
                    unsupported_reference_ids_json=json.dumps([]),
                    grounding_status="verified",
                    created_at=now + timedelta(seconds=index),
                )
            )

        for index in range(2):
            db.add(
                EngineerNotification(
                    incident_id=target.id,
                    notification_type="review_required",
                    message=(
                        "E2E review needed for briefing history incident "
                        f"({index + 1})."
                    ),
                    status="pending",
                    created_at=now + timedelta(seconds=index),
                )
            )

        db.commit()

        print(
            json.dumps(
                {
                    "engineer_email": email,
                    "engineer_password": ENGINEER_PASSWORD,
                    "engineer_id": str(engineer.id),
                    "engineer_name": engineer.full_name,
                    "incident_id": str(target.id),
                    "target_title": target.title,
                    "page_title": "E2E page incident",
                    "service_name": SERVICE_NAME,
                    "resolved_id": str(resolved.id),
                    "resolved_title": resolved.title,
                    "duplicate_canonical_id": str(duplicate_a.id),
                    "duplicate_canonical_title": duplicate_a.title,
                    "duplicate_id": str(duplicate_b.id),
                    "breach_title": breach.title,
                }
            )
        )
    finally:
        db.close()


def cleanup() -> None:
    db = SessionLocal()

    try:
        incidents = list(
            db.scalars(
                select(Incident).where(
                    or_(
                        Incident.title.like("E2E %"),
                        Incident.source == "e2e",
                    )
                )
            ).all()
        )
        incident_ids = [incident.id for incident in incidents]

        if incident_ids:
            for model in (
                BriefingSnapshot,
                FixMemoryReuse,
                RemediationRecommendation,
                IncidentReview,
                IncidentComment,
                PostIncidentReview,
                EngineerNotification,
                IncidentChangeCorrelation,
                LLMGenerationLog,
            ):
                column = (
                    model.source_incident_id
                    if model is FixMemoryReuse
                    else model.incident_id
                )
                db.execute(delete(model).where(column.in_(incident_ids)))

            db.execute(
                delete(OnCallSchedule).where(
                    OnCallSchedule.service_name.like("e2e-%")
                )
            )
            db.execute(
                delete(Incident).where(Incident.id.in_(incident_ids))
            )

        db.execute(delete(User).where(User.email.like("e2e-%")))
        db.commit()
        print("cleanup_incidents=", len(incident_ids))
    finally:
        db.close()


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else "seed"

    if command == "seed":
        seed()
    elif command == "cleanup":
        cleanup()
    else:
        raise SystemExit(f"Unknown command: {command}")
