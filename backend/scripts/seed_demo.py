"""Seed a realistic demo dataset for screenshots and public demos.

Usage (inside the backend container):

    python scripts/seed_demo.py seed
    python scripts/seed_demo.py cleanup

The seed creates one engineer account plus a spread of incidents, resolved
fixes, change correlations, notifications, comments, and on-call entries.
Every row it creates is marked with ``source="demo"`` or the demo email so
cleanup can remove it without touching real data.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, or_, select

from app.auth_service import hash_password
from app.database import SessionLocal
from app.models import (
    BriefingSnapshot,
    ChangeEvent,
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
from app.schemas import ChangeEventCreate

DEMO_EMAIL = "demo@incident-copilot.dev"
DEMO_PASSWORD = "Demo-password-1"
DEMO_NAME = "Demo Engineer"

OPEN_INCIDENTS = [
    {
        "title": "Checkout failures spike after deploy 42",
        "description": (
            "Error rate on POST /checkout jumped from 0.3% to 11.4% minutes "
            "after deploy 42 reached the checkout-api fleet. Customers see a "
            "generic payment failure page."
        ),
        "service": "checkout-api",
        "category": "application_error",
        "severity": "critical",
        "minutes_ago": 35,
        "sla": "breached",
        "route": "critical_escalation",
        "review": True,
        "confidence": (0.91, 0.88),
    },
    {
        "title": "Payment retries failing for EU cards",
        "description": (
            "Card authorisations from EU issuers fail on the first retry and "
            "succeed only on the third attempt. Gateway latency is normal."
        ),
        "service": "payment-api",
        "category": "application_error",
        "severity": "high",
        "minutes_ago": 70,
        "sla": "at_risk",
        "route": "high_priority",
        "review": True,
        "confidence": (0.83, 0.79),
    },
    {
        "title": "Connection pool exhausted on orders-api",
        "description": (
            "Orders API is waiting on the database: 20 of 20 pooled "
            "connections are checked out and p99 latency is 8.2s."
        ),
        "service": "orders-api",
        "category": "database",
        "severity": "high",
        "minutes_ago": 120,
        "sla": "on_track",
        "route": "uncertain_escalation",
        "review": True,
        "confidence": (0.74, 0.66),
    },
    {
        "title": "SSO login latency above SLO",
        "description": (
            "Login through the identity provider takes 4.5s at p95 against a "
            "2s objective. Interactive logins only; refresh tokens are fine."
        ),
        "service": "auth-service",
        "category": "authentication",
        "severity": "medium",
        "minutes_ago": 180,
        "sla": "on_track",
        "route": "auto_approve",
        "review": False,
        "confidence": (0.86, 0.81),
    },
    {
        "title": "Intermittent 502s from checkout edge",
        "description": (
            "Roughly 1.8% of requests to checkout return 502 from the edge "
            "proxy. Retries usually succeed; no application errors logged."
        ),
        "service": "checkout-api",
        "category": "network",
        "severity": "high",
        "minutes_ago": 240,
        "sla": "at_risk",
        "route": "uncertain_escalation",
        "review": True,
        "confidence": (0.69, 0.72),
    },
    {
        "title": "Search returns empty results for long queries",
        "description": (
            "Queries longer than 120 characters return zero results instead of "
            "a partial match. Affects about 2% of search traffic."
        ),
        "service": "search-api",
        "category": "application_error",
        "severity": "medium",
        "minutes_ago": 300,
        "sla": "on_track",
        "route": "auto_approve",
        "review": False,
        "confidence": (0.78, 0.75),
    },
    {
        "title": "Notification worker backlog growing",
        "description": (
            "The outbound notification queue is at 48k messages and growing "
            "by 3k per hour. Delivery is delayed by about 40 minutes."
        ),
        "service": "notifications-worker",
        "category": "application_error",
        "severity": "low",
        "minutes_ago": 360,
        "sla": "on_track",
        "route": "auto_approve",
        "review": False,
        "confidence": (0.81, 0.7),
    },
    {
        "title": "Duplicate charge reports from mobile clients",
        "description": (
            "Nine customers report two authorisations for a single order from "
            "the mobile client. Server logs show one charge per order."
        ),
        "service": "payment-api",
        "category": "application_error",
        "severity": "high",
        "minutes_ago": 600,
        "sla": "on_track",
        "route": "high_priority",
        "review": True,
        "confidence": (0.72, 0.68),
    },
    {
        "title": "Session store memory pressure",
        "description": (
            "Redis session store is at 92% of maxmemory and evicting keys. "
            "Users are being logged out at random."
        ),
        "service": "auth-service",
        "category": "database",
        "severity": "medium",
        "minutes_ago": 720,
        "sla": "on_track",
        "route": "uncertain_escalation",
        "review": True,
        "confidence": (0.77, 0.63),
    },
    {
        "title": "Checkout webhook deliveries failing",
        "description": (
            "Order webhooks to three partners fail with 401 after the partner "
            "rotated their signing keys. Retries are backing off."
        ),
        "service": "checkout-api",
        "category": "authentication",
        "severity": "high",
        "minutes_ago": 840,
        "sla": "on_track",
        "route": "uncertain_escalation",
        "review": True,
        "confidence": (0.68, 0.71),
    },
]

RESOLVED_INCIDENTS = [
    {
        "title": "Checkout 500s after pricing config rollout",
        "description": (
            "Every checkout request failed with a 500 after the pricing "
            "config flag was enabled for 100% of traffic."
        ),
        "service": "checkout-api",
        "category": "application_error",
        "severity": "critical",
        "days_ago": 2,
        "resolution": (
            "Rolled back the checkout.new_pricing flag, drained the checkout "
            "pods, and confirmed the error rate returned to baseline within "
            "8 minutes."
        ),
    },
    {
        "title": "Payment gateway timeouts during peak traffic",
        "description": (
            "Gateway calls timed out for 4.1% of payments during the evening "
            "peak, with retries adding load to the gateway."
        ),
        "service": "payment-api",
        "category": "network",
        "severity": "high",
        "days_ago": 3,
        "resolution": (
            "Raised the gateway client timeout to 15s and added jittered "
            "retries; timeouts dropped from 4.1% to 0.2%."
        ),
    },
    {
        "title": "Orders API connection pool exhaustion",
        "description": (
            "The orders connection pool was exhausted by a long-running "
            "reporting query, stalling order placement."
        ),
        "service": "orders-api",
        "category": "database",
        "severity": "high",
        "days_ago": 4,
        "resolution": (
            "Increased pool_size to 20, added a 5s statement timeout, and "
            "restarted the API pods during the low-traffic window."
        ),
    },
    {
        "title": "SSO login loop for a subset of users",
        "description": (
            "Users with stale identity provider cookies were bounced between "
            "the app and the provider without completing login."
        ),
        "service": "auth-service",
        "category": "authentication",
        "severity": "high",
        "days_ago": 5,
        "resolution": (
            "Rotated the SSO cookie signing key and published a forced "
            "re-login, which cleared the stale sessions."
        ),
    },
    {
        "title": "Search index lag after reindex job",
        "description": (
            "The nightly reindex kept the search alias on a stale index for "
            "9 hours, so new products were invisible."
        ),
        "service": "search-api",
        "category": "application_error",
        "severity": "medium",
        "days_ago": 6,
        "resolution": (
            "Paused the reindex worker, rebuilt the alias swap, and re-ran "
            "the job with a 500-document batch size."
        ),
    },
    {
        "title": "TLS certificate expiry on the edge proxy",
        "description": (
            "The edge certificate expired, so browsers refused connections "
            "for about 11 minutes before the rotation completed."
        ),
        "service": "edge-proxy",
        "category": "network",
        "severity": "critical",
        "days_ago": 9,
        "resolution": (
            "Rotated the certificate, forced a proxy reload, and added a "
            "30-day expiry alert."
        ),
    },
    {
        "title": "Checkout failures spike after deploy 41",
        "description": (
            "Error rate on POST /checkout jumped from 0.4% to 10.8% minutes "
            "after deploy 41 reached the checkout-api fleet. Customers saw a "
            "generic payment failure page."
        ),
        "service": "checkout-api",
        "category": "application_error",
        "severity": "critical",
        "days_ago": 12,
        "resolution": (
            "Rolled back deploy 41 and confirmed checkout recovered within "
            "six minutes.\n"
            "1. Freeze further deploys to checkout-api.\n"
            "2. Roll back to the previous image tag.\n"
            "3. Watch the checkout error rate until it is under 1%.\n"
            "4. Add a canary gate for quote caching before the next rollout."
        ),
    },
]


def _incident_fields(
    item: dict,
    now: datetime,
    *,
    status: str,
    engineer_id,
) -> dict:
    created_at = now - timedelta(minutes=item["minutes_ago"]) if status == "open" else (
        now - timedelta(days=item["days_ago"])
    )
    sla_status = item.get("sla", "on_track")
    category_confidence, severity_confidence = item.get(
        "confidence", (0.8, 0.75)
    )
    sla_hours = {"critical": 1, "high": 4, "medium": 8, "low": 24}[item["severity"]]
    fields = {
        "title": item["title"],
        "description": item["description"],
        "service_name": item["service"],
        "severity": item["severity"],
        "predicted_category": item["category"],
        "predicted_severity": item["severity"],
        "category_confidence": category_confidence,
        "severity_confidence": severity_confidence,
        "triage_route": item.get("route", "auto_approve"),
        "model_tier": "strong" if category_confidence < 0.85 else "fast",
        "human_review_required": item.get("review", False),
        "triage_reason": (
            "Prediction confidence is below the auto-approve threshold."
            if item.get("review", False)
            else "Prediction confidence cleared the auto-approve threshold."
        ),
        "triaged_at": created_at + timedelta(seconds=30),
        "status": status,
        "source": "demo",
        "created_at": created_at,
        "updated_at": created_at,
    }
    if status == "open":
        fields["sla_status"] = sla_status
        fields["sla_due_at"] = created_at + timedelta(hours=sla_hours)
        if item.get("review", False):
            fields["assigned_to_user_id"] = engineer_id
    return fields


def seed() -> None:
    now = datetime.now(timezone.utc)
    db = SessionLocal()

    try:
        existing = db.scalar(select(User).where(User.email == DEMO_EMAIL))

        if existing is not None:
            print("demo_seed=already_present")
            return

        engineer = User(
            email=DEMO_EMAIL,
            full_name=DEMO_NAME,
            password_hash=hash_password(DEMO_PASSWORD),
            role="engineer",
        )
        db.add(engineer)
        db.flush()

        open_incidents = []
        for index, item in enumerate(OPEN_INCIDENTS):
            incident = Incident(
                **_incident_fields(
                    item, now, status="open", engineer_id=engineer.id
                )
            )
            db.add(incident)
            open_incidents.append(incident)

        resolved_incidents = []
        for index, item in enumerate(RESOLVED_INCIDENTS):
            created_at = now - timedelta(days=item["days_ago"])
            resolved_at = created_at + timedelta(hours=3, minutes=index * 7)
            incident = Incident(
                title=item["title"],
                description=item["description"],
                service_name=item["service"],
                severity=item["severity"],
                predicted_category=item["category"],
                predicted_severity=item["severity"],
                category_confidence=0.84,
                severity_confidence=0.77,
                triage_route="auto_approve",
                model_tier="fast",
                human_review_required=False,
                status="resolved",
                source="demo",
                resolved_by=DEMO_NAME,
                resolution_note=item["resolution"],
                resolved_at=resolved_at,
                sla_status="resolved",
                sla_due_at=created_at + timedelta(hours=2),
                created_at=created_at,
                updated_at=resolved_at,
            )
            db.add(incident)
            resolved_incidents.append(incident)

        db.flush()

        primary = open_incidents[0]
        payments = open_incidents[1]

        # Validate seed rows against the same schema the API uses so a typo
        # cannot create a change event the read models reject.
        deploy_data = ChangeEventCreate(
            service_name="checkout-api",
            event_type="deployment",
            description=(
                "Deploy 42 shipped checkout quote caching to 100% of traffic."
            ),
            reference_id="DEMO-DEPLOY-42",
            occurred_at=now - timedelta(minutes=50),
        )
        gateway_change_data = ChangeEventCreate(
            service_name="payment-api",
            event_type="configuration_change",
            description="Gateway client timeout lowered from 20s to 8s.",
            reference_id="DEMO-CONFIG-77",
            occurred_at=now - timedelta(minutes=95),
        )
        deploy = ChangeEvent(**deploy_data.model_dump())
        gateway_change = ChangeEvent(**gateway_change_data.model_dump())
        db.add(deploy)
        db.add(gateway_change)
        db.flush()

        db.add(
            IncidentChangeCorrelation(
                incident_id=primary.id,
                change_event_id=deploy.id,
                time_difference_minutes=15.0,
                correlation_score=0.94,
                correlation_reason=(
                    "Deployment finished 15 minutes before the first error "
                    "spike on the same service."
                ),
                created_at=now,
            )
        )
        db.add(
            IncidentChangeCorrelation(
                incident_id=payments.id,
                change_event_id=gateway_change.id,
                time_difference_minutes=25.0,
                correlation_score=0.81,
                correlation_reason=(
                    "Timeout change landed 25 minutes before retry failures "
                    "started on the payment gateway."
                ),
                created_at=now,
            )
        )

        db.add(
            BriefingSnapshot(
                incident_id=primary.id,
                model_name="gemini-2.5-flash",
                briefing=(
                    "Checkout error rate rose from 0.3% to 11.4% within "
                    "15 minutes of deploy 42, which enabled quote caching. "
                    "The failures are isolated to POST /checkout and started "
                    "after the deployment reached full traffic. Payment "
                    "gateway latency is normal, so the gateway is unlikely to "
                    "be the cause. Recommendation: roll back deploy 42 or "
                    "disable the quote caching flag before further "
                    "investigation."
                ),
                evidence_sources_json=json.dumps(
                    [
                        {
                            "source_type": "change_event",
                            "source_id": str(deploy.id),
                            "reference_id": "DEMO-DEPLOY-42",
                            "description": (
                                "Deploy 42 shipped checkout quote caching to "
                                "100% of traffic."
                            ),
                        },
                        {
                            "source_type": "incident",
                            "source_id": str(resolved_incidents[0].id),
                            "reference_id": "previous-checkout-regression",
                            "description": (
                                "A similar checkout regression three days "
                                "earlier was fixed by rolling back a flag."
                            ),
                        },
                    ]
                ),
                unsupported_reference_ids_json=json.dumps([]),
                grounding_status="verified",
                created_at=now - timedelta(minutes=20),
            )
        )

        db.add(
            IncidentComment(
                incident_id=primary.id,
                author_user_id=engineer.id,
                author_name=DEMO_NAME,
                body=(
                    "Error rate is still climbing. I am going to disable the "
                    "quote caching flag rather than roll back the whole "
                    "deploy."
                ),
                created_at=now - timedelta(minutes=12),
            )
        )
        db.add(
            IncidentComment(
                incident_id=primary.id,
                author_user_id=engineer.id,
                author_name=DEMO_NAME,
                body=(
                    "Flag disabled at 11:42 UTC, error rate is back under "
                    "1%. Leaving the incident open until the canary is clean."
                ),
                created_at=now - timedelta(minutes=4),
            )
        )

        for index, incident in enumerate(open_incidents[:3]):
            db.add(
                EngineerNotification(
                    incident_id=incident.id,
                    notification_type="review_required",
                    message=(
                        f"Review required: {incident.title} "
                        f"({incident.service_name})."
                    ),
                    status="pending",
                    created_at=now - timedelta(minutes=index * 6 + 2),
                )
            )

        db.add(
            PostIncidentReview(
                incident_id=resolved_incidents[0].id,
                content=(
                    "Summary: enabling checkout.new_pricing for all traffic "
                    "returned 500s on every checkout request.\n\n"
                    "Impact: 6 minutes of failed checkouts, roughly 240 "
                    "orders retried successfully afterwards.\n\n"
                    "Root cause: the pricing service returned a schema the "
                    "checkout client could not parse once the flag was on.\n\n"
                    "Follow-ups: add a contract test between checkout and "
                    "pricing, and ship flag changes through a 5% canary "
                    "before full rollout."
                ),
                model_name="gemini-2.5-flash",
                generated_by=DEMO_NAME,
                grounding_status="verified",
                created_at=now - timedelta(days=2) + timedelta(hours=4),
            )
        )

        for service, offset in (("checkout-api", 0), ("payment-api", 4)):
            db.add(
                OnCallSchedule(
                    service_name=service,
                    engineer_user_id=engineer.id,
                    engineer_name=DEMO_NAME,
                    starts_at=now + timedelta(hours=offset),
                    ends_at=now + timedelta(hours=offset + 12),
                    created_at=now,
                )
            )

        db.commit()

        print(
            json.dumps(
                {
                    "demo_email": DEMO_EMAIL,
                    "demo_password": DEMO_PASSWORD,
                    "open_incidents": len(open_incidents),
                    "resolved_incidents": len(resolved_incidents),
                }
            )
        )
    finally:
        db.close()


def cleanup() -> None:
    db = SessionLocal()

    try:
        incidents = list(
            db.scalars(select(Incident).where(Incident.source == "demo")).all()
        )
        incident_ids = [incident.id for incident in incidents]
        engineer = db.scalar(select(User).where(User.email == DEMO_EMAIL))

        if incident_ids:
            for model in (
                BriefingSnapshot,
                RemediationRecommendation,
                IncidentReview,
                IncidentComment,
                PostIncidentReview,
                EngineerNotification,
                IncidentChangeCorrelation,
                LLMGenerationLog,
            ):
                db.execute(delete(model).where(model.incident_id.in_(incident_ids)))

            db.execute(
                delete(FixMemoryReuse).where(
                    or_(
                        FixMemoryReuse.incident_id.in_(incident_ids),
                        FixMemoryReuse.source_incident_id.in_(incident_ids),
                    )
                )
            )
            db.execute(delete(Incident).where(Incident.id.in_(incident_ids)))

        db.execute(
            delete(ChangeEvent).where(ChangeEvent.reference_id.like("DEMO-%"))
        )

        if engineer is not None:
            db.execute(
                delete(OnCallSchedule).where(
                    OnCallSchedule.engineer_user_id == engineer.id
                )
            )
            db.execute(delete(User).where(User.id == engineer.id))

        db.commit()
        print("cleanup_demo_incidents=", len(incident_ids))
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
