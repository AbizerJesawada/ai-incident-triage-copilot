CREATE TABLE IF NOT EXISTS briefing_snapshots (
    id UUID PRIMARY KEY,
    incident_id UUID NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    model_name VARCHAR(100) NOT NULL,
    briefing TEXT NOT NULL,
    evidence_sources_json TEXT NOT NULL,
    unsupported_reference_ids_json TEXT NOT NULL,
    grounding_status VARCHAR(30) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_briefing_snapshots_incident_id
    ON briefing_snapshots (incident_id);
