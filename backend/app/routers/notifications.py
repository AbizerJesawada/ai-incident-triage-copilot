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

logger = logging.getLogger("app.routers.notifications")

router = APIRouter()


@router.get(
    "/engineer-notifications",
    response_model=list[EngineerNotificationResponse],
)
def list_engineer_notifications(
    status_filter: str | None = Query(
        default=None,
        alias="status",
    ),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> list[EngineerNotification]:
    statement = select(EngineerNotification)

    if status_filter:
        statement = statement.where(
            EngineerNotification.status == status_filter
        )

    statement = statement.order_by(
        EngineerNotification.created_at.desc()
    ).limit(limit)

    return list(db.scalars(statement).all())


@router.patch(
    "/engineer-notifications/read-all",
)
def mark_all_engineer_notifications_as_read(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> dict[str, int]:
    notifications = list(
        db.scalars(
            select(EngineerNotification).where(
                EngineerNotification.status == "pending"
            )
        ).all()
    )
    now = datetime.now(timezone.utc)

    for notification in notifications:
        notification.status = "read"
        notification.read_at = now

    db.commit()

    return {"marked_read": len(notifications)}


@router.patch(
    "/engineer-notifications/{notification_id}/read",
    response_model=EngineerNotificationResponse,
)
def mark_engineer_notification_as_read(
    notification_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> EngineerNotification:
    notification = db.get(
        EngineerNotification,
        notification_id,
    )

    if notification is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notification not found.",
        )

    notification.status = "read"
    notification.read_at = datetime.now(timezone.utc)

    db.commit()
    db.refresh(notification)

    return notification
