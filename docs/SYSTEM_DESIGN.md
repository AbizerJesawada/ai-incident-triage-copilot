# System Design — AI Incident Triage Copilot

This document describes the system as it is actually built, verified against the
repository at commit `b3c5f36`. It is written for an engineer evaluating the
project: architecture, data model, ML and LLM subsystems, failure modes, and the
honest limits of the current deployment.

---

## 1. Overview

An incident triage copilot for small engineering teams. When an incident is
reported, the system:

1. Predicts **category** and **severity** with a trained ML classifier,
2. Routes the incident to a triage tier using a confidence threshold,
3. Correlates it with recent change events (deploys, config changes, flags),
4. Produces an LLM-generated triage briefing and root-cause hypothesis,
5. Suggests remediations from a **fix memory** of past verified resolutions,
6. Finds **similar past incidents** via pgvector semantic search,
7. Tracks SLA breach, SLO burn, and on-call schedules,
8. Notifies engineers in-app and through Slack.

**The controlling design constraint is that the AI never acts autonomously.**
It classifies, correlates, drafts, and recommends. Only a human resolves
incidents, applies remediations, merges duplicates, or pages anyone. There is
no code path that mutates an incident's resolution state or contacts a person
without an explicit engineer action.

| | |
|---|---|
| Stack | FastAPI + SQLAlchemy + PostgreSQL (pgvector), React (Vite), scikit-learn, Gemini |
| Size | ~10k lines of backend Python plus the React frontend, 14 tables, 52 API paths (35 GET), 102 backend tests |
| Deployment | Single Docker container on Render free tier + Render Postgres + Render Redis |
| Portability | The same image runs locally via Docker Compose with an in-memory rate limiter |

---

## 2. Goals and non-goals

**Goals**

- Reduce time-to-context for an on-call engineer: what broke, how badly, what
  changed recently, what fixed it last time.
- Be correct and auditable before being autonomous: every LLM generation is
  logged with the model that produced it.
- Degrade gracefully: every external dependency (Gemini, Redis, pgvector)
  has a deterministic fallback path.
- Run within free-tier budgets, with documented cold-start behavior.

**Non-goals (deliberate)**

- Auto-resolving incidents, auto-applying remediations, or auto-paging.
- Multi-region or high-availability deployment.
- Real-time streaming telemetry ingestion; the unit of input is a reported
  incident, not a metrics stream.

---

## 3. Constraints

| Constraint | Consequence in design |
|---|---|
| Human-in-control (hard requirement) | AI output is advisory; mutating actions require authenticated engineer endpoints |
| Free-tier hosting (Render) | Single instance, sleeps after ~15 min, pre-deploy commands are skipped — so migrations run in the container start command |
| Free-tier Gemini | Bounded retries with model fallback; deterministic rule-based fallback if the key is absent or the provider is down |
| Single container | Migrations, static artifacts, and the API live in one image; the model artifact is committed so builds are self-contained |

---

## 4. High-level architecture

```mermaid
flowchart LR
    subgraph Client
        SPA["React SPA<br/>(Vite build, served statically)"]
    end

    subgraph Render["Render (free tier)"]
        API["FastAPI container<br/>uvicorn + alembic on start"]
        PG[("PostgreSQL 16<br/>+ pgvector")]
        RD[("Redis<br/>rate limiter")]
    end

    subgraph External
        GEM["Gemini API<br/>gemini-3.5-flash → -flash-lite"]
        EMB["gemini-embedding-001<br/>768 dims"]
        SLACK["Slack Web API<br/>+ events endpoint"]
    end

    SPA -->|"HTTPS, JWT bearer"| API
    API --> PG
    API --> RD
    API --> GEM
    API --> EMB
    API <--> SLACK

    subgraph Offline["Offline (one-off commands)"]
        TRN["train → calibrate →<br/>evaluate → promote"]
        SEED["seed_demo / e2e_seed"]
    end

    TRN -->|"joblib artifact<br/>(committed)"| API
    SEED --> PG
```

Everything is a single FastAPI process. There are no queues, workers, or
scheduled jobs inside the app; work that would need them (correlation refresh,
notifications) happens synchronously in request handlers, which is acceptable
at demo scale and is revisited in §15.

---

## 5. Incident lifecycle (the main flow)

