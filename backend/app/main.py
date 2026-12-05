import json
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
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
from app.database import Base, engine, get_db
from app.escalation_router import route_incident
from app.fix_memory_service import (
    build_fix_memory,
    build_fix_memory_insights,
)
from app.llm_service import (
    generate_incident_briefing,
    validate_briefing_evidence,
)
from app.ml_classifier import get_model_metadata, predict_incident
from app.models import (
    BriefingSnapshot,
    ChangeEvent,
    EngineerNotification,
    FixMemoryReuse,
    Incident,
    IncidentChangeCorrelation,
    IncidentReview,
    LLMGenerationLog,
    RemediationRecommendation,
    User,
)
from app.notification_service import (
    create_review_notification_if_needed,
)
from app.rate_limit import rate_limit
from app.remediation_service import (
    generate_remediation_recommendations,
)
from app.schemas import (
    BriefingSnapshotResponse,
    ChangeEventCreate,
    ChangeEventResponse,
    EngineerNotificationResponse,
    FeedbackTrainingExample,
    FixMemoryInsightsResponse,
    FixMemoryResponse,
    FixMemoryReuseCreate,
    FixMemoryReuseResponse,
    IncidentBriefingResponse,
    IncidentChangeCorrelationResponse,
    IncidentClassificationRequest,
    IncidentClassificationResponse,
    IncidentCorrelationTimelineItem,
    IncidentCreate,
    IncidentResponse,
    IncidentResolutionCreate,
    IncidentReviewCreate,
    IncidentReviewResponse,
    IncidentRoutingResponse,
    IncidentUpdate,
    LLMGenerationLogResponse,
    LLMGenerationSummaryResponse,
    PaginatedIncidentsResponse,
    RemediationRecommendationResponse,
    RemediationRecommendationReview,
    RootCauseHypothesisResponse,
    SimilarIncidentResponse,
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


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    yield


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


@app.post(
    "/auth/register",
    response_model=CurrentUserResponse,
    status_code=status.HTTP_201_CREATED,
)
def register_user(
    user_data: UserRegistrationCreate,
    db: Session = Depends(get_db),
    _rate_limit: None = Depends(REGISTER_RATE_LIMIT),
) -> User:
    email = user_data.email.strip().lower()
    full_name = user_data.full_name.strip()

    if "@" not in email or len(email) > 255:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Enter a valid email address.",
        )

    if len(full_name) < 2:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Full name must contain at least 2 characters.",
        )

    if len(user_data.password) < 8:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Password must contain at least 8 characters.",
        )

    existing_user = db.scalar(
        select(User).where(User.email == email),
    )

    if existing_user is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    user = User(
        email=email,
        full_name=full_name,
        password_hash=hash_password(user_data.password),
        role="user",
    )

    db.add(user)

    try:
        db.commit()
    except IntegrityError:
        # The pre-check above is not atomic. A concurrent registration can
        # win the unique-email race, which must be a clean 409, not a 500.
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        ) from None

    db.refresh(user)

    return user


@app.post(
    "/auth/login",
    response_model=AccessTokenResponse,
)
def login_user(
    login_data: UserLoginRequest,
    db: Session = Depends(get_db),
    _rate_limit: None = Depends(LOGIN_RATE_LIMIT),
) -> AccessTokenResponse:
    email = login_data.email.strip().lower()

    user = db.scalar(
        select(User).where(User.email == email),
    )

    if user is None or not verify_password(
        login_data.password,
        user.password_hash,
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password.",
        )

    return AccessTokenResponse(
        access_token=create_access_token(
            user_id=user.id,
            role=user.role,
        ),
        token_type="bearer",
        user_id=user.id,
        full_name=user.full_name,
        role=user.role,
    )


@app.get(
    "/auth/me",
    response_model=CurrentUserResponse,
)
def get_my_account(
    current_user: User = Depends(get_current_user),
) -> User:
    return current_user


@app.get("/health")
def health_check(
    db: Session = Depends(get_db),
) -> dict[str, str]:
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database is unavailable.",
        ) from error

    return {
        "status": "ok",
        "service": "ai-incident-triage-copilot-backend",
        "database": "ok",
    }

@app.get("/dashboard", include_in_schema=False)
def dashboard() -> RedirectResponse:
    return RedirectResponse(
        url=os.getenv(
            "FRONTEND_URL",
            "http://localhost:5173",
        ),
        status_code=status.HTTP_307_TEMPORARY_REDIRECT,
    )


