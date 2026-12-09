"""Shared helpers and constants used by main.py and the routers.

Extracted from main.py verbatim so the route bodies keep working
unchanged after the router split.
"""

import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from time import perf_counter
from uuid import UUID

from fastapi import (
    Depends,
    HTTPException,
    Query,
    Request,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.correlation_service import (
    build_root_cause_hypothesis,
    refresh_incident_change_correlations,
)
from app.config import (
    build_readiness_report,
    log_environment_validation,
)
from app.database import Base, SessionLocal, engine, get_db

logger = logging.getLogger("app.main")
from app.escalation_router import route_incident
from app.fix_memory_service import (
    build_fix_memory,
    build_fix_memory_insights,
)
from app.llm_service import (
    FALLBACK_MODEL_NAME,
    build_fallback_briefing,
    build_fallback_post_incident_review,
    generate_incident_briefing,
    generate_post_incident_review,
    validate_briefing_evidence,
)
from app.ml_classifier import get_model_metadata, predict_incident
from app.model_registry import active_model_info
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
from app.llm_observability import summarize_generation_logs
from app.notification_service import (
    create_review_notification_if_needed,
)
from app.rate_limit import rate_limit
from app.remediation_service import (
    generate_remediation_recommendations,
)
from app.semantic_search_service import (
    find_semantic_similar_incidents,
    semantic_search_status,
    store_incident_embeddings,
)
from app.schemas import (
    BriefingSnapshotResponse,
    ChangeEventCreate,
    ChangeEventResponse,
    DuplicateCandidateResponse,
    EngineerNotificationResponse,
    EngineerOptionResponse,
    FeedbackTrainingExample,
    FixMemoryInsightsResponse,
    FixMemoryResponse,
    FixMemoryReuseCreate,
    FixMemoryReuseResponse,
    IncidentAssigneeUpdate,
    IncidentBriefingResponse,
    IncidentChangeCorrelationResponse,
    IncidentClassificationRequest,
    IncidentClassificationResponse,
    IncidentCommentCreate,
    IncidentCommentResponse,
    IncidentCorrelationTimelineItem,
    IncidentCreate,
    IncidentMergeRequest,
    IncidentResponse,
    IncidentResolutionCreate,
    IncidentReviewCreate,
    IncidentReviewResponse,
    IncidentRoutingResponse,
    IncidentUpdate,
    LLMGenerationLogResponse,
    LLMGenerationSummaryResponse,
    LLMOperationsSummaryResponse,
    OnCallScheduleCreate,
    OnCallScheduleResponse,
    PaginatedIncidentsResponse,
    PostIncidentReviewResponse,
    RemediationRecommendationResponse,
    RemediationRecommendationReview,
    RootCauseHypothesisResponse,
    SimilarIncidentResponse,
    SloBurnResponse,
    AccessTokenResponse,
    CurrentUserResponse,
    UserLoginRequest,
    UserRegistrationCreate,
    IncidentAnalyticsResponse,
    ResolutionHistoryItemResponse,
)
from app.services import find_related_change_events
from app.similar_incident_service import find_similar_incidents
from app.sla_service import (
    calculate_sla_due_at,
    calculate_sla_status,
)
from app.slack_event_service import (
    acknowledge_eyes_reaction,
    is_valid_slack_request,
)
from app.triage_service import triage_incident
from app.auth_dependencies import (
    get_current_user,
    require_engineer,
)
from app.auth_service import (
    create_access_token,
    hash_password,
    verify_password,
)
from app.analytics_service import build_incident_analytics

DEFAULT_ALLOWED_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "https://incident-copilot-frontend.onrender.com",
]
LOGIN_RATE_LIMIT = rate_limit(
    "auth-login",
    "RATE_LIMIT_AUTH_PER_MINUTE",
    default_limit=20,
)
REGISTER_RATE_LIMIT = rate_limit(
    "auth-register",
    "RATE_LIMIT_AUTH_PER_MINUTE",
    default_limit=20,
)
BRIEFING_RATE_LIMIT = rate_limit(
    "briefing",
    "RATE_LIMIT_BRIEFING_PER_MINUTE",
    default_limit=10,
)
def get_allowed_origins() -> list[str]:
    configured_origins = os.getenv("FRONTEND_ORIGINS", "")

    if not configured_origins.strip():
        return DEFAULT_ALLOWED_ORIGINS

    return [
        origin.strip()
        for origin in configured_origins.split(",")
        if origin.strip()
    ]
def _ensure_incident_access(
    incident: Incident,
    current_user: User,
) -> None:
    if (
        current_user.role != "engineer"
        and incident.reported_by_user_id != current_user.id
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to this incident.",
        )
def _attach_assignee_name(
    db: Session,
    incident: Incident,
) -> Incident:
    incident.assigned_to_name = None

    if incident.assigned_to_user_id is not None:
        assignee = db.get(User, incident.assigned_to_user_id)
        incident.assigned_to_name = (
            assignee.full_name if assignee is not None else None
        )

    return incident
def _current_on_call_name(
    db: Session,
    service_name: str,
    now: datetime | None = None,
) -> str | None:
    moment = now or datetime.now(timezone.utc)
    schedule = db.scalar(
        select(OnCallSchedule)
        .where(
            OnCallSchedule.service_name == service_name,
            OnCallSchedule.starts_at <= moment,
            OnCallSchedule.ends_at > moment,
        )
        .order_by(OnCallSchedule.starts_at.desc())
        .limit(1)
    )

    return schedule.engineer_name if schedule is not None else None


@asynccontextmanager
def refresh_incident_sla_status(incident: Incident) -> str:
    if incident.status == "resolved":
        incident.sla_status = "resolved"
        return incident.sla_status

    incident.sla_status = calculate_sla_status(
        sla_due_at=incident.sla_due_at,
        predicted_severity=(
            incident.predicted_severity or "medium"
        ),
    )

    return incident.sla_status
def _parse_json_list(raw_value: str) -> list:
    try:
        value = json.loads(raw_value)
    except (TypeError, ValueError):
        return []

    return value if isinstance(value, list) else []