```mermaid
sequenceDiagram
    participant E as Engineer
    participant API as FastAPI
    participant ML as ml_classifier
    participant ER as escalation_router
    participant LLM as llm_service
    participant DB as PostgreSQL

    E->>API: POST /incidents {title, description, service}
    API->>ML: predict_incident(text)
    ML-->>API: category + calibrated severity + confidences
    API->>ER: route_incident(severity, confidences)
    ER-->>API: tier (standard / high / uncertain / critical)
    API->>DB: INSERT incident (predicted fields, route, sla_deadline)
    API-->>E: 201 incident

    E->>API: GET /incidents/{id}/briefing
    API->>DB: load incident + correlations + similar incidents + fix memory
    API->>LLM: generate briefing (tiered model)
    LLM-->>API: markdown briefing
    API->>DB: log generation (llm_generation_logs)
    API-->>E: briefing (snapshot saved on request)
```

Key points in this flow:

- **Severity is cost-sensitive, not argmax.** `severity_calibration.py`
  converts class probabilities into the lowest-expected-cost severity using an
  asymmetric cost matrix — under-estimating severity costs more than
  over-estimating it. A `critical`-ish prediction is never silently demoted.
- **Guardrails override the model.** `severity_guardrail_service.py` bumps the
  prediction when impact phrases appear (e.g. "all customers affected"),
  regardless of model confidence.
- **Escalation routing** (`escalation_router.py`): confidence below **0.70** on
  either head forces `uncertain_escalation`; predicted `critical` forces
  mandatory review; only confident non-high incidents take the standard path.

---

## 6. Backend components

All backend logic lives in `backend/app/`; `main.py` holds the FastAPI routes
and delegates to service modules:

| Module | Responsibility |
|---|---|
| `main.py` | 51 routes, request/response schemas wiring, pagination, auth dependencies |
| `models.py` | 13 SQLAlchemy tables (§7) |
| `schemas.py` | Pydantic request/response models — every enum is validated at the boundary |
| `ml_classifier.py` | Loads the committed joblib bundle (cached), predicts category + severity |
| `severity_calibration.py` | Cost-matrix severity decision from probabilities |
| `severity_guardrail_service.py` | Impact-phrase overrides on severity |
| `escalation_router.py` | Confidence/severity → triage tier |
| `correlation_service.py` | Scored incident ↔ change-event correlation (§10) |
| `similar_incident_service.py` | Semantic (pgvector) or TF-IDF similar-incident lookup |
| `semantic_search_service.py` | Embedding cache, model/dimension handling, pgvector index |
| `fix_memory_service.py` | Store verified resolutions; reuse them as remediation suggestions |
| `triage_service.py`, `services.py` | Incident creation, triage assembly, resolution flow |
| `llm_service.py` | Gemini calls with bounded retries + model fallback (§9) |
| `notification_service.py` | In-app notifications (created synchronously); Slack delivery is queued to the background worker |
| `task_queue.py` | Database-backed job queue + in-process worker thread; retries with squared backoff, dead-letters after `max_attempts` |
| `slack_service.py`, `slack_event_service.py` | Slack posting (strict path for the queue, advisory wrapper for inline use) + inbound event verification |
| `sla_service.py`, `analytics_service.py` | SLA breach detection, SLO burn-rate, analytics |
| `auth_service.py`, `auth_dependencies.py` | JWT auth, roles (`engineer`, `admin`), route guards |
| `rate_limit.py` | Token-bucket limiter — Redis when configured, in-memory otherwise |
| `config.py` | Environment validation; fails fast in production on unsafe JWT secrets |
| `database.py` | Engine + session factory |

**Deterministic fallback chain** (each step degrades, never crashes):

1. Gemini unavailable/no key → rule-based triage text built from ML prediction,
   correlations, and fix memory.
2. pgvector or embedding model unavailable → TF-IDF cosine similarity.
3. Redis unavailable → in-memory rate limiter (single-instance only).
4. Model artifact missing → startup check fails fast (`/ready` reports it).

---

## 7. Data model

13 ORM-managed tables plus `incident_embeddings` (created and managed by raw
SQL in migration `0002_workflow_search`, so it has no SQLAlchemy model); 14
tables total.

```mermaid
erDiagram
    users ||--o{ incidents : "reports / assigns"
    incidents ||--o{ incident_change_correlations : ""
    change_events ||--o{ incident_change_correlations : ""
    incidents ||--o{ incident_comments : ""
    incidents ||--o{ incident_reviews : "correction feedback"
    incidents ||--o{ remediation_recommendations : ""
    incidents ||--o{ llm_generation_logs : ""
    incidents ||--o{ briefing_snapshots : ""
    incidents ||--o{ post_incident_reviews : ""
    incidents ||--o{ fix_memory_reuses : ""
    incidents ||--o{ engineer_notifications : ""
    incidents ||--o{ incident_embeddings : "embeds"
    on_call_schedules ||--o{ incidents : "routes to"

    incidents {
        uuid id PK
        string title
        text description
        string service_name
        string status "open|acknowledged|resolved"
        string severity "reported"
        string predicted_category
        string predicted_severity
        string triage_route
        timestamptz sla_deadline
        timestamptz resolved_at
        string source "api|demo|slack|seed"
    }
    change_events {
        uuid id PK
        string service_name
        enum event_type "deployment|configuration_change|feature_flag"
        timestamptz occurred_at
    }
    incident_change_correlations {
        uuid incident_id FK
        uuid change_event_id FK
        float score
        text reason
    }
    incident_embeddings {
        uuid incident_id FK
        string model
        vector embedding "768"
    }
```

