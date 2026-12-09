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

logger = logging.getLogger("app.routers.reviews")

router = APIRouter()


@router.get(
    "/incidents/{incident_id}/post-incident-reviews",
    response_model=list[PostIncidentReviewResponse],
)
def list_post_incident_reviews(
    incident_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
) -> list[PostIncidentReview]:
    incident = db.get(Incident, incident_id)

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found.",
        )

    return list(
        db.scalars(
            select(PostIncidentReview)
            .where(PostIncidentReview.incident_id == incident_id)
            .order_by(PostIncidentReview.created_at.desc())
        ).all()
    )


@router.post(
    "/incidents/{incident_id}/post-incident-review",
    response_model=PostIncidentReviewResponse,
    status_code=status.HTTP_201_CREATED,
)
def generate_incident_post_incident_review(
    incident_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_engineer),
    _rate_limit: None = Depends(BRIEFING_RATE_LIMIT),
) -> PostIncidentReview:
    incident = db.get(Incident, incident_id)

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found.",
        )

    if incident.status != "resolved":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Resolve the incident before generating a "
                "post-incident review."
            ),
        )

    comments = list(
        db.scalars(
            select(IncidentComment)
            .where(IncidentComment.incident_id == incident_id)
            .order_by(IncidentComment.created_at.asc())
        ).all()
    )
    reviews = list(
        db.scalars(
            select(IncidentReview)
            .where(IncidentReview.incident_id == incident_id)
            .order_by(IncidentReview.created_at.asc())
        ).all()
    )

    incident_context = "\n".join(
        [
            f"Incident ID: {incident.id}",
            f"Title: {incident.title}",
            f"Service: {incident.service_name}",
            f"Description: {incident.description}",
            f"Predicted category: {incident.predicted_category}",
            f"Predicted severity: {incident.predicted_severity}",
            f"Status: {incident.status}",
            f"Created at: {incident.created_at}",
            f"Resolved at: {incident.resolved_at}",
            f"Resolved by: {incident.resolved_by}",
            f"Resolution note: {incident.resolution_note}",
            "Engineer reviews:",
            *(
                [
                    f"- {review.decision}: {review.review_note or 'no note'}"
                    for review in reviews
                ]
                or ["- No saved reviews."]
            ),
            "Timeline comments:",
            *(
                [
                    f"- {comment.author_name}: {comment.body}"
                    for comment in comments
                ]
                or ["- No comments."]
            ),
        ]
    )

    started_at = perf_counter()

    try:
        result = generate_post_incident_review(incident_context)
    except Exception as error:
        db.add(
            LLMGenerationLog(
                incident_id=incident.id,
                surface="post_incident_review",
                model_name=os.getenv(
                    "GEMINI_MODEL",
                    "gemini-3.5-flash",
                ),
                grounding_status=None,
                status="error",
                latency_ms=round(
                    (perf_counter() - started_at) * 1000,
                    2,
                ),
                error_message=str(error)[:2000],
            )
        )

        # Fall back to a review built only from stored facts when the provider
        # is unavailable. The model name and the text both make the fallback
        # explicit, and an engineer still has to approve it.
        review = PostIncidentReview(
            incident_id=incident.id,
            content=build_fallback_post_incident_review(
                incident_context,
            ),
            model_name=FALLBACK_MODEL_NAME,
            generated_by=current_user.full_name,
            grounding_status="unverified",
        )
        db.add(review)
        db.commit()
        db.refresh(review)

        return review

    review = PostIncidentReview(
        incident_id=incident.id,
        content=str(result["content"]),
        model_name=str(result["model_name"]),
        generated_by=current_user.full_name,
        grounding_status="unverified",
    )
    db.add(review)
    db.add(
        LLMGenerationLog(
            incident_id=incident.id,
            surface="post_incident_review",
            model_name=str(result["model_name"]),
            grounding_status="unverified",
            status="success",
            latency_ms=round(
                (perf_counter() - started_at) * 1000,
                2,
            ),
            prompt_token_count=result.get("prompt_token_count"),
            response_token_count=result.get("response_token_count"),
        )
    )
    db.commit()
    db.refresh(review)

    return review


@router.post(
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


@router.get(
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


@router.get(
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


@router.get(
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
