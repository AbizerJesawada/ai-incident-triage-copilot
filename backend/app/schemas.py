from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


Severity = Literal[
    "unknown",
    "low",
    "medium",
    "high",
    "critical",
]

IncidentCategory = Literal[
    "application_error",
    "authentication",
    "database",
    "network",
]

IncidentStatus = Literal[
    "open",
    "investigating",
    "resolved",
]

ChangeEventType = Literal[
    "deployment",
    "configuration_change",
    "feature_flag",
]

ReviewDecision = Literal[
    "approved",
    "needs_investigation",
    "rejected",
]

RecommendationStatus = Literal[
    "pending",
    "approved",
    "rejected",
]

LLMGenerationStatus = Literal[
    "success",
    "error",
]

NotificationStatus = Literal[
    "pending",
    "read",
]

class IncidentCreate(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=3, max_length=5000)
    service_name: str = Field(min_length=2, max_length=100)
    severity: Severity = "unknown"
    source: str = Field(default="manual", max_length=50)


class IncidentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    description: str
    service_name: str
    severity: Severity
    status: IncidentStatus
    source: str
    reported_by_user_id: UUID | None
    assigned_to_user_id: UUID | None = None
    assigned_to_name: str | None = None
    duplicate_of_incident_id: UUID | None = None
    predicted_category: str | None
    predicted_severity: Severity | None
    category_confidence: float | None
    severity_confidence: float | None
    triage_route: str | None
    model_tier: str | None
    human_review_required: bool
    triage_reason: str | None
    triaged_at: datetime | None
    sla_due_at: datetime | None
    sla_status: str
    resolved_by: str | None
    resolution_note: str | None
    resolved_at: datetime | None
    created_at: datetime
    updated_at: datetime

class SimilarIncidentResponse(BaseModel):
    id: UUID
    title: str
    service_name: str
    status: IncidentStatus
    predicted_category: str | None
    predicted_severity: Severity | None
    similarity_score: float
    created_at: datetime


class FixMemoryMatch(BaseModel):
    incident_id: UUID
    title: str
    service_name: str
    predicted_category: str | None
    resolved_by: str | None
    resolved_at: datetime | None
    resolution_note: str
    similarity_score: float
    match_score: float
    same_service: bool
    same_category: bool = False
    problem_signature: str = ""
    resolution_minutes: float | None


class FixMemoryResponse(BaseModel):
    incident_id: UUID
    recurrence_status: Literal["new", "repeat", "chronic"]
    recurrence_risk_score: int
    recurrence_count: int
    known_fix_available: bool
    summary: str
    known_fix: FixMemoryMatch | None
    known_fix_steps: list[str]
    matches: list[FixMemoryMatch]
    median_resolution_minutes: float | None
    reuse_count: int = 0
    previously_reused: bool = False


class FixMemoryReuseCreate(BaseModel):
    source_incident_id: UUID


class FixMemoryReuseResponse(BaseModel):
    incident_id: UUID
    source_incident_id: UUID
    engineer_name: str
    reused_at: datetime
    reuse_count: int


class FixMemoryInsightItem(BaseModel):
    incident_id: UUID
    title: str
    service_name: str
    reuse_count: int
    last_reused_at: datetime | None


class FixMemoryInsightsResponse(BaseModel):
    total_resolved_incidents: int
    memories_available: int
    coverage_percent: float
    total_reuses: int
    top_fixes: list[FixMemoryInsightItem]


class IncidentUpdate(BaseModel):
    severity: Severity | None = None
    status: IncidentStatus | None = None

class PaginatedIncidentsResponse(BaseModel):
    items: list[IncidentResponse]
    total: int
    limit: int
    offset: int
    services: list[str]

class EngineerOptionResponse(BaseModel):
    id: UUID
    full_name: str
    email: str


class IncidentAssigneeUpdate(BaseModel):
    assigned_to_user_id: UUID | None = None