Notes:

- **`incident_embeddings`** is an optional side table (requires pgvector). It
  is keyed by `(incident_id, model)` so changing embedding models re-embeds
  instead of mixing incompatible vectors. The column dimension is fixed at
  migration time from `GEMINI_EMBEDDING_DIMENSION` (default 768); the service
  reads the stored dimension back at runtime and falls back to TF-IDF if it
  cannot match, rather than failing inserts.
- **`incident_reviews`** stores engineer corrections (was the category/severity
  right?). This is the feedback source for retraining (§8).
- **`llm_generation_logs`** records prompt type, model used, latency, and token
  counts for every generation — the audit trail for all AI output.
- **`source`** on incidents distinguishes demo/seed data from real reports;
  the demo seeder can clean up after itself by source.

---

## 8. ML subsystem

**Model.** Two TF-IDF pipelines in one joblib bundle
(`incident_classifier.joblib`, ~110 KB, committed so the Docker build is
self-contained): **LogisticRegression** for category and a **calibrated
LinearSVC** for severity, both seeded at `random_state=42` with a stratified
25% holdout. `joblib.load` is cached per process.

**Training pipeline** (offline, one command each, candidate → promotion model):

```mermaid
flowchart LR
    A[sample-data/incidents_training.csv<br/>+ engineer feedback CSV] --> B[train_incident_classifier.py<br/>stratified split, seed 42]
    B --> C[candidate artifact + metadata]
    C --> D[calibrate_severity_thresholds.py<br/>cost matrix]
    C --> E[evaluate_incident_classifier.py<br/>held-out eval CSV]
    C --> F[compare_incident_models.py]
    D & E & F --> G[human reviews metrics]
    G --> H[promote_candidate_model.py<br/>candidate → active]
    H --> A2[incidents resolved via API<br/>become feedback rows]
    A2 -.->|next retrain| A
```

- **Provenance is tracked in metadata**: dataset path, base/feedback row
  counts, trained/promoted timestamps, per-head metrics, and the exact
  artifact paths. Evaluation resolves dataset and model from container paths
  with clean-checkout fallbacks (`sample-data/`, `backend/artifacts/`), so the
  eval command works on a fresh clone.
- **Current honest metrics** (synthetic data, 50 train / 16 eval rows):
  category 0.6154 on the training holdout and 1.0 on the held-out eval set;
  severity **0.1538 / 0.25**. Severity is the weak head — which is exactly why
  the system routes on *low confidence* and keeps humans in the loop instead
  of trusting the number.
- **Feedback loop:** every engineer correction via `/incidents/{id}/reviews`
  is stored; `export_feedback_training_data.py` turns verified resolutions into
  training rows. Retraining is manual and human-approved (§2).

---

## 9. LLM subsystem

`llm_service.py` wraps Gemini with production-shaped discipline:

- **Model tiering:** the escalation router picks `strong` or `standard` tier;
  the service maps tiers to `gemini-3.5-flash` (primary) and
  `gemini-3.5-flash-lite` (fallback).
- **Bounded retries:** up to 2 attempts per model on transient errors
  (429/500/502/503/504, transport errors, timeouts) with 1 s initial backoff,
  then failover to the fallback model.
- **25 s request timeout** per call; the frontend client allows 120 s because
  real Gemini calls measured 37–46 s under load.
- **Audit:** every generation writes a `llm_generation_logs` row with the
  *actual* model that answered, not the configured default.
- **Deterministic fallback:** with no key or a total provider outage, briefings
  and root-cause hypotheses are assembled from the ML prediction, correlations,
  and fix memory — rule-based markdown, clearly not LLM output.

LLM surfaces: triage briefing (snapshot saved for history), root-cause
hypothesis, remediation recommendations, post-incident review drafts,
duplicate-merge summaries.

---

## 10. Correlation engine

When change events exist for the same service within ±30 minutes of incident
creation, each pair is scored and persisted to `incident_change_correlations`:

