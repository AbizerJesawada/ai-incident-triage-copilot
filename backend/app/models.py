from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import Uuid as SQLAlchemyUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

class User(Base):
    __tablename__ = "users"

    id: Mapped[UUID] = mapped_column(
        SQLAlchemyUUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )
    email: Mapped[str] = mapped_column(
        String(255),
        unique=True,
        index=True,
    )
    full_name: Mapped[str] = mapped_column(String(100))
    password_hash: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(
        String(20),
        default="user",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
    )

class Incident(Base):
    __tablename__ = "incidents"

    id: Mapped[UUID] = mapped_column(
        SQLAlchemyUUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    service_name: Mapped[str] = mapped_column(String(100))
    severity: Mapped[str] = mapped_column(
        String(20),
        default="unknown",
    )
    status: Mapped[str] = mapped_column(
        String(20),
        default="open",
    )
    source: Mapped[str] = mapped_column(
        String(50),
        default="manual",
    )
    reported_by_user_id: Mapped[UUID | None] = mapped_column(
    SQLAlchemyUUID(as_uuid=True),
    nullable=True,
    )
    assigned_to_user_id: Mapped[UUID | None] = mapped_column(
        SQLAlchemyUUID(as_uuid=True),
        ForeignKey("users.id"),
        nullable=True,
        index=True,
    )
    duplicate_of_incident_id: Mapped[UUID | None] = mapped_column(
        SQLAlchemyUUID(as_uuid=True),
        ForeignKey("incidents.id"),
        nullable=True,
        index=True,
    )
    predicted_category: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
    )
    predicted_severity: Mapped[str | None] = mapped_column(
        String(20),
        nullable=True,
    )
    category_confidence: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )
    severity_confidence: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )
    triage_route: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
    )
    model_tier: Mapped[str | None] = mapped_column(
        String(20),
        nullable=True,
    )
    human_review_required: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
    )
    triage_reason: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )
    triaged_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    sla_due_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    sla_status: Mapped[str] = mapped_column(
        String(20),
        default="on_track",
    )
    resolved_by: Mapped[str | None] = mapped_column(
    String(100),
    nullable=True,
    )
    resolution_note: Mapped[str | None] = mapped_column(
    Text,
    nullable=True,
    )
    resolved_at: Mapped[datetime | None] = mapped_column(
    DateTime(timezone=True),
    nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class ChangeEvent(Base):
    __tablename__ = "change_events"

    id: Mapped[UUID] = mapped_column(
        SQLAlchemyUUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )
    service_name: Mapped[str] = mapped_column(String(100))
    event_type: Mapped[str] = mapped_column(String(30))
    description: Mapped[str] = mapped_column(Text)
    reference_id: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
    )

class IncidentChangeCorrelation(Base):
    __tablename__ = "incident_change_correlations"

    id: Mapped[UUID] = mapped_column(
        SQLAlchemyUUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )
    incident_id: Mapped[UUID] = mapped_column(
        SQLAlchemyUUID(as_uuid=True),
        ForeignKey("incidents.id", ondelete="CASCADE"),
    )
    change_event_id: Mapped[UUID] = mapped_column(
        SQLAlchemyUUID(as_uuid=True),
        ForeignKey("change_events.id", ondelete="CASCADE"),
    )
    time_difference_minutes: Mapped[float] = mapped_column(Float)
    correlation_score: Mapped[float] = mapped_column(Float)
    correlation_reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
    )

class RemediationRecommendation(Base):
    __tablename__ = "remediation_recommendations"

    id: Mapped[UUID] = mapped_column(
        SQLAlchemyUUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )
    incident_id: Mapped[UUID] = mapped_column(
        SQLAlchemyUUID(as_uuid=True),
        ForeignKey("incidents.id", ondelete="CASCADE"),
    )
    recommendation: Mapped[str] = mapped_column(Text)
    evidence: Mapped[str] = mapped_column(Text)
    source_type: Mapped[str] = mapped_column(String(50))
    source_id: Mapped[UUID | None] = mapped_column(
        SQLAlchemyUUID(as_uuid=True),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(
        String(30),
        default="pending",
    )
    reviewer_name: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )
    review_note: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

class LLMGenerationLog(Base):
    __tablename__ = "llm_generation_logs"

    id: Mapped[UUID] = mapped_column(
        SQLAlchemyUUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )
    incident_id: Mapped[UUID] = mapped_column(
        SQLAlchemyUUID(as_uuid=True),
        ForeignKey("incidents.id", ondelete="CASCADE"),
    )
    surface: Mapped[str | None] = mapped_column(
        String(30),
        nullable=True,
    )
    model_name: Mapped[str] = mapped_column(String(100))
    grounding_status: Mapped[str | None] = mapped_column(
        String(30),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(String(30))
    latency_ms: Mapped[float] = mapped_column(Float)
    prompt_token_count: Mapped[int | None] = mapped_column(
        nullable=True,
    )
    response_token_count: Mapped[int | None] = mapped_column(
        nullable=True,
    )
    error_message: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
    )

class BriefingSnapshot(Base):
    """An immutable copy of each successful generated briefing."""

    __tablename__ = "briefing_snapshots"

    id: Mapped[UUID] = mapped_column(
        SQLAlchemyUUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )
    incident_id: Mapped[UUID] = mapped_column(
        SQLAlchemyUUID(as_uuid=True),
        ForeignKey("incidents.id", ondelete="CASCADE"),
    )
    model_name: Mapped[str] = mapped_column(String(100))
    briefing: Mapped[str] = mapped_column(Text)
    evidence_sources_json: Mapped[str] = mapped_column(Text)
    unsupported_reference_ids_json: Mapped[str] = mapped_column(
        Text,
    )
    grounding_status: Mapped[str] = mapped_column(String(30))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
    )

