# Fix Memory + Recurrence Radar

## The problem

Most incident tools stop when the incident is resolved. The resolution note
is written, the ticket closes, and the next engineer starts from zero when a
similar failure appears six weeks later.

Fix Memory turns every verified resolution into reusable operational memory.
It answers three questions before an engineer begins investigating:

1. Have we seen this problem before?
2. Is it a one-off repeat or a chronic issue?
3. What exactly fixed it last time?

The feature is deliberately advisory. It never executes remediation.

---

## User experience

When an engineer selects an incident, the workspace shows a **Recurrence Radar**
panel with:

- A `new`, `repeat`, or `chronic` label.
- A 0–100 recurrence risk score.
- The number of prior matches.
- The median time previous engineers needed to fix the issue.
- The strongest prior resolution, including resolver and date.
- Extracted checklist steps from the original resolution note.
- A **Use this fix** button that copies the known fix into the resolution form.
- A reuse counter for the current incident.
- A list of the next-best matching incidents.

The engineer still has to verify the fix and submit the resolution. Reuse is
recorded immediately so the team can measure whether organizational knowledge
is actually being used.

---

## Matching pipeline

```text
Target incident
  ├── title + description
  │       ↓
  │   TF-IDF vectorizer (unigrams + bigrams, English stop words)
  │       ↓
  │   Cosine similarity against resolved incidents
  │
  ├── same service?       +0.18
  ├── same predicted category? +0.10
  └── text similarity     ×0.72
          ↓
     match score
          ↓
  filter: similarity ≥ 0.08 and match score ≥ 0.18
          ↓
  top five matches
```

### Recurrence label

| Matches | Status | Interpretation |
|---:|---|---|
| 0 | `new` | Investigate as a fresh failure. |
| 1 | `repeat` | A known fix probably applies. |
| 2+ | `chronic` | The problem keeps returning; fix the cause. |

### Risk score

The score is a bounded heuristic, not a calibrated probability:

```text
base                         45
strong text match (≥ 0.55)  +15  (otherwise +10)
same service                + 8
additional matches          + 8 per match, capped at 3
final                       min(score, 100)
```

It is intentionally transparent so an engineer can see why an incident was
flagged.

### Step extraction

Resolution notes are split on newlines, semicolons, and sentence boundaries.
Bullets and numbering are removed, duplicates are discarded, and up to six
steps are returned. This gives the next engineer an actionable checklist
without needing another model call.

---

## API

### Get Fix Memory

```http
GET /incidents/{incident_id}/fix-memory
Authorization: Bearer <engineer-token>
```

Example response:

```json
{
  "incident_id": "3f2c...",
  "recurrence_status": "chronic",
  "recurrence_risk_score": 84,
  "recurrence_count": 2,
  "known_fix_available": true,
  "summary": "This incident matches 2 previously resolved incidents...",
  "known_fix": {
    "incident_id": "b81a...",
    "title": "Payment checkout outage after deployment",
    "service_name": "payment-api",
    "predicted_category": "application_error",
    "resolved_by": "Prior Engineer",
    "resolved_at": "2026-08-14T09:22:00Z",
    "resolution_note": "Rolled back deployment deploy-42 and restarted the payment worker.",
    "similarity_score": 0.71,
    "match_score": 0.762,
    "same_service": true,
    "same_category": true,
    "resolution_minutes": 35.0
  },
  "known_fix_steps": [
    "Rolled back deployment deploy-42.",
    "Restarted the payment worker."
  ],
  "matches": [],
  "median_resolution_minutes": 50.0,
  "reuse_count": 1,
  "previously_reused": true
}
```

The `matches` array is abbreviated above to keep the example readable. A real
response includes the known fix and up to four additional matches.

### Record a reuse

```http
POST /incidents/{incident_id}/fix-memory/reuse
Authorization: Bearer <engineer-token>
Content-Type: application/json

{
  "source_incident_id": "b81a..."
}
```

The operation is idempotent for the same incident pair. It stores the
engineer name and timestamp.

### Knowledge-reuse insights

```http
GET /fix-memory/insights
Authorization: Bearer <engineer-token>
```

Returns:

- total resolved incidents
- number of reusable fix memories
- coverage percentage
- total reuse events
- five most reused fixes

---

## Data model

```text
fix_memory_reuses
  id                 UUID primary key
  incident_id        UUID → incidents.id
  source_incident_id UUID → incidents.id
  engineer_name      VARCHAR(100)
  reused_at          TIMESTAMPTZ
  UNIQUE (incident_id, source_incident_id)
```

Fix Memory itself is computed from existing incident data. Only reuse events
need a new table, which keeps the feature easy to evaluate and roll back.

Migration: `backend/migrations/014_create_fix_memory_reuses.sql`.

---

## Security and safety

- Engineer-only endpoints; normal users cannot read internal resolutions.
- Source incidents must be resolved and must have a saved resolution note.
- An incident cannot reuse its own resolution.
- Reuse is idempotent, preventing metric inflation from double-clicks.
- No automatic remediation, rollback, deployment, or ticket closure.
- The known fix is advisory text, not an executable action.
- Low-confidence matches are filtered out instead of being shown as truth.

---

## Limitations

- TF-IDF matches wording, not semantics. A rewording with different vocabulary
  can be missed. A future pgvector embedding path should complement it.
- The risk score is heuristic and has not been calibrated against outcomes.
- Resolution notes are assumed to be accurate. Bad fixes become bad memories.
- The service currently loads resolved incidents from PostgreSQL per request;
  a larger deployment should cache vectors or use a vector index.
- The system does not prove causation between a fix and recovery.

---

## Why this is different

Similar-incident search returns a list of tickets. Fix Memory returns a
**verified operational action** with provenance, confidence, extracted steps,
and a measurable reuse trail. It also distinguishes a one-off repeat from a
chronic problem, which is the difference between applying a fix and fixing the
system that keeps producing the failure.

---

## Test coverage

`backend/tests/test_fix_memory_service.py` covers:

- recurring payment incidents returning a known fix
- unrelated incidents not being suggested
- empty memory guidance
- step extraction and deduplication
- signature normalization
- coverage and reuse insights

`backend/tests/test_fix_memory_api.py` covers:

- the Fix Memory endpoint returning a prior fix
- idempotent reuse recording
- normal users receiving `403`
