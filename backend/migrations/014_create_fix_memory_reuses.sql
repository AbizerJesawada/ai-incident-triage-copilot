-- Track when an engineer reuses a prior incident's verified resolution.
-- This table powers Fix Memory insights and knowledge-reuse metrics.

CREATE TABLE IF NOT EXISTS fix_memory_reuses (
    id UUID PRIMARY KEY,
    incident_id UUID NOT NULL
        REFERENCES incidents(id) ON DELETE CASCADE,
    source_incident_id UUID NOT NULL
        REFERENCES incidents(id) ON DELETE CASCADE,
    engineer_name VARCHAR(100) NOT NULL,
    reused_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fix_memory_reuse
        UNIQUE (incident_id, source_incident_id)
);

CREATE INDEX IF NOT EXISTS ix_fix_memory_reuses_incident_id
    ON fix_memory_reuses (incident_id);

CREATE INDEX IF NOT EXISTS ix_fix_memory_reuses_source_incident_id
    ON fix_memory_reuses (source_incident_id);
