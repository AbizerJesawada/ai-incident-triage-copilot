-- Assignment, comments, deduplication, post-incident reviews, on-call, and
-- indexes for the server-side incident search.

ALTER TABLE incidents
    ADD COLUMN IF NOT EXISTS assigned_to_user_id UUID REFERENCES users(id);

ALTER TABLE incidents
    ADD COLUMN IF NOT EXISTS duplicate_of_incident_id UUID
    REFERENCES incidents(id);

CREATE INDEX IF NOT EXISTS ix_incidents_assigned_to_user_id
    ON incidents (assigned_to_user_id);

CREATE INDEX IF NOT EXISTS ix_incidents_duplicate_of_incident_id
    ON incidents (duplicate_of_incident_id);

CREATE INDEX IF NOT EXISTS ix_incidents_created_at_desc
    ON incidents (created_at DESC);

CREATE INDEX IF NOT EXISTS ix_incidents_status_created_at
    ON incidents (status, created_at DESC);

CREATE INDEX IF NOT EXISTS ix_incidents_service_status
    ON incidents (service_name, status);

CREATE TABLE IF NOT EXISTS incident_comments (
    id UUID PRIMARY KEY,
    incident_id UUID NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    author_user_id UUID NOT NULL REFERENCES users(id),
    author_name VARCHAR(100) NOT NULL,
    body TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_incident_comments_incident_created
    ON incident_comments (incident_id, created_at);

CREATE TABLE IF NOT EXISTS post_incident_reviews (
    id UUID PRIMARY KEY,
    incident_id UUID NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    content TEXT NOT NULL,
    model_name VARCHAR(100) NOT NULL,
    generated_by VARCHAR(100) NOT NULL,
    grounding_status VARCHAR(30) NOT NULL DEFAULT 'unverified',
    created_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_post_incident_reviews_incident_created
    ON post_incident_reviews (incident_id, created_at DESC);

CREATE TABLE IF NOT EXISTS on_call_schedules (
    id UUID PRIMARY KEY,
    service_name VARCHAR(100) NOT NULL,
    engineer_user_id UUID NOT NULL REFERENCES users(id),
    engineer_name VARCHAR(100) NOT NULL,
    starts_at TIMESTAMPTZ NOT NULL,
    ends_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_on_call_schedules_service_window
    ON on_call_schedules (service_name, starts_at, ends_at);

-- Trigram indexes make the case-insensitive substring search in
-- /incidents/page index-assisted instead of a sequential scan.
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE INDEX IF NOT EXISTS ix_incidents_title_trgm
    ON incidents USING gin (lower(title) gin_trgm_ops);

CREATE INDEX IF NOT EXISTS ix_incidents_description_trgm
    ON incidents USING gin (lower(description) gin_trgm_ops);

CREATE INDEX IF NOT EXISTS ix_incidents_service_name_trgm
    ON incidents USING gin (lower(service_name) gin_trgm_ops);
