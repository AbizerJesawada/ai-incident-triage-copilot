"""Search indexes, workflow columns, and optional pgvector storage.

Revision ID: 0002_workflow_search
Revises: 0001_baseline
"""

import os

from alembic import op

revision = "0002_workflow_search"
down_revision = "0001_baseline"
branch_labels = None
depends_on = None

STATEMENTS = [
    "ALTER TABLE incidents ADD COLUMN IF NOT EXISTS assigned_to_user_id "
    "UUID REFERENCES users(id)",
    "ALTER TABLE incidents ADD COLUMN IF NOT EXISTS "
    "duplicate_of_incident_id UUID REFERENCES incidents(id)",
    "CREATE INDEX IF NOT EXISTS ix_incidents_assigned_to_user_id "
    "ON incidents (assigned_to_user_id)",
    "CREATE INDEX IF NOT EXISTS ix_incidents_duplicate_of_incident_id "
    "ON incidents (duplicate_of_incident_id)",
    "CREATE INDEX IF NOT EXISTS ix_incidents_created_at_desc "
    "ON incidents (created_at DESC)",
    "CREATE INDEX IF NOT EXISTS ix_incidents_status_created_at "
    "ON incidents (status, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS ix_incidents_service_status "
    "ON incidents (service_name, status)",
    "CREATE TABLE IF NOT EXISTS incident_comments ("
    "id UUID PRIMARY KEY,"
    "incident_id UUID NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,"
    "author_user_id UUID NOT NULL REFERENCES users(id),"
    "author_name VARCHAR(100) NOT NULL,"
    "body TEXT NOT NULL,"
    "created_at TIMESTAMPTZ NOT NULL)",
    "CREATE INDEX IF NOT EXISTS ix_incident_comments_incident_created "
    "ON incident_comments (incident_id, created_at)",
    "CREATE TABLE IF NOT EXISTS post_incident_reviews ("
    "id UUID PRIMARY KEY,"
    "incident_id UUID NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,"
    "content TEXT NOT NULL,"
    "model_name VARCHAR(100) NOT NULL,"
    "generated_by VARCHAR(100) NOT NULL,"
    "grounding_status VARCHAR(30) NOT NULL DEFAULT 'unverified',"
    "created_at TIMESTAMPTZ NOT NULL)",
    "CREATE INDEX IF NOT EXISTS ix_post_incident_reviews_incident_created "
    "ON post_incident_reviews (incident_id, created_at DESC)",
    "CREATE TABLE IF NOT EXISTS on_call_schedules ("
    "id UUID PRIMARY KEY,"
    "service_name VARCHAR(100) NOT NULL,"
    "engineer_user_id UUID NOT NULL REFERENCES users(id),"
    "engineer_name VARCHAR(100) NOT NULL,"
    "starts_at TIMESTAMPTZ NOT NULL,"
    "ends_at TIMESTAMPTZ NOT NULL,"
    "created_at TIMESTAMPTZ NOT NULL)",
    "CREATE INDEX IF NOT EXISTS ix_on_call_schedules_service_window "
    "ON on_call_schedules (service_name, starts_at, ends_at)",
    "CREATE EXTENSION IF NOT EXISTS pg_trgm",
    "CREATE INDEX IF NOT EXISTS ix_incidents_title_trgm "
    "ON incidents USING gin (lower(title) gin_trgm_ops)",
    "CREATE INDEX IF NOT EXISTS ix_incidents_description_trgm "
    "ON incidents USING gin (lower(description) gin_trgm_ops)",
    "CREATE INDEX IF NOT EXISTS ix_incidents_service_name_trgm "
    "ON incidents USING gin (lower(service_name) gin_trgm_ops)",
]

PGVECTOR_EXTENSION = """
DO $$
BEGIN
    CREATE EXTENSION IF NOT EXISTS vector;
EXCEPTION
    WHEN OTHERS THEN
        RAISE NOTICE 'pgvector extension unavailable';
END
$$;
"""


def _embedding_dimension() -> int:
    """Dimension for the pgvector column, matching the runtime setting."""

    try:
        dimension = int(os.getenv("GEMINI_EMBEDDING_DIMENSION", "768"))
    except ValueError:
        dimension = 768

    return dimension if dimension > 0 else 768


PGVECTOR_TABLE = f"""
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_extension WHERE extname = 'vector'
    ) THEN
        EXECUTE '
            CREATE TABLE IF NOT EXISTS incident_embeddings (
                incident_id UUID PRIMARY KEY
                    REFERENCES incidents(id) ON DELETE CASCADE,
                embedding vector({_embedding_dimension()}) NOT NULL,
                model_name VARCHAR(100) NOT NULL,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
        ';
        EXECUTE '
            CREATE INDEX IF NOT EXISTS ix_incident_embeddings_hnsw
            ON incident_embeddings USING hnsw
            (embedding vector_cosine_ops)
        ';
    END IF;
END
$$;
"""


def upgrade() -> None:
    bind = op.get_bind()

    for statement in STATEMENTS:
        bind.exec_driver_sql(statement)

    bind.exec_driver_sql(PGVECTOR_EXTENSION)
    bind.exec_driver_sql(PGVECTOR_TABLE)


def downgrade() -> None:
    bind = op.get_bind()
    bind.exec_driver_sql("DROP TABLE IF EXISTS incident_embeddings")
    bind.exec_driver_sql("DROP TABLE IF EXISTS on_call_schedules")
    bind.exec_driver_sql("DROP TABLE IF EXISTS post_incident_reviews")
    bind.exec_driver_sql("DROP TABLE IF EXISTS incident_comments")
    bind.exec_driver_sql("DROP INDEX IF EXISTS ix_incidents_title_trgm")
    bind.exec_driver_sql(
        "DROP INDEX IF EXISTS ix_incidents_description_trgm"
    )
    bind.exec_driver_sql(
        "DROP INDEX IF EXISTS ix_incidents_service_name_trgm"
    )
    bind.exec_driver_sql(
        "ALTER TABLE incidents DROP COLUMN IF EXISTS duplicate_of_incident_id"
    )
    bind.exec_driver_sql(
        "ALTER TABLE incidents DROP COLUMN IF EXISTS assigned_to_user_id"
    )
