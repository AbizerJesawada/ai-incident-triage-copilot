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

logger = logging.getLogger("app.routers.incidents")

router = APIRouter()


@router.post(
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


@router.get(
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
        # The UI shows and filters by the classifier's predicted severity, so
        # fall back to the reported value only when a prediction is missing.
        statement = statement.where(
            func.coalesce(
                Incident.predicted_severity,
                Incident.severity,
            )
            == severity
        )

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


@router.get(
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
        filters.append(
            func.coalesce(
                Incident.predicted_severity,
                Incident.severity,
            )
            == severity
        )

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


@router.post(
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

    # Index the verified resolution for future semantic retrieval. Failures
    # fall back to TF-IDF and never block the resolution.
    store_incident_embeddings(db, [incident])

    return _attach_assignee_name(db, incident)


@router.get(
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

    return _attach_assignee_name(db, incident)


@router.patch(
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

    return _attach_assignee_name(db, incident)


@router.patch(
    "/incidents/{incident_id}/assignee",
    response_model=IncidentResponse,
)
def assign_incident(
    incident_id: UUID,
    assignment: IncidentAssigneeUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> Incident:
    incident = db.get(Incident, incident_id)

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found.",
        )

    if assignment.assigned_to_user_id is None:
        incident.assigned_to_user_id = None
    else:
        assignee = db.get(User, assignment.assigned_to_user_id)

        if assignee is None or assignee.role != "engineer":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Assignee must be an existing engineer.",
            )

        incident.assigned_to_user_id = assignee.id

    db.commit()
    db.refresh(incident)

    return _attach_assignee_name(db, incident)


@router.get(
    "/incidents/{incident_id}/comments",
    response_model=list[IncidentCommentResponse],
)
def list_incident_comments(
    incident_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[IncidentComment]:
    incident = db.get(Incident, incident_id)

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found.",
        )

    _ensure_incident_access(incident, current_user)

    return list(
        db.scalars(
            select(IncidentComment)
            .where(IncidentComment.incident_id == incident_id)
            .order_by(IncidentComment.created_at.asc())
        ).all()
    )


@router.post(
    "/incidents/{incident_id}/comments",
    response_model=IncidentCommentResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_incident_comment(
    incident_id: UUID,
    comment_data: IncidentCommentCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> IncidentComment:
    incident = db.get(Incident, incident_id)

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found.",
        )

    _ensure_incident_access(incident, current_user)

    comment = IncidentComment(
        incident_id=incident.id,
        author_user_id=current_user.id,
        author_name=current_user.full_name,
        body=comment_data.body.strip(),
    )
    db.add(comment)
    db.commit()
    db.refresh(comment)

    return comment


@router.get(
    "/incidents/{incident_id}/duplicates",
    response_model=list[DuplicateCandidateResponse],
)
def list_duplicate_candidates(
    incident_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> list[DuplicateCandidateResponse]:
    incident = db.get(Incident, incident_id)

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found.",
        )

    if incident.status == "resolved":
        return []

    candidates = list(
        db.scalars(
            select(Incident)
            .where(
                Incident.id != incident.id,
                Incident.status != "resolved",
            )
            .order_by(Incident.created_at.desc())
            .limit(200)
        ).all()
    )

    semantic_matches = find_semantic_similar_incidents(
        db=db,
        incident=incident,
        limit=10,
    )

    if semantic_matches is not None:
        open_ids = {candidate.id for candidate in candidates}
        return [
            DuplicateCandidateResponse(
                id=match["id"],
                title=match["title"],
                service_name=match["service_name"],
                status=match["status"],
                similarity_score=round(
                    float(match["similarity_score"]),
                    4,
                ),
                created_at=match["created_at"],
            )
            for match in semantic_matches
            if match["id"] in open_ids
            and float(match["similarity_score"]) >= 0.55
        ][:5]

    matches = find_similar_incidents(
        target_title=incident.title,
        target_description=incident.description,
        candidate_incidents=candidates,
        limit=5,
    )

    return [
        DuplicateCandidateResponse(
            id=match.id,
            title=match.title,
            service_name=match.service_name,
            status=match.status,
            similarity_score=round(score, 4),
            created_at=match.created_at,
        )
        for match, score in matches
        if score >= 0.35
    ]


@router.post(
    "/incidents/{incident_id}/merge",
    response_model=IncidentResponse,
)
def merge_duplicate_incident(
    incident_id: UUID,
    merge_data: IncidentMergeRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> Incident:
    canonical = db.get(Incident, incident_id)
    duplicate = db.get(Incident, merge_data.duplicate_incident_id)

    if canonical is None or duplicate is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found.",
        )

    if canonical.id == duplicate.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="An incident cannot be merged into itself.",
        )

    if duplicate.status == "resolved":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The duplicate incident is already resolved.",
        )

    now = datetime.now(timezone.utc)
    duplicate.status = "resolved"
    duplicate.sla_status = "resolved"
    duplicate.resolved_by = current_user.full_name
    duplicate.resolved_at = now
    duplicate.resolution_note = (
        f"Merged into incident {canonical.id} "
        f"({canonical.title}) by {current_user.full_name}."
    )
    duplicate.duplicate_of_incident_id = canonical.id

    db.add(
        IncidentComment(
            incident_id=canonical.id,
            author_user_id=current_user.id,
            author_name=current_user.full_name,
            body=(
                f"Merged duplicate incident {duplicate.id} "
                f"(\"{duplicate.title}\") into this incident."
            ),
        )
    )
    db.add(
        IncidentComment(
            incident_id=duplicate.id,
            author_user_id=current_user.id,
            author_name=current_user.full_name,
            body=(
                f"Marked as a duplicate of incident {canonical.id} "
                f"(\"{canonical.title}\") and resolved."
            ),
        )
    )
    db.commit()
    db.refresh(canonical)

    return _attach_assignee_name(db, canonical)


@router.post(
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