@app.post(
    "/incidents",
    response_model=IncidentResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_incident(
    incident_data: IncidentCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Incident:
    try:
        triage = triage_incident(
            title=incident_data.title,
            description=incident_data.description,
            service_name=incident_data.service_name,
        )
    except FileNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(error),
        ) from error

    predicted_severity = str(triage["predicted_severity"])
    triaged_at = triage["triaged_at"]

    incident = Incident(
        **incident_data.model_dump(),
        reported_by_user_id=current_user.id,
        predicted_category=str(triage["predicted_category"]),
        predicted_severity=predicted_severity,
        category_confidence=float(
            triage["category_confidence"],
        ),
        severity_confidence=float(
            triage["severity_confidence"],
        ),
        triage_route=str(triage["route"]),
        model_tier=str(triage["model_tier"]),
        human_review_required=bool(
            triage["human_review_required"],
        ),
        triage_reason=str(triage["reason"]),
        triaged_at=triaged_at,
        sla_due_at=calculate_sla_due_at(
            predicted_severity=predicted_severity,
            started_at=triaged_at,
        ),
        sla_status="on_track",
    )

    db.add(incident)
    db.flush()

    create_review_notification_if_needed(
        db=db,
        incident=incident,
    )

    refresh_incident_change_correlations(
        db=db,
        incident=incident,
    )

    db.commit()
    db.refresh(incident)

    return incident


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


@app.get(
    "/incidents",
    response_model=list[IncidentResponse],
)
def list_incidents(
    severity: str | None = None,
    status_filter: str | None = Query(
        default=None,
        alias="status",
    ),
    service_name: str | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[Incident]:
    statement = select(Incident)

    if current_user.role != "engineer":
        statement = statement.where(
            Incident.reported_by_user_id == current_user.id,
        )

    if severity:
        statement = statement.where(Incident.severity == severity)

    if status_filter:
        statement = statement.where(Incident.status == status_filter)

    if service_name:
        statement = statement.where(
            Incident.service_name == service_name,
        )

    statement = statement.order_by(
        Incident.created_at.desc(),
    ).limit(limit)

    incidents = list(db.scalars(statement).all())

    for incident in incidents:
        refresh_incident_sla_status(incident)

    db.commit()

    return incidents


@app.get(
    "/incidents/page",
    response_model=PaginatedIncidentsResponse,
)
def list_incidents_page(
    search: str | None = None,
    severity: str | None = None,
    status_filter: str | None = Query(
        default=None,
        alias="status",
    ),
    service_name: str | None = None,
    sla_status: str | None = None,
    limit: int = Query(default=8, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=100000),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, object]:
    scope_filters = []

    if current_user.role != "engineer":
        scope_filters.append(
            Incident.reported_by_user_id == current_user.id,
        )

    filters = list(scope_filters)

    if severity:
        filters.append(Incident.severity == severity)

    if status_filter:
        filters.append(Incident.status == status_filter)

    if service_name:
        filters.append(Incident.service_name == service_name)

    normalized_search = (search or "").strip().lower()

    if normalized_search:
        filters.append(
            or_(
                func.lower(Incident.title).contains(
                    normalized_search,
                    autoescape=True,
                ),
                func.lower(Incident.description).contains(
                    normalized_search,
                    autoescape=True,
                ),
                func.lower(Incident.service_name).contains(
                    normalized_search,
                    autoescape=True,
                ),
            )
        )

    services = list(
        db.scalars(
            select(Incident.service_name)
            .where(*scope_filters)
            .distinct()
            .order_by(Incident.service_name)
        ).all()
    )

    if sla_status:
        # SLA status depends on the current time and the severity-specific
        # window, so it is evaluated in Python rather than duplicated as
        # database-specific interval arithmetic.
        candidates = list(
            db.scalars(
                select(Incident)
                .where(*filters)
                .order_by(Incident.created_at.desc())
            ).all()
        )

        for incident in candidates:
            refresh_incident_sla_status(incident)

        matching = [
            incident
            for incident in candidates
            if incident.sla_status == sla_status
        ]
        total = len(matching)
        items = matching[offset:offset + limit]
    else:
        total = db.scalar(
            select(func.count())
            .select_from(Incident)
            .where(*filters)
        ) or 0
        items = list(
            db.scalars(
                select(Incident)
                .where(*filters)
                .order_by(Incident.created_at.desc())
                .offset(offset)
                .limit(limit)
            ).all()
        )

        for incident in items:
            refresh_incident_sla_status(incident)

    db.commit()

    return {
        "items": items,
        "total": total,
        "limit": limit,
        "offset": offset,
        "services": services,
    }

@app.get(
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

@app.get(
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

@app.get(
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


@app.post(
    "/incidents/{incident_id}/resolve",
    response_model=IncidentResponse,
)
def resolve_incident(
    incident_id: UUID,
    resolution_data: IncidentResolutionCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> Incident:
    incident = db.get(Incident, incident_id)

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found.",
        )

    if incident.status == "resolved":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Incident is already resolved.",
        )

    resolution_note = resolution_data.resolution_note.strip()

    if len(resolution_note) < 10:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Resolution note must contain at least 10 characters.",
        )

    incident.status = "resolved"
    incident.resolved_by = current_user.full_name
    incident.resolution_note = resolution_note
    incident.resolved_at = datetime.now(timezone.utc)
    incident.sla_status = "resolved"

    db.commit()
    db.refresh(incident)

    return incident


@app.get(
    "/incidents/{incident_id}/similar",
    response_model=list[SimilarIncidentResponse],
)
def list_similar_incidents(
    incident_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> list[SimilarIncidentResponse]:
    incident = db.get(Incident, incident_id)

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found.",
        )

    candidates = list(
        db.scalars(
            select(Incident)
            .where(Incident.id != incident.id)
            .order_by(Incident.created_at.desc())
            .limit(500)
        ).all()
    )

    matches = find_similar_incidents(
        target_title=incident.title,
        target_description=incident.description,
        candidate_incidents=candidates,
    )

    return [
        SimilarIncidentResponse(
            id=match.id,
            title=match.title,
            service_name=match.service_name,
            status=match.status,
            predicted_category=match.predicted_category,
            predicted_severity=match.predicted_severity,
            similarity_score=round(score, 4),
            created_at=match.created_at,
        )
        for match, score in matches
]


@app.get(
    "/incidents/{incident_id}/fix-memory",
    response_model=FixMemoryResponse,
)
def get_incident_fix_memory(
    incident_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> FixMemoryResponse:
    incident = db.get(Incident, incident_id)

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found.",
        )

    resolved_incidents = list(
        db.scalars(
            select(Incident)
            .where(
                Incident.status == "resolved",
                Incident.id != incident_id,
                Incident.resolution_note.is_not(None),
            )
            .order_by(Incident.resolved_at.desc())
            .limit(500)
        ).all()
    )

    reuse_rows = list(
        db.scalars(
            select(FixMemoryReuse).where(
                FixMemoryReuse.incident_id == incident_id,
            )
        ).all()
    )

    memory = build_fix_memory(
        incident=incident,
        resolved_incidents=resolved_incidents,
    )

    return FixMemoryResponse(
        incident_id=incident.id,
        **memory,
        reuse_count=len(reuse_rows),
        previously_reused=bool(reuse_rows),
    )


@app.post(
    "/incidents/{incident_id}/fix-memory/reuse",
    response_model=FixMemoryReuseResponse,
)
def record_fix_memory_reuse(
    incident_id: UUID,
    reuse_data: FixMemoryReuseCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> FixMemoryReuseResponse:
    incident = db.get(Incident, incident_id)

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found.",
        )

    source_incident = db.get(
        Incident,
        reuse_data.source_incident_id,
    )

    if source_incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Source incident not found.",
        )

    if source_incident.id == incident.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="An incident cannot reuse its own resolution.",
        )

    if (
        source_incident.status != "resolved"
        or not (source_incident.resolution_note or "").strip()
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "The source incident must be resolved with a saved "
                "resolution note."
            ),
        )

    reuse = db.scalar(
        select(FixMemoryReuse).where(
            FixMemoryReuse.incident_id == incident_id,
            FixMemoryReuse.source_incident_id
            == reuse_data.source_incident_id,
        )
    )

    if reuse is None:
        reuse = FixMemoryReuse(
            incident_id=incident_id,
            source_incident_id=reuse_data.source_incident_id,
            engineer_name=current_user.full_name,
        )
        db.add(reuse)

        try:
            db.commit()
            db.refresh(reuse)
        except IntegrityError:
            # A concurrent request may have inserted the same pair after our
            # lookup. The unique constraint keeps the metric accurate, so
            # treat the race as an idempotent success.
            db.rollback()
            reuse = db.scalar(
                select(FixMemoryReuse).where(
                    FixMemoryReuse.incident_id == incident_id,
                    FixMemoryReuse.source_incident_id
                    == reuse_data.source_incident_id,
                )
            )

            if reuse is None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Could not record the fix reuse.",
                ) from None

    reuse_count = (
        db.scalar(
            select(func.count())
            .select_from(FixMemoryReuse)
            .where(FixMemoryReuse.incident_id == incident_id)
        )
        or 0
    )

    return FixMemoryReuseResponse(
        incident_id=incident_id,
        source_incident_id=reuse_data.source_incident_id,
        engineer_name=reuse.engineer_name,
        reused_at=reuse.reused_at,
        reuse_count=int(reuse_count),
    )