class IncidentCommentCreate(BaseModel):
    body: str = Field(min_length=2, max_length=4000)


class IncidentCommentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    incident_id: UUID
    author_user_id: UUID
    author_name: str
    body: str
    created_at: datetime


class DuplicateCandidateResponse(BaseModel):
    id: UUID
    title: str
    service_name: str
    status: IncidentStatus
    similarity_score: float
    created_at: datetime


class IncidentMergeRequest(BaseModel):
    duplicate_incident_id: UUID


class PostIncidentReviewResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    incident_id: UUID
    content: str
    model_name: str
    generated_by: str
    grounding_status: str
    created_at: datetime


class OnCallScheduleCreate(BaseModel):
    service_name: str = Field(min_length=2, max_length=100)
    engineer_user_id: UUID
    starts_at: datetime
    ends_at: datetime


class OnCallScheduleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    service_name: str
    engineer_user_id: UUID
    engineer_name: str
    starts_at: datetime
    ends_at: datetime
    created_at: datetime


class SloBurnServiceResponse(BaseModel):
    service_name: str
    open_incidents: int
    breached: int
    at_risk: int
    on_track: int
    breach_ratio: float
    burn_rate: float
    status: Literal["healthy", "warning", "critical"]
    current_on_call: str | None


class SloBurnResponse(BaseModel):
    window_hours: int
    budget_percent: float
    generated_at: datetime
    services: list[SloBurnServiceResponse]


class IncidentResolutionCreate(BaseModel):
    resolution_note: str = Field(min_length=10, max_length=4000)


class ChangeEventCreate(BaseModel):
    service_name: str = Field(min_length=2, max_length=100)
    event_type: ChangeEventType
    description: str = Field(min_length=3, max_length=5000)
    reference_id: str | None = Field(
        default=None,
        max_length=100,
    )
    occurred_at: datetime | None = None


class ChangeEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    service_name: str
    event_type: ChangeEventType
    description: str
    reference_id: str | None
    occurred_at: datetime


class IncidentClassificationRequest(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=3, max_length=5000)
    service_name: str = Field(min_length=2, max_length=100)


class IncidentClassificationResponse(BaseModel):
    predicted_category: str
    predicted_severity: Severity
    category_confidence: float
    severity_confidence: float


class IncidentRoutingResponse(BaseModel):
    predicted_category: str
    predicted_severity: Severity
    category_confidence: float
    severity_confidence: float
    route: str
    model_tier: str
    human_review_required: bool
    reason: str


class IncidentReviewCreate(BaseModel):
    # Accepted for backwards compatibility, but the server always uses the
    # authenticated engineer's name.
    reviewer_name: str | None = Field(default=None, max_length=100)
    decision: ReviewDecision
    review_note: str | None = Field(
        default=None,
        max_length=2000,
    )
    actual_category: IncidentCategory | None = None
    actual_severity: Severity | None = None


class IncidentReviewResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    incident_id: UUID
    reviewer_name: str
    decision: ReviewDecision
    review_note: str | None
    actual_category: IncidentCategory | None
    actual_severity: Severity | None
    created_at: datetime

class FeedbackTrainingExample(BaseModel):
    incident_id: UUID
    review_id: UUID
    title: str
    description: str
    service_name: str
    category: IncidentCategory
    severity: Severity
    reviewer_name: str
    reviewed_at: datetime

class IncidentChangeCorrelationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    incident_id: UUID
    change_event_id: UUID
    time_difference_minutes: float
    correlation_score: float
    correlation_reason: str
    created_at: datetime

class IncidentCorrelationTimelineItem(BaseModel):
    correlation_id: UUID
    change_event_id: UUID
    event_type: ChangeEventType
    reference_id: str | None
    description: str
    occurred_at: datetime
    time_difference_minutes: float
    correlation_score: float
    correlation_reason: str

class RootCauseHypothesisResponse(BaseModel):
    incident_id: UUID
    hypothesis: str
    strongest_correlation_score: float | None

class RemediationRecommendationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    incident_id: UUID
    recommendation: str
    evidence: str
    source_type: str
    source_id: UUID | None
    status: RecommendationStatus
    reviewer_name: str | None
    review_note: str | None
    created_at: datetime
    reviewed_at: datetime | None


class RemediationRecommendationReview(BaseModel):
    status: Literal["approved", "rejected"]
    # Accepted for backwards compatibility; overridden by the authenticated
    # engineer's name.
    reviewer_name: str | None = Field(default=None, max_length=100)
    review_note: str | None = Field(
        default=None,
        max_length=2000,
    )

class BriefingEvidenceSource(BaseModel):
    source_type: str
    source_id: UUID
    reference_id: str | None
    description: str

class BriefingEvidenceValidation(BaseModel):
    mentioned_reference_ids: list[str]
    unsupported_reference_ids: list[str]

class IncidentBriefingResponse(BaseModel):
    incident_id: UUID
    briefing: str
    evidence_sources: list[BriefingEvidenceSource]
    evidence_validation: BriefingEvidenceValidation
    grounding_status: Literal["verified", "unverified"]

class BriefingSnapshotResponse(BaseModel):
    id: UUID
    incident_id: UUID
    model_name: str
    briefing: str
    evidence_sources: list[BriefingEvidenceSource]
    unsupported_reference_ids: list[str]
    grounding_status: Literal["verified", "unverified"]
    created_at: datetime

class LLMGenerationLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    incident_id: UUID
    model_name: str
    grounding_status: str | None
    status: LLMGenerationStatus
    latency_ms: float
    prompt_token_count: int | None
    response_token_count: int | None
    error_message: str | None
    created_at: datetime


class LLMGenerationSummaryResponse(BaseModel):
    total_calls: int
    successful_calls: int
    failed_calls: int
    verified_briefings: int
    average_latency_ms: float | None
    total_prompt_tokens: int
    total_response_tokens: int

class LLMModelStatistics(BaseModel):
    calls: int
    successful_calls: int
    failed_calls: int
    average_latency_ms: float | None
    p95_latency_ms: float | None
    total_prompt_tokens: int
    total_response_tokens: int
    grounded_calls: int
    success_rate: float | None

class LLMOperationsSummaryResponse(BaseModel):
    window_hours: int
    totals: LLMModelStatistics
    fallback_calls: int
    fallback_rate: float | None
    by_model: dict[str, LLMModelStatistics]
    by_surface: dict[str, LLMModelStatistics]

class EngineerNotificationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    incident_id: UUID
    notification_type: str
    message: str
    status: NotificationStatus
    created_at: datetime
    read_at: datetime | None
    acknowledged_by: str | None
    acknowledged_at: datetime | None
    slack_channel_id: str | None
    slack_message_ts: str | None

class UserRegistrationCreate(BaseModel):
    email: str = Field(min_length=5, max_length=255)
    full_name: str = Field(min_length=2, max_length=100)
    password: str = Field(min_length=8, max_length=128)


class UserLoginRequest(BaseModel):
    email: str = Field(min_length=5, max_length=255)
    password: str = Field(min_length=1, max_length=128)


class AccessTokenResponse(BaseModel):
    access_token: str
    token_type: str
    user_id: UUID
    full_name: str
    role: str


class CurrentUserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    full_name: str
    role: str
    created_at: datetime

class IncidentAnalyticsResponse(BaseModel):
    total_incidents: int
    open_incidents: int
    resolved_incidents: int
    critical_incidents: int
    sla_on_track: int
    sla_at_risk: int
    sla_breached: int
    average_resolution_minutes: float | None
    incidents_by_service: dict[str, int]
    incidents_by_severity: dict[str, int]

class ResolutionHistoryItemResponse(BaseModel):
    id: UUID
    title: str
    service_name: str
    resolved_by: str | None
    resolution_note: str | None
    resolved_at: datetime
    resolution_minutes: float | None