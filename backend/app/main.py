import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from time import perf_counter
from uuid import UUID

from fastapi import (
    Depends,
    FastAPI,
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

async def lifespan(app: FastAPI):
    log_environment_validation()
    Base.metadata.create_all(bind=engine)

    from app import task_queue
    from app import notification_service  # noqa: F401 - registers job handlers

    with SessionLocal() as db:
        reclaimed = task_queue.reclaim_stale_jobs(db)
        if reclaimed:
            logger.info(
                "reclaimed %s background job(s) left running by a prior boot",
                reclaimed,
            )

    task_queue.start_background_worker()

    yield

    task_queue.stop_background_worker()


app = FastAPI(
    title="AI Incident Triage and Resolution Copilot API",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_allowed_origins(),
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

from app.routers.analytics import router as analytics_router
from app.routers.auth import router as auth_router
from app.routers.incidents import router as incidents_router
from app.routers.investigation import router as investigation_router
from app.routers.ml import router as ml_router
from app.routers.notifications import router as notifications_router
from app.routers.reviews import router as reviews_router
from app.routers.slack import router as slack_router

app.include_router(analytics_router)
app.include_router(auth_router)
app.include_router(incidents_router)
app.include_router(investigation_router)
app.include_router(ml_router)
app.include_router(notifications_router)
app.include_router(reviews_router)
app.include_router(slack_router)


