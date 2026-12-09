import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from time import perf_counter
from uuid import UUID

from fastapi import (
    APIRouter,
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

from app.api_shared import (
    BRIEFING_RATE_LIMIT,
    LOGIN_RATE_LIMIT,
    REGISTER_RATE_LIMIT,
    _attach_assignee_name,
    _current_on_call_name,
    _ensure_incident_access,
    _parse_json_list,
    get_allowed_origins,
    refresh_incident_sla_status,
)

logger = logging.getLogger("app.routers.analytics")

router = APIRouter()


@router.get(
    "/analytics/incidents",
    response_model=IncidentAnalyticsResponse,
)
def get_incident_analytics(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> IncidentAnalyticsResponse:
    incidents = list(
        db.scalars(select(Incident)).all()
    )

    for incident in incidents:
        if incident.status == "resolved":
            incident.sla_status = "resolved"
            continue

        incident.sla_status = calculate_sla_status(
            sla_due_at=incident.sla_due_at,
            predicted_severity=(
                incident.predicted_severity or "medium"
            ),
        )

    db.commit()

    return IncidentAnalyticsResponse(
        **build_incident_analytics(incidents),
)


@router.get(
    "/analytics/resolutions",
    response_model=list[ResolutionHistoryItemResponse],
)
def list_resolution_history(
    limit: int = Query(default=10, ge=1, le=50),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> list[ResolutionHistoryItemResponse]:
    incidents = list(
        db.scalars(
            select(Incident)
            .where(
                Incident.status == "resolved",
                Incident.resolved_at.is_not(None),
            )
            .order_by(Incident.resolved_at.desc())
            .limit(limit)
        ).all()
    )

    return [
        ResolutionHistoryItemResponse(
            id=incident.id,
            title=incident.title,
            service_name=incident.service_name,
            resolved_by=incident.resolved_by,
            resolution_note=incident.resolution_note,
            resolved_at=incident.resolved_at,
            resolution_minutes=(
                round(
                    (
                        incident.resolved_at
                        - incident.created_at
                    ).total_seconds() / 60,
                    2,
                )
                if incident.created_at is not None
                and incident.resolved_at is not None
                else None
            ),
        )
        for incident in incidents
]


@router.get(
    "/incidents/sla/breached",
    response_model=list[IncidentResponse],
)
def list_sla_breaches(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> list[Incident]:
    incidents = list(
        db.scalars(
            select(Incident).where(
                Incident.status != "resolved",
                Incident.sla_due_at.is_not(None),
            )
        ).all()
    )

    for incident in incidents:
        incident.sla_status = calculate_sla_status(
            sla_due_at=incident.sla_due_at,
            predicted_severity=(
                incident.predicted_severity or "medium"
            ),
        )

    db.commit()

    return [
        incident
        for incident in incidents
        if incident.sla_status == "breached"
    ]


@router.get(
    "/analytics/sla-burn",
    response_model=SloBurnResponse,
)
def get_sla_burn_rate(
    window_hours: int = Query(default=24, ge=1, le=720),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> SloBurnResponse:
    try:
        budget_percent = float(
            os.getenv("SLO_BUDGET_PERCENT", "10")
        )
    except ValueError:
        budget_percent = 10.0

    budget_percent = min(max(budget_percent, 0.1), 100.0)
    budget_ratio = budget_percent / 100
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=window_hours)

    incidents = list(
        db.scalars(
            select(Incident).where(
                Incident.status != "resolved",
                Incident.created_at >= cutoff,
            )
        ).all()
    )

    per_service: dict[str, dict[str, int]] = {}

    for incident in incidents:
        service = incident.service_name
        counts = per_service.setdefault(
            service,
            {
                "open": 0,
                "breached": 0,
                "at_risk": 0,
                "on_track": 0,
            },
        )
        counts["open"] += 1
        status_value = calculate_sla_status(
            sla_due_at=incident.sla_due_at,
            predicted_severity=(
                incident.predicted_severity or "medium"
            ),
            now=now,
        )

        if status_value == "breached":
            counts["breached"] += 1
        elif status_value == "at_risk":
            counts["at_risk"] += 1
        else:
            counts["on_track"] += 1

    services = []

    for service_name in sorted(per_service):
        counts = per_service[service_name]
        breach_ratio = (
            counts["breached"] / counts["open"]
            if counts["open"]
            else 0.0
        )
        burn_rate = round(breach_ratio / budget_ratio, 2)

        if burn_rate >= 2:
            burn_status = "critical"
        elif burn_rate >= 1:
            burn_status = "warning"
        else:
            burn_status = "healthy"

        services.append(
            {
                "service_name": service_name,
                "open_incidents": counts["open"],
                "breached": counts["breached"],
                "at_risk": counts["at_risk"],
                "on_track": counts["on_track"],
                "breach_ratio": round(breach_ratio, 4),
                "burn_rate": burn_rate,
                "status": burn_status,
                "current_on_call": _current_on_call_name(
                    db,
                    service_name,
                    now=now,
                ),
            }
        )

    return SloBurnResponse(
        window_hours=window_hours,
        budget_percent=budget_percent,
        generated_at=now,
        services=services,
    )


@router.get(
    "/on-call",
    response_model=list[OnCallScheduleResponse],
)
def list_on_call_schedules(
    service_name: str | None = None,
    include_past: bool = False,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> list[OnCallSchedule]:
    statement = select(OnCallSchedule)

    if service_name:
        statement = statement.where(
            OnCallSchedule.service_name == service_name
        )

    if not include_past:
        statement = statement.where(
            OnCallSchedule.ends_at >= datetime.now(timezone.utc)
        )

    statement = statement.order_by(OnCallSchedule.starts_at.asc())

    return list(db.scalars(statement).all())


@router.post(
    "/on-call",
    response_model=OnCallScheduleResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_on_call_schedule(
    schedule_data: OnCallScheduleCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> OnCallSchedule:
    engineer = db.get(User, schedule_data.engineer_user_id)

    if engineer is None or engineer.role != "engineer":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="On-call owner must be an existing engineer.",
        )

    if schedule_data.ends_at <= schedule_data.starts_at:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The on-call window must end after it starts.",
        )

    schedule = OnCallSchedule(
        service_name=schedule_data.service_name.strip(),
        engineer_user_id=engineer.id,
        engineer_name=engineer.full_name,
        starts_at=schedule_data.starts_at,
        ends_at=schedule_data.ends_at,
    )
    db.add(schedule)
    db.commit()
    db.refresh(schedule)

    return schedule


@router.delete(
    "/on-call/{schedule_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_on_call_schedule(
    schedule_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> None:
    schedule = db.get(OnCallSchedule, schedule_id)

    if schedule is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="On-call schedule not found.",
        )

    db.delete(schedule)
    db.commit()
