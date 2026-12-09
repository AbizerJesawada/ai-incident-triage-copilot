"""Create the background_jobs table for the in-process job queue.

Revision ID: 0004_background_jobs
Revises: 0003_change_event_types

The worker and the queue live in the API process and the database
respectively, because single-container deployments (Render's free tier) cannot
run a separate worker service. The claim index matches the worker's query:
oldest pending job whose run_after is due.
"""

from sqlalchemy import (
    JSON,
    DateTime,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy import Uuid as SQLAlchemyUUID
from sqlalchemy.orm import declarative_base, mapped_column

from alembic import op

revision = "0004_background_jobs"
down_revision = "0003_change_event_types"
branch_labels = None
depends_on = None

BASE = declarative_base()

# Mirrors app.models.BackgroundJob. Declared locally instead of imported so
# this migration stays frozen even if the model changes later.


class _BackgroundJob(BASE):  # pragma: no cover - structural only
    __tablename__ = "background_jobs"
    __table_args__ = (
        Index(
            "ix_background_jobs_claim",
            "status",
            "run_after",
        ),
    )

    id = mapped_column(SQLAlchemyUUID(as_uuid=True), primary_key=True)
    job_type = mapped_column(String(50), nullable=False)
    payload = mapped_column(JSON, nullable=False)
    status = mapped_column(String(20), nullable=False)
    attempts = mapped_column(Integer, nullable=False)
    max_attempts = mapped_column(Integer, nullable=False)
    run_after = mapped_column(DateTime(timezone=True), nullable=False)
    last_error = mapped_column(Text, nullable=True)
    created_at = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at = mapped_column(DateTime(timezone=True), nullable=False)


def upgrade() -> None:
    BASE.metadata.create_all(bind=op.get_bind())


def downgrade() -> None:
    BASE.metadata.drop_all(bind=op.get_bind(), tables=[_BackgroundJob.__table__])