```
score = 0.40                                    # same service (base)
      + timing bonus                            # ≤5 min: +0.45
                                                # ≤15 min: +0.30
                                                # ≤30 min: +0.15
      + type bonus                              # deployment +0.10
                                                # config change +0.08
                                                # feature flag +0.05
capped at 0.99
```

A human-readable `reason` string is built from the same rules, so the UI can
explain *why* a change is suspected. The design is deliberately a transparent
weighted heuristic — auditable and tunable — rather than an opaque model,
because "which deploy broke this" must be explainable to the on-call engineer.

---

## 11. Workflow and reliability features

- **Deduplication:** similar incidents are compared on creation; an explicit
  engineer action merges a candidate into the canonical incident (history is
  preserved, the duplicate is marked merged).
- **SLA:** deadlines set from severity at creation; `/incidents/sla/breached`
  and analytics endpoints expose burn.
- **SLO:** `SLO_BUDGET_PERCENT` (default 10) drives an error-budget burn-rate
  table on `/analytics/sla-burn`.
- **On-call:** `on_call_schedules` with rotation; escalation targets resolve
  through it.
- **Notifications:** in-app with unread counts, single read, bulk read-all;
  Slack delivery when configured (bot token + channel, inbound events
  verified by signing secret). The in-app row is created synchronously in the
  incident-creation transaction, so unread counts are exact; the Slack HTTP
  call is delivered by the background job queue with retries, because a
  network call inside intake must never block or fail incident creation.
- **Fix memory:** resolving an incident with a verified fix stores it; future
  similar incidents surface "last time this was fixed by X" with reuse counts.
- **Briefing history:** snapshots are saved so an engineer can compare what
  the copilot believed at different points in the incident.

---

## 12. Frontend

Single-page React app (Vite, ~247 KB / 72 KB gzip), served as static assets by
Render's static hosting. `src/api.js` is the single API client and owns:

- **Auth:** JWT bearer, role-aware UI.
- **Cold-start UX:** on connection failure it retries reads with backoff and
  shows "The demo API may be waking up — wait a minute and try again."
- **Write-safety:** only idempotent methods and `/auth/login` are retried
  after network/gateway/timeout errors. A lost write response produces "This
  action was not retried — check whether it was applied", because a retried
  non-idempotent write could duplicate.

Polling (not websockets) keeps the state simple; refresh intervals are modest
to respect free-tier CPU.

---

## 13. Deployment topology

```mermaid
flowchart TB
    subgraph GitHub
        REPO["main branch<br/>(b3c5f36)"]
        CI["CI: pytest 84 + postgres service"]
        KA["keepalive.yml<br/>cron every 10 min → /health"]
    end

    subgraph Render
        API["incident-copilot-api<br/>Docker, free tier"]
        FE["incident-copilot-frontend<br/>static"]
        PG[("Postgres free<br/>expires 2027-01-05")]
        RD[("Redis free")]
    end

    REPO -->|push| CI
    REPO -->|autodeploy commit| API
    REPO -->|autodeploy commit| FE
    KA -.->|ping| API
    API --> PG
    API --> RD
```

- **Migrations run in the container start command** (`alembic upgrade head &&
  uvicorn ...`) because Render's free tier skips `preDeployCommand` entirely
  ("Commands can only run on paid instance types"). The command is idempotent;
  on a paid plan with a real pre-deploy step it becomes a no-op at boot.
- **CI** runs the full test suite against a pgvector Postgres service
  container on every push/PR; it is green on the current HEAD.
- **Keep-warm:** a cron pings `/health` every 10 minutes (~730 of 750 free
  instance-hours), plus a local scheduled automation. Scheduled GitHub runs are
  best-effort; the client's wake-up banner covers the gaps.
- **Postgres expiry:** the free database expires 2027-01-05; a reminder
  automation is scheduled for 2026-12-20, and the export/restore runbook is in
  `docs/DEPLOYMENT.md`.

---

## 14. Security

- **Auth:** JWT (PyJWT) with `JWT_SECRET_KEY` validated at startup — production
  refuses known-insecure values and fails fast. Two roles: `engineer` (day-to-day
  triage) and `admin` (user/secrets management).
- **Rate limiting:** token-bucket per identity; Redis-backed in production,
  in-memory locally.
- **Slack:** inbound events verified with the signing secret.
- **Secrets:** never committed; `.env.example` documents every variable;
  `docs/DEPLOYMENT.md` instructs rotating anything that has appeared in logs.
- **Input validation:** Pydantic schemas on every write; enums enforced at the
  boundary (a seeder bug that wrote an invalid `event_type` was fixed at the
  schema level plus a data repair migration, so it cannot recur).