@app.get(
    "/fix-memory/insights",
    response_model=FixMemoryInsightsResponse,
)
def get_fix_memory_insights(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> FixMemoryInsightsResponse:
    resolved_incidents = list(
        db.scalars(
            select(Incident).where(
                Incident.status == "resolved",
            )
        ).all()
    )

    reuses = list(db.scalars(select(FixMemoryReuse)).all())

    return FixMemoryInsightsResponse(
        **build_fix_memory_insights(
            resolved_incidents=resolved_incidents,
            reuses=reuses,
        ),
    )


@app.get(
    "/incidents/{incident_id}",
    response_model=IncidentResponse,
)
def get_incident(
    incident_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Incident:
    incident = db.get(Incident, incident_id)

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found.",
        )

    if (
        current_user.role != "engineer"
        and incident.reported_by_user_id != current_user.id
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to this incident.",
        )

    return incident


@app.patch(
    "/incidents/{incident_id}",
    response_model=IncidentResponse,
)
def update_incident(
    incident_id: UUID,
    incident_data: IncidentUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> Incident:
    incident = db.get(Incident, incident_id)

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found.",
        )

    if incident_data.status == "resolved":
        # Resolving through this generic endpoint would skip the required
        # resolution note, resolver, and timestamp, leaving analytics and Fix
        # Memory with a resolved incident that has no record of how it was fixed.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Use POST /incidents/{incident_id}/resolve to resolve an "
                "incident with a saved resolution note."
            ),
        )

    for field_name, value in incident_data.model_dump(
        exclude_unset=True,
    ).items():
        setattr(incident, field_name, value)

    db.commit()
    db.refresh(incident)

    return incident