class EngineerNotification(Base):
    __tablename__ = "engineer_notifications"

    id: Mapped[UUID] = mapped_column(
        SQLAlchemyUUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )
    incident_id: Mapped[UUID] = mapped_column(
        SQLAlchemyUUID(as_uuid=True),
        ForeignKey("incidents.id", ondelete="CASCADE"),
    )
    notification_type: Mapped[str] = mapped_column(
        String(50),
    )
    message: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(
        String(20),
        default="pending",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
    )
    read_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    acknowledged_by: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )
    acknowledged_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    slack_channel_id: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )
    slack_message_ts: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
    )

class IncidentReview(Base):
    __tablename__ = "incident_reviews"

    id: Mapped[UUID] = mapped_column(
        SQLAlchemyUUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )
    incident_id: Mapped[UUID] = mapped_column(
        SQLAlchemyUUID(as_uuid=True),
        ForeignKey("incidents.id"),
    )
    reviewer_name: Mapped[str] = mapped_column(String(100))
    decision: Mapped[str] = mapped_column(String(30))
    review_note: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )
    actual_category: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
    )
    actual_severity: Mapped[str | None] = mapped_column(
        String(20),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
    )


class IncidentComment(Base):
    """A timeline note written by an engineer or the reporting user."""

    __tablename__ = "incident_comments"

    id: Mapped[UUID] = mapped_column(
        SQLAlchemyUUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )
    incident_id: Mapped[UUID] = mapped_column(
        SQLAlchemyUUID(as_uuid=True),
        ForeignKey("incidents.id", ondelete="CASCADE"),
        index=True,
    )
    author_user_id: Mapped[UUID] = mapped_column(
        SQLAlchemyUUID(as_uuid=True),
        ForeignKey("users.id"),
    )
    author_name: Mapped[str] = mapped_column(String(100))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        index=True,
    )


class PostIncidentReview(Base):
    """A generated, human-reviewable post-incident review."""

    __tablename__ = "post_incident_reviews"

    id: Mapped[UUID] = mapped_column(
        SQLAlchemyUUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )
    incident_id: Mapped[UUID] = mapped_column(
        SQLAlchemyUUID(as_uuid=True),
        ForeignKey("incidents.id", ondelete="CASCADE"),
        index=True,
    )
    content: Mapped[str] = mapped_column(Text)
    model_name: Mapped[str] = mapped_column(String(100))
    generated_by: Mapped[str] = mapped_column(String(100))
    grounding_status: Mapped[str] = mapped_column(
        String(30),
        default="verified",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        index=True,
    )


class OnCallSchedule(Base):
    """A service on-call window for one engineer."""

    __tablename__ = "on_call_schedules"

    id: Mapped[UUID] = mapped_column(
        SQLAlchemyUUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )
    service_name: Mapped[str] = mapped_column(
        String(100),
        index=True,
    )
    engineer_user_id: Mapped[UUID] = mapped_column(
        SQLAlchemyUUID(as_uuid=True),
        ForeignKey("users.id"),
    )
    engineer_name: Mapped[str] = mapped_column(String(100))
    starts_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        index=True,
    )
    ends_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
    )


class FixMemoryReuse(Base):
    """A record of an engineer reusing a prior incident's resolution."""

    __tablename__ = "fix_memory_reuses"
    __table_args__ = (
        UniqueConstraint(
            "incident_id",
            "source_incident_id",
            name="uq_fix_memory_reuse",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        SQLAlchemyUUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )
    incident_id: Mapped[UUID] = mapped_column(
        SQLAlchemyUUID(as_uuid=True),
        ForeignKey("incidents.id", ondelete="CASCADE"),
    )
    source_incident_id: Mapped[UUID] = mapped_column(
        SQLAlchemyUUID(as_uuid=True),
        ForeignKey("incidents.id", ondelete="CASCADE"),
    )
    engineer_name: Mapped[str] = mapped_column(String(100))
    reused_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
    )


class BackgroundJob(Base):
    """A unit of deferred side-effect work (for example a Slack delivery).

    Jobs are enqueued inside the same database transaction as the business
    write that needs them, so a committed row always has its follow-up work
    queued. The in-process worker claims pending jobs with an optimistic
    UPDATE, which is portable across PostgreSQL and SQLite.
    """

    __tablename__ = "background_jobs"
    __table_args__ = (
        Index(
            "ix_background_jobs_claim",
            "status",
            "run_after",
        ),
    )

    JOB_DELIVER_NOTIFICATION_SLACK = "deliver_notification_slack"

    id: Mapped[UUID] = mapped_column(
        SQLAlchemyUUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )
    job_type: Mapped[str] = mapped_column(String(50))
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=5)
    run_after: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class ModelRegistry(Base):
    """Versioned pointer to the active classifier artifact.

    The joblib file remains the load mechanism (it ships inside the image),
    but the database row is the shared source of truth for *which* version is
    active: promoting a candidate writes a row, previous active versions are
    retired, and the metadata endpoint reports the registry version so every
    replica and operator agrees on what is running.
    """

    __tablename__ = "model_registry"

    id: Mapped[UUID] = mapped_column(
        SQLAlchemyUUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )
    version: Mapped[str] = mapped_column(String(100), unique=True)
    artifact_filename: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), default="candidate")
    category_accuracy: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )
    severity_accuracy: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )
    training_row_count: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )
    dataset_path: Mapped[str | None] = mapped_column(
        String(300),
        nullable=True,
    )
    trained_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    promoted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    promoted_by: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
    )