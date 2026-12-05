"""Baseline schema for a fresh deployment.

The project began with numbered SQL files. New deployments can use Alembic
instead: this baseline creates the complete current schema from the SQLAlchemy
metadata, and later revisions apply the operational indexes and optional
pgvector storage.

Existing databases created with the SQL files should be marked as current:

    alembic stamp head
"""

from alembic import op

from app.database import Base

revision = "0001_baseline"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    Base.metadata.create_all(bind=op.get_bind())


def downgrade() -> None:
    Base.metadata.drop_all(bind=op.get_bind())