@app.post(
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


@app.get(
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


@app.get(
    "/incidents/{incident_id}/related-change-events",
    response_model=list[ChangeEventResponse],
)
def get_related_change_events(
    incident_id: UUID,
    window_minutes: int = Query(default=30, ge=1, le=240),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> list[ChangeEvent]:
    incident, events = find_related_change_events(
        db=db,
        incident_id=incident_id,
        window_minutes=window_minutes,
    )

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found.",
        )

    return events


@app.post(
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


@app.get("/ml/model-metadata")
def get_incident_classifier_metadata(
    current_user: User = Depends(get_current_user),
) -> dict:
    try:
        return get_model_metadata()
    except FileNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(error),
        ) from error


@app.post(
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


@app.post(
    "/incidents/{incident_id}/triage",
    response_model=IncidentResponse,
)
def retriage_incident(
    incident_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> Incident:
    incident = db.get(Incident, incident_id)

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found.",
        )

    try:
        triage = triage_incident(
            title=incident.title,
            description=incident.description,
            service_name=incident.service_name,
        )
    except FileNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(error),
        ) from error

    predicted_severity = str(triage["predicted_severity"])
    triaged_at = triage["triaged_at"]

    incident.predicted_category = str(
        triage["predicted_category"],
    )
    incident.predicted_severity = predicted_severity
    incident.category_confidence = float(
        triage["category_confidence"],
    )
    incident.severity_confidence = float(
        triage["severity_confidence"],
    )
    incident.triage_route = str(triage["route"])
    incident.model_tier = str(triage["model_tier"])
    incident.human_review_required = bool(
        triage["human_review_required"],
    )
    incident.triage_reason = str(triage["reason"])
    incident.triaged_at = triaged_at
    incident.sla_due_at = calculate_sla_due_at(
        predicted_severity=predicted_severity,
        started_at=triaged_at,
    )
    incident.sla_status = "on_track"

    db.commit()
    db.refresh(incident)

    refresh_incident_change_correlations(
        db=db,
        incident=incident,
    )

    create_review_notification_if_needed(
        db=db,
        incident=incident,
    )

    db.commit()
    db.refresh(incident)

    return incident


@app.post(
    "/incidents/{incident_id}/reviews",
    response_model=IncidentReviewResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_incident_review(
    incident_id: UUID,
    review_data: IncidentReviewCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> IncidentReview:
    incident = db.get(Incident, incident_id)

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found.",
        )

    review = IncidentReview(
        incident_id=incident_id,
        **review_data.model_dump(exclude={"reviewer_name"}),
        reviewer_name=current_user.full_name,
    )

    db.add(review)
    db.flush()

    # Submitting a review is itself the human acknowledgement. Reusing the
    # creation-time alert helper here would page the team again whenever an
    # earlier notification had already been read.
    pending_notifications = list(
        db.scalars(
            select(EngineerNotification).where(
                EngineerNotification.incident_id == incident_id,
                EngineerNotification.notification_type
                == "human_review_required",
                EngineerNotification.status == "pending",
            )
        ).all()
    )

    reviewed_at = datetime.now(timezone.utc)

    for notification in pending_notifications:
        notification.status = "read"
        notification.read_at = reviewed_at

    # A completed review is the human acknowledgement. Only a decision that
    # explicitly asks for more work keeps the incident in the review queue.
    if review_data.decision != "needs_investigation":
        incident.human_review_required = False

    db.commit()
    db.refresh(review)

    return review


@app.get(
    "/incidents/{incident_id}/reviews",
    response_model=list[IncidentReviewResponse],
)
def list_incident_reviews(
    incident_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> list[IncidentReview]:
    incident = db.get(Incident, incident_id)

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found.",
        )

    statement = (
        select(IncidentReview)
        .where(IncidentReview.incident_id == incident_id)
        .order_by(IncidentReview.created_at.desc())
    )

    return list(db.scalars(statement).all())


@app.get(
    "/review-queue",
    response_model=list[IncidentResponse],
)
def list_review_queue(
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> list[Incident]:
    statement = (
        select(Incident)
        .where(Incident.human_review_required.is_(True))
        .where(Incident.status != "resolved")
        .order_by(Incident.created_at.desc())
        .limit(limit)
    )

    return list(db.scalars(statement).all())

@app.get(
    "/ml/feedback-training-examples",
    response_model=list[FeedbackTrainingExample],
)
def list_feedback_training_examples(
    limit: int = Query(default=200, ge=1, le=1000),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> list[dict[str, object]]:
    statement = (
        select(IncidentReview, Incident)
        .join(
            Incident,
            IncidentReview.incident_id == Incident.id,
        )
        .where(IncidentReview.actual_category.is_not(None))
        .where(IncidentReview.actual_severity.is_not(None))
        .order_by(IncidentReview.created_at.desc())
        .limit(limit)
    )

    rows = db.execute(statement).all()

    return [
        {
            "incident_id": incident.id,
            "review_id": review.id,
            "title": incident.title,
            "description": incident.description,
            "service_name": incident.service_name,
            "category": review.actual_category,
            "severity": review.actual_severity,
            "reviewer_name": review.reviewer_name,
            "reviewed_at": review.created_at,
        }
        for review, incident in rows
    ]

@app.post(
    "/incidents/{incident_id}/correlations/refresh",
    response_model=list[IncidentChangeCorrelationResponse],
)
def refresh_incident_correlations(
    incident_id: UUID,
    window_minutes: int = Query(default=30, ge=1, le=240),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> list[IncidentChangeCorrelation]:
    incident = db.get(Incident, incident_id)

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found.",
        )

    correlations = refresh_incident_change_correlations(
        db=db,
        incident=incident,
        window_minutes=window_minutes,
    )

    db.commit()

    return correlations

@app.get(
    "/incidents/{incident_id}/correlations",
    response_model=list[IncidentChangeCorrelationResponse],
)
def list_incident_correlations(
    incident_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> list[IncidentChangeCorrelation]:
    incident = db.get(Incident, incident_id)

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found.",
        )

    statement = (
        select(IncidentChangeCorrelation)
        .where(
            IncidentChangeCorrelation.incident_id == incident_id
        )
        .order_by(
            IncidentChangeCorrelation.correlation_score.desc()
        )
    )

    return list(db.scalars(statement).all())

@app.get(
    "/incidents/{incident_id}/correlation-timeline",
    response_model=list[IncidentCorrelationTimelineItem],
)
def get_incident_correlation_timeline(
    incident_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> list[dict[str, object]]:
    incident = db.get(Incident, incident_id)

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found.",
        )

    statement = (
        select(IncidentChangeCorrelation, ChangeEvent)
        .join(
            ChangeEvent,
            IncidentChangeCorrelation.change_event_id
            == ChangeEvent.id,
        )
        .where(
            IncidentChangeCorrelation.incident_id == incident_id
        )
        .order_by(
            IncidentChangeCorrelation.correlation_score.desc(),
            ChangeEvent.occurred_at.desc(),
        )
    )

    rows = db.execute(statement).all()

    return [
        {
            "correlation_id": correlation.id,
            "change_event_id": change_event.id,
            "event_type": change_event.event_type,
            "reference_id": change_event.reference_id,
            "description": change_event.description,
            "occurred_at": change_event.occurred_at,
            "time_difference_minutes": (
                correlation.time_difference_minutes
            ),
            "correlation_score": correlation.correlation_score,
            "correlation_reason": correlation.correlation_reason,
        }
        for correlation, change_event in rows
    ]

@app.get(
    "/incidents/{incident_id}/root-cause-hypothesis",
    response_model=RootCauseHypothesisResponse,
)
def get_root_cause_hypothesis(
    incident_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> dict[str, object]:
    incident = db.get(Incident, incident_id)

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found.",
        )

    statement = (
        select(IncidentChangeCorrelation)
        .where(
            IncidentChangeCorrelation.incident_id == incident_id
        )
        .order_by(
            IncidentChangeCorrelation.correlation_score.desc()
        )
    )

    correlations = list(db.scalars(statement).all())

    change_event_ids = [
        correlation.change_event_id
        for correlation in correlations
    ]

    change_events_by_id = {}

    if change_event_ids:
        change_events = db.scalars(
            select(ChangeEvent).where(
                ChangeEvent.id.in_(change_event_ids)
            )
        ).all()

        change_events_by_id = {
            change_event.id: change_event
            for change_event in change_events
        }

    root_cause_correlations = [
        correlation
        for correlation in correlations
        if (
            (change_event := change_events_by_id.get(
                correlation.change_event_id,
            ))
            is not None
            and change_event.occurred_at <= incident.created_at
        )
    ]

    hypothesis = build_root_cause_hypothesis(
        incident=incident,
        correlations=root_cause_correlations,
        change_events_by_id=change_events_by_id,
    )

    strongest_score = (
        max(
            root_cause_correlations,
            key=lambda correlation: correlation.correlation_score,
        ).correlation_score
        if root_cause_correlations
        else None
    )

    return {
        "incident_id": incident.id,
        "hypothesis": hypothesis,
        "strongest_correlation_score": strongest_score,
    }

@app.post(
    "/incidents/{incident_id}/recommendations/generate",
    response_model=list[RemediationRecommendationResponse],
)
def generate_incident_recommendations(
    incident_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> list[RemediationRecommendation]:
    incident = db.get(Incident, incident_id)

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found.",
        )

    correlations = list(
        db.scalars(
            select(IncidentChangeCorrelation).where(
                IncidentChangeCorrelation.incident_id
                == incident_id
            )
        ).all()
    )

    change_event_ids = [
        correlation.change_event_id
        for correlation in correlations
    ]

    change_events_by_id = {}

    if change_event_ids:
        change_events = db.scalars(
            select(ChangeEvent).where(
                ChangeEvent.id.in_(change_event_ids)
            )
        ).all()

        change_events_by_id = {
            change_event.id: change_event
            for change_event in change_events
        }

    recommendation_data = (
        generate_remediation_recommendations(
            incident=incident,
            correlations=correlations,
            change_events_by_id=change_events_by_id,
        )
    )

    source_ids = [
        item["source_id"]
        for item in recommendation_data
        if item["source_id"] is not None
    ]

    existing_source_ids = set()

    if source_ids:
        existing_source_ids = set(
            db.scalars(
                select(RemediationRecommendation.source_id).where(
                    RemediationRecommendation.incident_id
                    == incident_id,
                    RemediationRecommendation.source_id.in_(
                        source_ids
                    ),
                )
            ).all()
        )

    new_recommendations = []

    for item in recommendation_data:
        if item["source_id"] in existing_source_ids:
            continue

        recommendation = RemediationRecommendation(
            incident_id=incident_id,
            recommendation=str(item["recommendation"]),
            evidence=str(item["evidence"]),
            source_type=str(item["source_type"]),
            source_id=item["source_id"],
        )

        db.add(recommendation)
        new_recommendations.append(recommendation)

    db.commit()

    for recommendation in new_recommendations:
        db.refresh(recommendation)

    return new_recommendations

@app.get(
    "/incidents/{incident_id}/recommendations",
    response_model=list[RemediationRecommendationResponse],
)
def list_incident_recommendations(
    incident_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> list[RemediationRecommendation]:
    incident = db.get(Incident, incident_id)

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found.",
        )

    statement = (
        select(RemediationRecommendation)
        .where(
            RemediationRecommendation.incident_id == incident_id
        )
        .order_by(RemediationRecommendation.created_at.desc())
    )

    return list(db.scalars(statement).all())

@app.patch(
    "/recommendations/{recommendation_id}/review",
    response_model=RemediationRecommendationResponse,
)
def review_remediation_recommendation(
    recommendation_id: UUID,
    review_data: RemediationRecommendationReview,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> RemediationRecommendation:
    recommendation = db.get(
        RemediationRecommendation,
        recommendation_id,
    )

    if recommendation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Recommendation not found.",
        )

    if recommendation.status != "pending":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only pending recommendations can be reviewed.",
        )

    recommendation.status = review_data.status
    recommendation.reviewer_name = current_user.full_name
    recommendation.review_note = review_data.review_note
    recommendation.reviewed_at = datetime.now(timezone.utc)

    db.commit()
    db.refresh(recommendation)

    return recommendation

@app.get(
    "/incidents/{incident_id}/briefing",
    response_model=IncidentBriefingResponse,
)
def get_incident_briefing(
    incident_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
    _rate_limit: None = Depends(BRIEFING_RATE_LIMIT),
) -> dict[str, object]:
    incident = db.get(Incident, incident_id)

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found.",
        )

    correlation_rows = db.execute(
        select(IncidentChangeCorrelation, ChangeEvent)
        .join(
            ChangeEvent,
            IncidentChangeCorrelation.change_event_id
            == ChangeEvent.id,
        )
        .where(
            IncidentChangeCorrelation.incident_id == incident_id
        )
        .order_by(
            IncidentChangeCorrelation.correlation_score.desc()
        )
    ).all()

    recommendations = list(
        db.scalars(
            select(RemediationRecommendation)
            .where(
                RemediationRecommendation.incident_id
                == incident_id
            )
            .order_by(
                RemediationRecommendation.created_at.desc()
            )
        ).all()
    )

    evidence_sources = []
    correlation_context = []

    for correlation, change_event in correlation_rows:
        reference = change_event.reference_id or str(
            change_event.id
        )
        timing = (
            "before"
            if change_event.occurred_at <= incident.created_at
            else "after"
        )

        evidence_sources.append(
            {
                "source_type": "change_event",
                "source_id": change_event.id,
                "reference_id": change_event.reference_id,
                "description": (
                    f"{change_event.event_type.replace('_', ' ')} "
                    f"{reference} occurred "
                    f"{correlation.time_difference_minutes} minutes "
                    f"{timing} the incident. "
                    f"Correlation score: "
                    f"{correlation.correlation_score}."
                ),
            }
        )

        correlation_context.append(
            f"- {change_event.event_type}: {reference}; "
            f"{correlation.time_difference_minutes} minutes "
            f"{timing}; score {correlation.correlation_score}; "
            f"{correlation.correlation_reason}"
        )

    recommendation_context = [
        (
            f"- Status: {recommendation.status}; "
            f"Recommendation: {recommendation.recommendation}; "
            f"Evidence: {recommendation.evidence}"
        )
        for recommendation in recommendations
    ]

    incident_context = "\n".join(
        [
            "Incident:",
            f"- ID: {incident.id}",
            f"- Title: {incident.title}",
            f"- Description: {incident.description}",
            f"- Service: {incident.service_name}",
            f"- Predicted category: "
            f"{incident.predicted_category or 'not available'}",
            f"- Predicted severity: "
            f"{incident.predicted_severity or 'not available'}",
            f"- Triage reason: "
            f"{incident.triage_reason or 'not available'}",
            "",
            "Correlation evidence:",
            *(
                correlation_context
                or ["- No saved correlation evidence."]
            ),
            "",
            "Saved recommendations:",
            *(
                recommendation_context
                or ["- No saved recommendations."]
            ),
        ]
    )

    started_at = perf_counter()

    try:
        llm_result = generate_incident_briefing(
            incident_context=incident_context,
        )
    except Exception as error:
        latency_ms = round(
            (perf_counter() - started_at) * 1000,
            2,
        )

        failed_log = LLMGenerationLog(
            incident_id=incident.id,
            model_name="unknown",
            status="error",
            latency_ms=latency_ms,
            error_message=str(error)[:2000],
        )

        db.add(failed_log)
        db.commit()

        # The audit row keeps the provider error, but the client receives a
        # stable message so internal configuration details do not leak.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Could not generate the incident briefing. "
                "Check the LLM configuration and try again."
            ),
        ) from error

    latency_ms = round(
        (perf_counter() - started_at) * 1000,
        2,
    )

    briefing = str(llm_result["briefing"])

    allowed_reference_ids = [
        str(source["reference_id"])
        for source in evidence_sources
        if source["reference_id"] is not None
    ]

    evidence_validation = validate_briefing_evidence(
        briefing=briefing,
        allowed_reference_ids=allowed_reference_ids,
    )

    grounding_status = (
        "verified"
        if not evidence_validation["unsupported_reference_ids"]
        else "unverified"
    )

    success_log = LLMGenerationLog(
        incident_id=incident.id,
        model_name=str(llm_result["model_name"]),
        grounding_status=grounding_status,
        status="success",
        latency_ms=latency_ms,
        prompt_token_count=llm_result["prompt_token_count"],
        response_token_count=llm_result["response_token_count"],
    )
    snapshot = BriefingSnapshot(
        incident_id=incident.id,
        model_name=str(llm_result["model_name"]),
        briefing=briefing,
        evidence_sources_json=json.dumps(
            evidence_sources,
            default=str,
        ),
        unsupported_reference_ids_json=json.dumps(
            evidence_validation["unsupported_reference_ids"],
        ),
        grounding_status=grounding_status,
    )

    db.add(success_log)
    db.add(snapshot)
    db.commit()

    return {
        "incident_id": incident.id,
        "briefing": briefing,
        "evidence_sources": evidence_sources,
        "evidence_validation": evidence_validation,
        "grounding_status": grounding_status,
    }


def _parse_json_list(raw_value: str) -> list:
    try:
        value = json.loads(raw_value)
    except (TypeError, ValueError):
        return []

    return value if isinstance(value, list) else []


@app.get(
    "/incidents/{incident_id}/briefings",
    response_model=list[BriefingSnapshotResponse],
)
def list_incident_briefing_history(
    incident_id: UUID,
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> list[dict[str, object]]:
    incident = db.get(Incident, incident_id)

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found.",
        )

    snapshots = list(
        db.scalars(
            select(BriefingSnapshot)
            .where(BriefingSnapshot.incident_id == incident_id)
            .order_by(BriefingSnapshot.created_at.desc())
            .limit(limit)
        ).all()
    )

    return [
        {
            "id": snapshot.id,
            "incident_id": snapshot.incident_id,
            "model_name": snapshot.model_name,
            "briefing": snapshot.briefing,
            "evidence_sources": _parse_json_list(
                snapshot.evidence_sources_json,
            ),
            "unsupported_reference_ids": _parse_json_list(
                snapshot.unsupported_reference_ids_json,
            ),
            "grounding_status": snapshot.grounding_status,
            "created_at": snapshot.created_at,
        }
        for snapshot in snapshots
    ]


@app.get(
    "/incidents/{incident_id}/llm-generation-logs",
    response_model=list[LLMGenerationLogResponse],
)
def list_incident_llm_generation_logs(
    incident_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> list[LLMGenerationLog]:
    incident = db.get(Incident, incident_id)

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found.",
        )

    statement = (
        select(LLMGenerationLog)
        .where(LLMGenerationLog.incident_id == incident_id)
        .order_by(LLMGenerationLog.created_at.desc())
    )

    return list(db.scalars(statement).all())

@app.get(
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

@app.get(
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

@app.patch(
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

@app.post("/slack/events")
async def receive_slack_events(
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, object]:
    raw_body = await request.body()

    is_valid = is_valid_slack_request(
        raw_body=raw_body,
        timestamp=request.headers.get(
            "X-Slack-Request-Timestamp"
        ),
        signature=request.headers.get(
            "X-Slack-Signature"
        ),
    )

    if not is_valid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Slack request signature.",
        )

    try:
        payload = json.loads(raw_body)
    except json.JSONDecodeError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid Slack event payload.",
        ) from error

    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid Slack event payload.",
        )

    if payload.get("type") == "url_verification":
        challenge = payload.get("challenge")

        if not challenge:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Missing Slack challenge value.",
            )

        return {
            "challenge": challenge,
        }

    if payload.get("type") == "event_callback":
        event = payload.get("event")

        if not isinstance(event, dict):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid Slack event body.",
            )

        acknowledge_eyes_reaction(db=db, event=event)

    return {"ok": True}