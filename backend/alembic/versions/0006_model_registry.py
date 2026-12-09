"""Register the promoted classifier version in the database.

Revision ID: 0006_model_registry
Revises: 0005_llm_generation_surface

The registry row is the shared source of truth for which classifier version
is active; the joblib file ships in the image and remains the load mechanism.
"""

from sqlalchemy import (
    DateTime,
    Float,
    Integer,
    String,
)
from sqlalchemy import Uuid as SQLAlchemyUUID
from sqlalchemy.orm import declarative_base, mapped_column

from alembic import op

revision = "0006_model_registry"
down_revision = "0005_llm_generation_surface"
branch_labels = None
depends_on = None

BASE = declarative_base()


class _ModelRegistry(BASE):  # pragma: no cover - structural only
    __tablename__ = "model_registry"

    id = mapped_column(SQLAlchemyUUID(as_uuid=True), primary_key=True)
    version = mapped_column(String(100), nullable=False, unique=True)
    artifact_filename = mapped_column(String(200), nullable=False)
    status = mapped_column(String(20), nullable=False)
    category_accuracy = mapped_column(Float, nullable=True)
    severity_accuracy = mapped_column(Float, nullable=True)
    training_row_count = mapped_column(Integer, nullable=True)
    dataset_path = mapped_column(String(300), nullable=True)
    trained_at = mapped_column(DateTime(timezone=True), nullable=True)
    promoted_at = mapped_column(DateTime(timezone=True), nullable=True)
    promoted_by = mapped_column(String(100), nullable=True)
    created_at = mapped_column(DateTime(timezone=True), nullable=False)


def upgrade() -> None:
    BASE.metadata.create_all(bind=op.get_bind())


def downgrade() -> None:
    BASE.metadata.drop_all(
        bind=op.get_bind(),
        tables=[_ModelRegistry.__table__],
    )
