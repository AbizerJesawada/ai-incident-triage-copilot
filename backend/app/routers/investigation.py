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

logger = logging.getLogger("app.routers.investigation")

router = APIRouter()


@router.get(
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

    semantic_matches = find_semantic_similar_incidents(
        db=db,
        incident=incident,
        limit=3,
    )

    if semantic_matches is not None:
        return [
            SimilarIncidentResponse(
                id=match["id"],
                title=match["title"],
                service_name=match["service_name"],
                status=match["status"],
                predicted_category=match["predicted_category"],
                predicted_severity=match["predicted_severity"],
                similarity_score=round(
                    float(match["similarity_score"]),
                    4,
                ),
                created_at=match["created_at"],
            )
            for match in semantic_matches
        ]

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


@router.get(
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


@router.post(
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


@router.get(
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


@router.get(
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


@router.post(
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


@router.get(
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


@router.get(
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


@router.get(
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


@router.post(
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


@router.get(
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


@router.patch(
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


@router.get(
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
            surface="briefing",
            model_name="unknown",
            status="error",
            latency_ms=latency_ms,
            error_message=str(error)[:2000],
        )

        db.add(failed_log)

        # Keep the workspace usable during a provider outage: compose the
        # briefing from stored facts only, label it as such, and record the
        # fallback model on the snapshot so it cannot pass for generated
        # analysis.
        briefing = build_fallback_briefing(incident_context)
        evidence_validation = validate_briefing_evidence(
            briefing=briefing,
            allowed_reference_ids=[
                str(source["reference_id"])
                for source in evidence_sources
                if source["reference_id"] is not None
            ],
        )
        grounding_status = "unverified"

        db.add(
            BriefingSnapshot(
                incident_id=incident.id,
                model_name=FALLBACK_MODEL_NAME,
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
        )
        db.commit()

        return {
            "incident_id": incident.id,
            "briefing": briefing,
            "evidence_sources": evidence_sources,
            "evidence_validation": evidence_validation,
            "grounding_status": grounding_status,
        }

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
        surface="briefing",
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


@router.get(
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


@router.get(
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
