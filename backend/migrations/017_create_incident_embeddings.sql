-- Optional pgvector storage for semantic retrieval.
--
-- The application also works with a PostgreSQL image that does not ship the
-- vector extension: this migration records a notice and skips the table.
-- Use the pgvector/pgvector:pg16 image to enable semantic search.

DO $$
BEGIN
    CREATE EXTENSION IF NOT EXISTS vector;
EXCEPTION
    WHEN OTHERS THEN
        RAISE NOTICE 'pgvector extension unavailable';
END
$$;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_extension WHERE extname = 'vector'
    ) THEN
        EXECUTE '
            CREATE TABLE IF NOT EXISTS incident_embeddings (
                incident_id UUID PRIMARY KEY
                    REFERENCES incidents(id) ON DELETE CASCADE,
                embedding vector(768) NOT NULL,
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
