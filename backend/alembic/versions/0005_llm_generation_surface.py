"""Record which LLM surface produced each generation log row.

Revision ID: 0005_llm_generation_surface
Revises: 0004_background_jobs

Observability needs per-surface breakdowns (briefing, post-incident review),
but llm_generation_logs had no surface column. The column is nullable so the
historical rows remain valid; aggregation treats NULL as "unlabeled (legacy)".
"""

from alembic import op
import sqlalchemy as sa

revision = "0005_llm_generation_surface"
down_revision = "0004_background_jobs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The baseline revision builds the schema from the current SQLAlchemy
    # metadata, which already contains this column on fresh databases. Guard
    # the incremental add so both fresh and upgraded databases converge.
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = {
        column["name"]
        for column in inspector.get_columns("llm_generation_logs")
    }

    if "surface" not in columns:
        op.add_column(
            "llm_generation_logs",
            sa.Column("surface", sa.String(30), nullable=True),
        )


def downgrade() -> None:
    op.drop_column("llm_generation_logs", "surface")
