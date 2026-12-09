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
    op.add_column(
        "llm_generation_logs",
        sa.Column("surface", sa.String(30), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("llm_generation_logs", "surface")