---

## 15. Failure modes and mitigations

| Failure | Behavior | Mitigation |
|---|---|---|
| Gemini down / no key | Briefings still render | Deterministic rule-based fallback; generation logged as fallback |
| Gemini transient 5xx | Delay, not failure | 2 retries/model → fallback model |
| pgvector missing | Similar-incident search degrades | TF-IDF cosine path (documented as expected, not an outage) |
| Embedding dimension mismatch | Inserts would fail | Service reads stored dimension; degrades to TF-IDF instead of failing |
| Redis down | Rate limiter loses shared state | In-memory limiter (per-process); `/ready` reports limiter health |
| Slack delivery fails | Alert delayed, not lost | Queued job retries with squared backoff (5 s → 300 s cap), dead-letters after `max_attempts`; `/ready` reports queue counters |
| Instance asleep (free tier) | 30–60 s first request | Keep-warm cron + client wake-up banner + read retries |
| Migration failure at deploy | New instance won't serve | Fails fast instead of serving against mismatched schema (intentional) |
| Lost write response | Possible duplicate on retry | Frontend refuses to auto-retry non-idempotent writes |
| Model artifact missing | Startup readiness fails | `/ready` reports `model_artifact.ok=false`; deploy rolls back |

---

## 16. Scaling path (what changes at real scale)

The current single-process design is honest about its ceiling. In order of
when it would bite:

1. **Extract async work** — ✅ **done** (2026-12-09): Slack delivery of review
   alerts moved to a database-backed queue drained by an in-process worker
   thread (`task_queue.py`, migration `0004_background_jobs`). The in-app
   notification row stays synchronous so unread counts are exact, and
   correlation refresh stays synchronous because it is pure local DB work
   that the UI reads immediately. The service modules were already
   session-scoped and side-effect-local, so the seam existed.
2. **Postgres → managed instance types** — partially done at code level
   (2026-12-09): `pool_pre_ping` and configurable pool sizing
   (`DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT`,
   `DB_POOL_RECYCLE_SECONDS`) recover dropped connections silently. Managed
   instance types and pgbouncer remain a cost decision.
3. **Model serving** — ✅ **partially done** (2026-12-09): promotions are
   recorded in a `model_registry` table (migration `0006`) with version,
   artifact filename, provenance metrics, and timestamps; previous versions
   are retired and re-promotion is idempotent. `/ml/model-metadata` reports
   the registry version. The joblib file remains the load mechanism; moving
   artifacts to object storage remains a paid-tier decision.
4. **Observability** — ✅ **done at code level** (2026-12-09): generation
   logs carry a `surface` tag (migration `0005`) and
   `GET /llm-operations/summary` aggregates per-model and per-surface call
   counts, success/fallback rates, latency (avg/p95), token spend, and
   grounding quality; the engineer workspace renders an AI-usage panel from
   it. Real dashboards remain a future addition.
5. **Webhooks instead of polling** — not implementable on the free tier (no
   push infrastructure); polling remains, with the wake-up banner covering
   cold starts.

None of these require rewriting the domain logic; they are infrastructure
changes around it.

---

## 17. Known limitations

- **Severity prediction is weak** (0.15–0.25 on holdout/eval). The system is
  designed around this (confidence routing, guardrails, human review) rather
  than pretending otherwise.
- **Training data is synthetic.** Metrics describe a 50/16-row toy dataset;
  meaningful numbers require ~20 anonymized, engineer-confirmed incidents
  (feedback collection is built and waiting).
- **Free-tier reliability:** cold starts, single instance, no HA; Postgres
  expires 2027-01-05.
- **Small eval set:** the 1.0 category score on 16 rows is not a general
  accuracy claim.
- **`main.py` is now an assembly file** (211 lines: lifespan, middleware,
  router registration). The 59 routes live in eight domain routers under
  `app/routers/` (auth, incidents, analytics, reviews, investigation, ml,
  notifications, slack), with shared helpers in `api_shared.py`.

---

## 18. Verification summary (2026-12-08/09)

| Check | Result |
|---|---|
| Backend tests | 95 passed (incl. 11 queue tests) |
| Frontend lint + build | clean (246.82 kB / 72.08 kB gzip) |
| Browser E2E (8 flows) | all pass, no console problems |
| Local API GET routes | 34/34 OK |
| Production API GET routes | 34/34 OK; 102 incident sub-resource checks OK |
| Production severity filters | 4/8/4/1, 0 mismatches |
| Semantic search | gemini-embedding-001, 768 dims, all incidents embedded |
| CI | green at HEAD |
