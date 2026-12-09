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

logger = logging.getLogger("app.routers.ml")

router = APIRouter()


@router.post(
    "/change-events",
    response_model=ChangeEventResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_change_event(
    event_data: ChangeEventCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> ChangeEvent:
    event = ChangeEvent(
        **event_data.model_dump(exclude_none=True),
    )

    db.add(event)
    db.commit()
    db.refresh(event)

    return event


@router.get(
    "/change-events",
    response_model=list[ChangeEventResponse],
)
def list_change_events(
    service_name: str | None = None,
    event_type: str | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> list[ChangeEvent]:
    statement = select(ChangeEvent)

    if service_name:
        statement = statement.where(
            ChangeEvent.service_name == service_name,
        )

    if event_type:
        statement = statement.where(
            ChangeEvent.event_type == event_type,
        )

    statement = statement.order_by(
        ChangeEvent.occurred_at.desc(),
    ).limit(limit)

    return list(db.scalars(statement).all())


@router.post(
    "/ml/classify-incident",
    response_model=IncidentClassificationResponse,
)
def classify_incident(
    incident_data: IncidentClassificationRequest,
    current_user: User = Depends(get_current_user),
) -> dict[str, object]:
    return predict_incident(
        title=incident_data.title,
        description=incident_data.description,
        service_name=incident_data.service_name,
    )


@router.get("/ml/model-metadata")
def get_incident_classifier_metadata(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    try:
        metadata = get_model_metadata()
    except FileNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(error),
        ) from error

    metadata["registry"] = active_model_info(db)
    return metadata


@router.post(
    "/ml/route-incident",
    response_model=IncidentRoutingResponse,
)
def route_new_incident(
    incident_data: IncidentClassificationRequest,
    current_user: User = Depends(get_current_user),
) -> dict[str, object]:
    prediction = predict_incident(
        title=incident_data.title,
        description=incident_data.description,
        service_name=incident_data.service_name,
    )

    routing = route_incident(
        predicted_severity=str(
            prediction["predicted_severity"],
        ),
        category_confidence=float(
            prediction["category_confidence"],
        ),
        severity_confidence=float(
            prediction["severity_confidence"],
        ),
    )

    return {
        **prediction,
        **routing,
    }


@router.get(
    "/llm-generation-summary",
    response_model=LLMGenerationSummaryResponse,
)
def get_llm_generation_summary(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> dict[str, object]:
    total_calls = db.scalar(
        select(func.count()).select_from(LLMGenerationLog)
    ) or 0

    successful_calls = db.scalar(
        select(func.count())
        .select_from(LLMGenerationLog)
        .where(LLMGenerationLog.status == "success")
    ) or 0

    failed_calls = db.scalar(
        select(func.count())
        .select_from(LLMGenerationLog)
        .where(LLMGenerationLog.status == "error")
    ) or 0

    verified_briefings = db.scalar(
        select(func.count())
        .select_from(LLMGenerationLog)
        .where(LLMGenerationLog.grounding_status == "verified")
    ) or 0

    average_latency_ms = db.scalar(
        select(func.avg(LLMGenerationLog.latency_ms))
    )

    total_prompt_tokens = db.scalar(
        select(
            func.coalesce(
                func.sum(LLMGenerationLog.prompt_token_count),
                0,
            )
        )
    ) or 0

    total_response_tokens = db.scalar(
        select(
            func.coalesce(
                func.sum(LLMGenerationLog.response_token_count),
                0,
            )
        )
    ) or 0

    return {
        "total_calls": total_calls,
        "successful_calls": successful_calls,
        "failed_calls": failed_calls,
        "verified_briefings": verified_briefings,
        "average_latency_ms": (
            round(float(average_latency_ms), 2)
            if average_latency_ms is not None
            else None
        ),
        "total_prompt_tokens": int(total_prompt_tokens),
        "total_response_tokens": int(total_response_tokens),
    }


@router.get(
    "/llm-operations/summary",
    response_model=LLMOperationsSummaryResponse,
)
def get_llm_operations_summary(
    hours: int = Query(default=168, ge=1, le=2160),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> dict[str, object]:
    """Per-model and per-surface LLM statistics over a trailing window."""

    return summarize_generation_logs(db=db, hours=hours)
