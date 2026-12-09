# AI Incident Triage and Resolution Copilot

An agentic incident-response workspace for engineering teams. It classifies incoming incidents, routes risky predictions for human review, correlates incidents with recent changes, generates grounded briefings, and now reuses every verified resolution through a new **Fix Memory + Recurrence Radar** capability.

Built with FastAPI, React, PostgreSQL, scikit-learn, and Gemini, with human approval required for every consequential action.

[![CI](https://github.com/AbizerJesawada/ai-incident-triage-copilot/actions/workflows/ci.yml/badge.svg)](https://github.com/AbizerJesawada/ai-incident-triage-copilot/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

---

## Live demo

| | |
|---|---|
| **App** | <https://incident-copilot-frontend.onrender.com> |
| **API docs** | <https://incident-copilot-api.onrender.com/docs> |
| **Health** | <https://incident-copilot-api.onrender.com/health> |

**Demo engineer:** `demo@incident-copilot.dev` · password `Demo-password-1`

Sign in with the demo account to explore the engineer workspace, or create your
own account from the sign-in screen to report an incident as a user. The demo
data is seeded with `python scripts/seed_demo.py seed` inside the backend
container; `python scripts/seed_demo.py cleanup` removes it.

The app runs on a free Render instance that used to sleep after roughly 15
minutes of inactivity. A scheduled health ping (`.github/workflows/keepalive.yml`)
now keeps it warm, and the web client retries briefly and shows a "waking up"
banner if the instance is cold, so the first visit after a long idle period
never looks like a broken page.

## Screenshots

### Reporting an incident

![Incident report form with the service, description, and submit controls](docs/images/new-incident.png)

### Engineer workspace

![Engineer workspace with incident analytics, fix memory coverage, SLO burn rate, and the human review queue](docs/images/engineer-workspace.png)

### Incident detail

![Incident detail with timeline notes, change correlation, review controls, and resolution form](docs/images/incident-detail.png)

### Fix Memory and Recurrence Radar

![Recurrence radar matching a prior resolution, with the known fix and extracted checklist steps](docs/images/fix-memory.png)

### Human review queue

![Review queue listing low-confidence predictions that need an engineer decision](docs/images/review-queue.png)

### Reliability

![SLO burn rate per service and the on-call schedule](docs/images/reliability.png)

---

## Why this project exists

Incident response usually breaks in the same three places:

1. **Triage is inconsistent.** Severity depends on who is on call and how the report is worded.
2. **Context is scattered.** Deployments, feature flags, past incidents, and runbooks live in different tools.
3. **Knowledge leaks away.** The fix is written once in a closing note, then rediscovered months later by another engineer.

This project treats incident response as a closed learning loop:

```text
Report → Predict → Route → Correlate → Investigate → Resolve → Remember → Reuse
```

The last two steps are powered by Fix Memory.

For the full architecture — components, data model, ML and LLM subsystems,
correlation scoring, failure modes, and the scaling path — see
[docs/SYSTEM_DESIGN.md](docs/SYSTEM_DESIGN.md).

---

## Feature highlights

### Triage and routing
- TF-IDF + Logistic Regression incident classifier for category and severity.
- Confidence scores for every prediction.
- Safety guardrail that overrides unsafe low-severity predictions when critical phrases are detected.
- Confidence-based router: critical, uncertain, high-priority, or standard triage.
- SLA deadlines derived from predicted severity, with `on_track`, `at_risk`, `breached`, and `resolved` states.

### Investigation support
- Temporal correlation with deployments, configuration changes, and feature flags.
- Root-cause hypotheses built only from changes that happened before the incident.
- Similar-incident search using TF-IDF cosine similarity.
- Grounded Gemini briefings with evidence citations and unsupported-reference detection.
- One-click briefings in the incident workspace, with a visible grounding badge and a clear note when no evidence is attached.
- Briefing history keeps every generated snapshot so engineers can compare earlier summaries.
- Generated remediation recommendations that always require engineer approval.
- LLM observability: model, grounding status, latency, and token counts.

### New: Fix Memory + Recurrence Rada
- Every resolved incident with a resolution note becomes reusable memory.
- The API finds prior resolutions that match the current incident.
- A recurrence risk score and `new` / `repeat` / `chronic` label are returned.
- The strongest prior fix is shown with its original resolver, date, similarity score, and extracted checklist steps.
- Engineers can copy the known fix into the resolution note with one click.
- Every reuse is recorded for knowledge-reuse analytics.
- The dashboard shows fix-memory coverage and the most reused fixes.

See [docs/FIX_MEMORY.md](docs/FIX_MEMORY.md) for the scoring model, API contract, and design guardrails.

### Operations and access control
- JWT authentication with `user` and `engineer` roles.
- Users can report incidents and see only their own reports.
- Engineers can investigate, review, resolve, and access internal evidence.
- Engineer workspace includes a human review queue, a review form with corrected severity/category, and review history.
- Engineer notification bell with unread count, a recent-notification inbox, and per-item navigation to the incident.
- Incident list pagination is server-side: search, status, severity, service, and SLA filters run in the API, with total counts and a service facet.
- Approving or rejecting a review removes the incident from the queue; “needs investigation” keeps it open.
- Incident analytics: open/resolved counts, SLA states, severity mix, service load, and average resolution time.
- Engineer notifications stored in PostgreSQL.
- Slack review alerts and `eyes` reaction acknowledgement.
- Immutable-style audit trail through reviews, recommendation decisions, and timestamps.

---

## Architecture

```mermaid
flowchart LR
    U[User / Engineer] -->|React SPA| API[FastAPI API]
    API --> DB[(PostgreSQL)]
    API --> ML[TF-IDF Classifier]
    API --> FM[Fix Memory Engine]
    API --> COR[Change Correlation]
    API --> LLM[Gemini Briefing]
    API --> SLA[SLA + Escalation]
    API --> NOTIF[Notifications]
    NOTIF --> SLACK[Slack]
    FM --> DB
    COR --> DB
```

### Request flow

```text
POST /incidents
  ├── ML predicts category + severity
  ├── Severity guardrail checks impact phrases
  ├── Router decides whether review is mandatory
  ├── Same-service changes are correlated
  ├── SLA deadline is assigned
  └── Incident is stored with full triage evidence

GET /incidents/{id}/fix-memory
  ├── Load resolved incidents with saved fixes
  ├── Score text similarity + service/category match
  ├── Detect repeat or chronic recurrence
  ├── Extract reusable steps from the best resolution
  └── Return evidence without executing any action
```

---

## Quick start

### Prerequisites
- Docker Desktop with Docker Compose
- Node.js 20+ for the React frontend

### 1. Create local settings

```bash
cp .env.example .env
```

Set at least:

```env
POSTGRES_DB=incident_copilot
POSTGRES_USER=incident_user
POSTGRES_PASSWORD=change-me
POSTGRES_HOST=postgres
POSTGRES_PORT=5432
JWT_SECRET_KEY=replace-with-a-long-random-value
```

Generate a strong JWT key:

```bash
openssl rand -hex 32
```

### 2. Start the backend and database

```bash
docker compose up --build -d
docker compose ps
```

Apply migrations (safe to re-run; fresh databases can also use this instead of the numbered SQL files):

```bash
docker compose run --rm backend alembic upgrade head
```

Open:

- API docs: <http://localhost:8000/docs>
- Health check: <http://localhost:8000/health>
- Readiness (DB, model, limiter, briefings, Slack): <http://localhost:8000/ready>
- Dashboard shortcut: <http://localhost:8000/dashboard> (redirects to the React app)

### 3. Start the React frontend

```bash
cd frontend
npm ci
npm run dev
```

Open <http://localhost:5173>.

The frontend uses `VITE_API_BASE_URL` (default: `http://localhost:8000`).

### 4. Create an engineer account

Public registration creates a normal `user`. To create an engineer:

```bash
docker compose run --rm backend python scripts/create_engineer.py
```

Follow the prompts in the script.

### 5. Stop services without deleting data

```bash
docker compose down
```

Do **not** use `docker compose down -v` unless you intentionally want to delete the database volume.

---

## Environment variables

| Variable | Required | Purpose |
|---|---|---|
| `POSTGRES_DB` | Yes | Database name. |
| `POSTGRES_USER` | Yes | Database user. |
| `POSTGRES_PASSWORD` | Yes | Database password. |
| `POSTGRES_HOST` | Yes | Database host (`postgres` in Compose). |
| `POSTGRES_PORT` | Yes | Database port. |
| `DATABASE_URL` | No | Full SQLAlchemy URL; overrides the `POSTGRES_*` values. |
| `JWT_SECRET_KEY` | Yes | Signs bearer tokens. Never commit it. |
| `FRONTEND_ORIGINS` | No | Comma-separated CORS origins. Defaults to local Vite + the Render frontend. |
| `FRONTEND_URL` | No | Destination for the `/dashboard` shortcut. |
| `GEMINI_API_KEY` | No | Enables grounded LLM briefings, PIRs, and embeddings. |
| `GEMINI_MODEL` | No | Gemini model name. |
| `SLACK_BOT_TOKEN` | No | Slack bot token used to post review alerts. |
| `SLACK_CHANNEL_ID` | No | Slack channel for incident alerts and acknowledgement. |
| `SLACK_SIGNING_SECRET` | No | Verifies Slack event requests. |
| `SLACK_WEBHOOK_URL` | No | Incoming webhook for non-interactive alerts. |
| `MODEL_ARTIFACT_DIR` | No | Overrides the model artifact directory. Auto-detects `/app/artifacts` or `backend/artifacts`. |
| `SEVERITY_CALIBRATION_PATH` | No | Cost matrix written by `training/calibrate_severity_thresholds.py`. Defaults to `artifacts/severity_calibration.json`. |
| `APP_ENV` | No | Set to `production` to enforce a strong JWT secret at startup. |
| `RATE_LIMIT_ENABLED` | No | Enables the request limiter. Defaults to `true`; set to `false` for local load tests. |
| `RATE_LIMIT_AUTH_PER_MINUTE` | No | Login/registration attempts allowed per client per minute. Defaults to `20`. |
| `RATE_LIMIT_BRIEFING_PER_MINUTE` | No | Briefing/PIR generations allowed per client per minute. Defaults to `10`. |
| `RATE_LIMIT_REDIS_URL` | No | Shared Redis store for multi-replica rate limiting. Falls back to memory per process if unreachable. |
| `RATE_LIMIT_REDIS_PREFIX` | No | Key prefix for shared rate-limit buckets. |
| `TRUST_PROXY_HEADERS` | No | Trust `X-Forwarded-For` only when running behind a proxy you control. |
| `SLO_BUDGET_PERCENT` | No | Error-budget percentage used by the SLO burn-rate endpoint. Defaults to `10`. |
| `SEMANTIC_SEARCH_ENABLED` | No | Enables pgvector retrieval; TF-IDF remains the fallback. |
| `GEMINI_EMBEDDING_MODEL` | No | Embedding model. Defaults to `gemini-embedding-001`. |
| `GEMINI_EMBEDDING_DIMENSION` | No | Embedding dimensions. Defaults to `768` and must match the `vector` column; changing it on an existing database requires reindexing. |
| `BACKGROUND_WORKER_ENABLED` | No | Enables the in-process job queue worker that delivers Slack review alerts. Defaults to `true`; tests set `false`. |
| `BACKGROUND_WORKER_POLL_SECONDS` | No | How often the worker polls for due jobs. Defaults to `2.0` (clamped to 0.2–60). |

---

## Main API endpoints

### Authentication and users
| Method | Endpoint | Access | Purpose |
|---|---|---|---|
| `POST` | `/auth/register` | Public | Create a normal user account. |
| `POST` | `/auth/login` | Public | Return a JWT access token. |
| `GET` | `/auth/me` | Authenticated | Current account. |

### Incidents
| Method | Endpoint | Access | Purpose |
|---|---|---|---|
| `POST` | `/incidents` | Authenticated | Create and auto-triage an incident. |
| `GET` | `/incidents` | Authenticated | List incidents; users see only their own. |
| `GET` | `/incidents/page` | Authenticated | Server-side search, filters, pagination, and total count. |
| `GET` | `/incidents/{id}` | Owner / engineer | Incident details. |
| `PATCH` | `/incidents/{id}` | Engineer | Update severity or status (resolution requires `/resolve`). |
| `POST` | `/incidents/{id}/triage` | Engineer | Re-run triage. |
| `POST` | `/incidents/{id}/resolve` | Engineer | Save resolution details. |
| `GET` | `/incidents/{id}/similar` | Engineer | Similar past incidents (semantic with TF-IDF fallback). |
| `PATCH` | `/incidents/{id}/assignee` | Engineer | Assign or unassign an engineer. |
| `GET` | `/incidents/{id}/comments` | Authenticated | Incident timeline notes. |
| `POST` | `/incidents/{id}/comments` | Engineer | Add a timeline note. |
| `GET` | `/incidents/{id}/duplicates` | Engineer | Candidate duplicates with similarity scores. |
| `POST` | `/incidents/{id}/merge` | Engineer | Resolve and link a duplicate to this incident. |
| `POST` | `/incidents/{id}/post-incident-review` | Engineer | Generate a PIR from the resolved timeline. |
| `GET` | `/incidents/{id}/post-incident-reviews` | Engineer | Saved PIR history. |
| `GET` | `/engineers` | Engineer | Assignable engineer directory. |

### Fix Memory
| Method | Endpoint | Access | Purpose |
|---|---|---|---|
| `GET` | `/incidents/{id}/fix-memory` | Engineer | Recurrence radar and known fixes. |
| `POST` | `/incidents/{id}/fix-memory/reuse` | Engineer | Record that a prior fix was reused. |
| `GET` | `/fix-memory/insights` | Engineer | Coverage and most-reused-fix metrics. |

### Evidence and recommendations
| Method | Endpoint | Access | Purpose |
|---|---|---|---|
| `POST` | `/change-events` | Engineer | Record a deployment, config change, or feature flag. |
| `GET` | `/change-events` | Engineer | List change events. |
| `GET` | `/incidents/{id}/related-change-events` | Engineer | Nearby same-service changes. |
| `POST` | `/incidents/{id}/correlations/refresh` | Engineer | Recompute correlations. |
| `GET` | `/incidents/{id}/correlations` | Engineer | Saved correlation evidence. |
| `GET` | `/incidents/{id}/correlation-timeline` | Engineer | Evidence timeline. |
| `GET` | `/incidents/{id}/root-cause-hypothesis` | Engineer | Pre-incident causal lead. |
| `POST` | `/incidents/{id}/recommendations/generate` | Engineer | Create grounded recommendations. |
| `GET` | `/incidents/{id}/recommendations` | Engineer | List recommendations. |
| `PATCH` | `/recommendations/{id}/review` | Engineer | Approve or reject a recommendation. |

### Reviews, AI, and operations
| Method | Endpoint | Access | Purpose |
|---|---|---|---|
| `POST` | `/incidents/{id}/reviews` | Engineer | Save a human review and optional corrected labels. |
| `GET` | `/incidents/{id}/reviews` | Engineer | Review history. |
| `GET` | `/review-queue` | Engineer | Unresolved incidents requiring review. |
| `GET` | `/incidents/{id}/briefing` | Engineer | Grounded Gemini briefing. |
| `GET` | `/incidents/{id}/briefings` | Engineer | Saved briefing snapshots. |
| `GET` | `/incidents/{id}/llm-generation-logs` | Engineer | LLM audit logs. |
| `GET` | `/llm-generation-summary` | Engineer | LLM quality/cost summary. |
| `GET` | `/llm-operations/summary?hours=168` | Engineer | Per-model and per-surface LLM statistics: call counts, success/fallback rates, latency (avg/p95), token spend, grounding quality. |
| `GET` | `/analytics/incidents` | Engineer | Incident analytics. |
| `GET` | `/analytics/resolutions` | Engineer | Resolution history. |
| `GET` | `/analytics/sla-burn` | Engineer | Per-service SLO burn rate and on-call owner. |
| `GET` | `/on-call` | Engineer | Upcoming on-call windows. |
| `POST` | `/on-call` | Engineer | Create an on-call window. |
| `DELETE` | `/on-call/{id}` | Engineer | Remove an on-call window. |
| `GET` | `/engineer-notifications` | Engineer | Notification inbox. |
| `PATCH` | `/engineer-notifications/{id}/read` | Engineer | Mark a notification read. |
| `PATCH` | `/engineer-notifications/read-all` | Engineer | Mark every pending notification read. |
| `GET` | `/ready` | Public | Database, model, limiter, briefing, and Slack readiness. |
| `GET` | `/semantic-search/status` | Public | pgvector availability and embedding count (no incident data). |
| `POST` | `/ml/classify-incident` | Authenticated | Classify text without saving an incident. |
| `POST` | `/ml/route-incident` | Authenticated | Classify and route text without saving. |
| `GET` | `/ml/model-metadata` | Authenticated | Active model metadata. |
| `POST` | `/slack/events` | Signed Slack only | Slack acknowledgement events. |

---

## Fix Memory in detail

### Detection

For a target incident, Fix Memory:

1. Loads resolved incidents that have a resolution note.
2. Vectorizes title and description with TF-IDF (unigrams + bigrams).
3. Computes cosine similarity against each prior incident.
4. Adds a same-service bonus and a same-category bonus.
5. Keeps matches above the minimum similarity and match thresholds.
6. Returns the top five matches, the best known fix, and extracted steps.

### Recurrence labels

| Label | Meaning |
|---|---|
| `new` | No sufficiently similar resolved incident. Investigate normally. |
| `repeat` | One strong prior match. A known fix is available. |
| `chronic` | Two or more matches. Treat as a recurring problem. |

The risk score is a bounded 0–100 heuristic that combines match strength, same-service evidence, and recurrence count. It is an investigation aid, not a probability.

### Safety rules
- Fix Memory never executes a rollback, restart, deployment, or external action.
- Reusing a fix only copies text into the resolution form and records the reuse event.
- The engineer must still confirm the fix and submit the resolution.
- Low-similarity matches are discarded rather than shown as false confidence.
- Reuse records are idempotent per incident pair.

---

## Machine learning baseline

Training data: `sample-data/incidents_training.csv` for the demo. Real deployments import anonymized, engineer-confirmed incidents instead:

```bash
docker compose run --rm backend python training/import_labeled_incidents.py \
  --source /data/anonymized_incidents.csv \
  --output artifacts/incidents_training_imported.csv
```

The importer validates the schema, label values, and minimum row count, and removes duplicates without printing incident text. See [docs/TRAINING_DATA.md](docs/TRAINING_DATA.md) for the privacy and retention checklist.

```text
title + description + service
        ↓
TF-IDF
        ↓
Logistic Regression (category) + calibrated Linear SVM (severity)
        ↓
category, severity, confidence
```

Train a candidate model:

```bash
docker compose run --rm backend python training/train_incident_classifier.py
```

Evaluate:

```bash
docker compose run --rm backend python training/evaluate_incident_classifier.py
```

The script resolves the dataset and model from the container paths, then falls
back to the tracked `sample-data/` and `backend/artifacts/` files, so it also
runs from a clean checkout. Override either with `EVALUATION_DATASET_PATH` or
`MODEL_PATH`.

The candidate is not promoted automatically. Current demo metrics are intentionally documented as weak:

| Evaluation | Category accuracy | Severity accuracy |
|---|---:|---:|
| Training holdout (13 of 50 rows) | 0.6154 | 0.1538 |
| `incident_evaluation.csv` (16 held-out rows) | 1.0000 | 0.2500 |

Severity accuracy remains too low for autonomous escalation, so the system keeps a human in the loop and uses guardrails for impact phrases.

### Cost-sensitive severity

Under-estimating an incident costs more than over-estimating it. `app/severity_calibration.py` converts calibrated class probabilities into the lowest-expected-cost severity using an asymmetric cost matrix, instead of a plain argmax. Without a calibration file the system falls back to conservative defaults.

```bash
docker compose run --rm backend python training/calibrate_severity_thresholds.py
```

The script compares argmax and cost-sensitive decisions on a holdout split and only writes `artifacts/severity_calibration.json` when expected cost does not increase (use `--force` to override). Engineer-confirmed reviews exported with `training/export_feedback_training_data.py` are included automatically. The resulting decision remains a recommendation; humans still approve severity.

---

## Testing

Backend, against the same PostgreSQL engine used in production:

```bash
docker compose up -d postgres
docker compose run --rm backend pytest tests -v
```

If the stack is already running:

```bash
docker compose exec backend pytest tests -v
```

> Run the suite against PostgreSQL, not SQLite. SQLite does not enforce foreign
> keys by default, so it can hide real integrity bugs. The tests create their own
> rows and clean them up, but point `DATABASE_URL` at a disposable database when
> running outside Compose.

Frontend:

```bash
cd frontend
npm run lint
npm run build
```

Fix Memory tests cover repeat detection, unrelated incidents, stop-word-only input, step extraction, signature normalization, coverage insights, API access control, and idempotent reuse recording. Access-control tests verify that classifier endpoints require login, that reviews use the authenticated engineer's name, and that the generic update endpoint cannot bypass the resolution workflow. Further suites cover assignment, timeline notes, duplicate merge, PIR generation, SLO burn/on-call, bulk notification reads, Redis limiter fallback/pruning, cost-sensitive severity, and semantic-search fallback.

The suite currently has 102 backend tests.

### Browser end-to-end tests

The React workspace is exercised with `playwright-core` against an installed Chrome:

```bash
docker compose exec -T backend python scripts/e2e_seed.py seed
cd e2e && npm install
E2E_SEED='<JSON printed by the seed step>' npm test
docker compose exec -T backend python scripts/e2e_seed.py cleanup
```

The browser suite covers notifications, server-side pagination, assignment, timeline notes, briefing history, duplicate merge, live PIR generation, and SLO/on-call. See [e2e/README.md](e2e/README.md) for Windows/PowerShell instructions and screenshots.

---

## Deployment

The project is designed to run as:

- FastAPI backend on Render (or any container host)
- PostgreSQL on Render (or another managed PostgreSQL 16 with pgvector)
- React static site on Render

`render.yaml` is a complete Render Blueprint for the API, PostgreSQL, Redis, and
static frontend. The frontend can also be deployed as a container:

The API URL is compiled into the static bundle, so pass it as a build argument
rather than at runtime:

```bash
docker build \
  --build-arg VITE_API_BASE_URL=https://your-api.example.com \
  -t incident-copilot-frontend ./frontend
docker run --rm -p 8080:80 incident-copilot-frontend
```

Production URLs from the existing deployment:

| Service | URL |
|---|---|
| React frontend | <https://incident-copilot-frontend.onrender.com> |
| FastAPI backend | <https://incident-copilot-api.onrender.com> |
| API docs | <https://incident-copilot-api.onrender.com/docs> |

Configure secrets in the host dashboard, not in Git:

```text
DATABASE_URL
JWT_SECRET_KEY
GEMINI_API_KEY
SLACK_BOT_TOKEN
SLACK_CHANNEL_ID
SLACK_SIGNING_SECRET
SLACK_WEBHOOK_URL
```

Apply migrations before starting a new release:

```bash
alembic upgrade head
```

The Docker image also runs the same command from its start command, so a
single-container deploy (including Render's free tier, which skips pre-deploy
commands) migrates itself before serving traffic.

Existing databases created with the numbered SQL files should be marked once:

```bash
alembic stamp head
```

Set `APP_ENV=production` so startup fails fast on an unsafe JWT secret. Use the pgvector Postgres image for semantic retrieval; without the extension the API automatically falls back to TF-IDF. Run the preflight check before a release:

```bash
docker compose run --rm backend python -m app.config
```

See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for the full production checklist, multi-replica rate limiting, and the migration runbook.

Slack event URL:

```text
https://incident-copilot-api.onrender.com/slack/events
```

Render's free web service used to sleep after inactivity; a scheduled keep-alive
workflow now pings `/health` every 10 minutes. If the instance is still cold, the
frontend retries and shows a wake-up notice, and the API answers `/health` as soon
as it boots. The free Postgres instance expires on **2027-01-05** — the dump and
restore runbook is in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md#10-free-postgres-expiry).

---

## Project structure

```text
ai-incident-triage-copilot/
├── backend/
│   ├── app/
│   │   ├── fix_memory_service.py   # Recurrence detection + fix reuse
│   │   ├── triage_service.py       # ML + guardrail + routing
│   │   ├── correlation_service.py  # Change-event correlation
│   │   ├── llm_service.py          # Grounded Gemini briefings + PIRs
│   │   ├── semantic_search_service.py # pgvector retrieval + TF-IDF fallback
│   │   ├── severity_calibration.py # Cost-sensitive severity decisions
│   │   ├── config.py               # Env validation + readiness report
│   │   ├── auth_service.py         # JWT + password hashing
│   │   ├── rate_limit.py           # In-memory / Redis request limiter
│   │   ├── analytics_service.py    # Operations metrics
│   │   ├── models.py               # SQLAlchemy models
│   │   ├── schemas.py              # Pydantic contracts
│   │   └── main.py                 # FastAPI routes
│   ├── alembic/                    # Alembic environment + revisions
│   ├── migrations/                 # Numbered SQL schema changes
│   ├── scripts/                    # Engineer creation + E2E seed/cleanup
│   ├── tests/                      # Pytest suite
│   ├── training/                   # Training, evaluation, import, calibration
│   └── artifacts/                  # Trained model artifacts
├── frontend/
│   ├── Dockerfile                  # Static production container
│   ├── nginx.conf                  # SPA routing + security headers
│   └── src/
│       ├── App.jsx                 # React workspace
│       ├── api.js                  # API client
│       └── App.css                 # UI styles
├── e2e/                            # Playwright browser flows + seed docs
├── sample-data/                    # Synthetic demo incidents
├── docs/
│   ├── DEPLOYMENT.md               # Production runbook
│   ├── TRAINING_DATA.md            # Real-data import + privacy checklist
│   └── FIX_MEMORY.md               # Feature design and API contract
├── render.yaml                     # Render Blueprint
├── docker-compose.yml
├── docker-compose.prod.yml
└── .env.example
```

---

## Engineering decisions

- **Human approval over automation.** The system recommends and informs; it never deploys, rolls back, or resolves without an engineer.
- **Evidence before eloquence.** LLM briefings are validated against supplied evidence IDs.
- **Small, inspectable models.** TF-IDF is easy to debug, cheap to run, and appropriate for a portfolio-scale synthetic dataset.
- **Real RCA is causal, not correlational.** A nearby deployment is a lead, not a confirmed root cause.
- **Useful memory beats more dashboards.** Fix Memory closes the loop between resolution and the next incident.

---

## Troubleshooting

### The frontend dev server cannot watch files

If the project is opened through a Windows UNC path such as
`\\wsl.localhost\Ubuntu\...`, the default file watcher can fail. Start Vite with
polling enabled:

```powershell
$env:VITE_USE_POLLING="1"
npm run dev
```

### The backend cannot find the ML model after a Docker restart

A Docker Desktop restart can leave a stale bind mount, making
`/app/artifacts` appear empty inside the container. Recreate the backend so the
mount is re-established:

```bash
docker compose up -d --force-recreate backend
docker compose exec backend ls /app/artifacts
```

---

## Roadmap

- [ ] Replace synthetic training data with anonymized, engineer-confirmed incidents. This requires an operator-supplied dataset; the export and training scripts are ready.
- [x] Improve severity calibration with cost-sensitive expected-cost decisions.
- [x] Add pgvector semantic retrieval alongside TF-IDF.
- [x] Add incident deduplication and merge workflows.
- [x] Add Post-Incident Review (PIR) generation from the full timeline.
- [x] Add SLO burn-rate alerts and on-call schedules.
- [x] Add end-to-end browser tests for the React workspace.

---

## Status

This is a portfolio and learning project, not a production incident platform. The classifier is trained on synthetic data, the deployment is a demo, and every high-impact decision remains human-reviewed.

The only remaining data task is operational: importing real, anonymized, engineer-confirmed incidents. The pipeline (`training/export_feedback_training_data.py` → `training/train_incident_classifier.py` → `training/calibrate_severity_thresholds.py`) is implemented and documented, but no synthetic substitute is used to claim real-world accuracy.

See [docs/FIX_MEMORY.md](docs/FIX_MEMORY.md) for the Fix Memory design and [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for production operations.
