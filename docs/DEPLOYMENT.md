# Production deployment runbook

This project is a portfolio-grade incident copilot. The steps below make the
deployment safe and repeatable, but the classifier still needs real,
anonymized training data before its predictions should be trusted for anything
beyond decision support.

## 1. Prerequisites

- A container host (Render, Fly.io, ECS, Kubernetes, or a VM) for the backend.
- Managed PostgreSQL 16 with the `vector` extension available. The Compose
  stack uses `pgvector/pgvector:pg16`.
- A Redis instance if you run more than one backend replica. A single replica
  can keep the in-process rate limiter.
- A strong `JWT_SECRET_KEY`, `GEMINI_API_KEY` (optional), and Slack credentials
  (optional).
- The frontend built from `frontend/` and hosted as static files.

## 2. Required environment

| Variable | Production requirement |
|---|---|
| `APP_ENV` | Set to `production`. Startup fails on a weak/default `JWT_SECRET_KEY`. |
| `DATABASE_URL` | Managed PostgreSQL URL. Prefer TLS (`sslmode=require`). |
| `JWT_SECRET_KEY` | At least 32 random bytes, stored in the host secret manager. |
| `FRONTEND_ORIGINS` | Exact HTTPS origin(s) of the frontend. |
| `RATE_LIMIT_REDIS_URL` | Required when running multiple replicas. |
| `TRUST_PROXY_HEADERS` | `true` only behind a proxy you control, otherwise `false`. |
| `SEMANTIC_SEARCH_ENABLED` | `true` only when pgvector and embeddings are configured. |
| `GEMINI_MODEL` | Primary generation model (default `gemini-3.5-flash`). |
| `GEMINI_FALLBACK_MODEL` | Used when the primary model returns 429/5xx (default `gemini-3.5-flash-lite`). |
| `GEMINI_REQUEST_TIMEOUT_MS` | Per-attempt request timeout in milliseconds (default `25000`). |
| `SLO_BUDGET_PERCENT` | Error-budget percentage used by the burn-rate report. |
| `SEVERITY_CALIBRATION_PATH` | Optional path to a reviewed calibration file. |

Never commit `.env`. Put secrets in the platform's secret store and rotate any
credential that has ever appeared in logs, screenshots, or chat.

## 3. Database migrations

New deployments:

```bash
alembic upgrade head
```

The baseline revision creates the complete schema from the SQLAlchemy metadata.
Revision `0002_workflow_search` adds search indexes, assignment/comment/PIR/
on-call tables, and the optional `incident_embeddings` table.

Databases created earlier with the numbered SQL files:

```bash
alembic stamp head
```

Run `alembic stamp head` exactly once on databases that already contain the
current tables. Do not run both `stamp head` and the numbered SQL files on a
fresh database; use Alembic.

Migration checklist:

1. Take a database snapshot.
2. Run `alembic upgrade head` in a one-off task, before the new web process
   starts.
3. Confirm `alembic_version.version_num`.
4. Confirm the API `/ready` endpoint reports `database.ok = true`.
5. Roll back the application image if a migration succeeds but the new code
   misbehaves; the migrations are additive and keep old columns.

The image also runs `alembic upgrade head` from its start command. This is
required on Render's free instance type, which reports "Predeploy command not
run. Commands can only run on paid instance types." The command is idempotent;
on a paid plan with a pre-deploy command it becomes a no-op on startup.

`0002_workflow_search` enables the `vector` extension inside a `DO` block and
falls back to TF-IDF when the extension or embeddings are unavailable. The API
starts regardless.

## 4. Multi-replica rate limiting

The default limiter is per process. With more than one replica, set:

```env
RATE_LIMIT_REDIS_URL=redis://:password@redis-host:6379/0
RATE_LIMIT_REDIS_PREFIX=incident-copilot:ratelimit
```

If Redis is unreachable, the limiter degrades to the in-process store instead of
failing requests. Monitor `/ready`:

```json
{
  "checks": {
    "rate_limiter": {
      "backend": "redis",
      "healthy": true,
      "enabled": true
    }
  }
}
```

Do not enable `TRUST_PROXY_HEADERS` unless every request reaches the app through
a proxy that overwrites `X-Forwarded-For`. Otherwise clients can spoof their
address and bypass per-client limits.

## 5. Semantic retrieval

1. Use a PostgreSQL image with pgvector.
2. Set `GEMINI_API_KEY` and `SEMANTIC_SEARCH_ENABLED=true`.
3. Check `/semantic-search/status` and `embedded_incidents`.
4. Re-index resolved incidents by resolving them through the API; each verified
   resolution is embedded after commit.

Embeddings use `gemini-embedding-001` at 768 dimensions. The model is set by
`GEMINI_EMBEDDING_MODEL`; the dimension must match the `vector` column created
by the migration (`GEMINI_EMBEDDING_DIMENSION`, default 768). Changing the
dimension on an existing database requires replacing the column and re-indexing;
the service reads the stored dimension and degrades to TF-IDF rather than
failing inserts. Cached vectors are keyed by model name, so changing the model
re-embeds incidents on demand instead of mixing incompatible vectors.

Without pgvector, embeddings, or a key, `/incidents/{id}/similar` transparently
uses the deterministic TF-IDF path. This is expected, not an outage.

## 6. Model and calibration artifacts

Mount or bake the trained artifacts into the container:

```text
/app/artifacts/incident_classifier.joblib
/app/artifacts/incident_classifier_metadata.json
/app/artifacts/severity_calibration.json   # optional
```

Train and calibrate only from data you are allowed to use:

```bash
python training/import_labeled_incidents.py \
  --source /data/anonymized_incidents.csv \
  --output artifacts/incidents_training_imported.csv
python training/export_feedback_training_data.py
python training/train_incident_classifier.py
python training/evaluate_incident_classifier.py
python training/calibrate_severity_thresholds.py
```

The importer validates the CSV schema and label values, removes duplicates, and
refuses datasets below the minimum row count. See
[docs/TRAINING_DATA.md](TRAINING_DATA.md) for the schema and the anonymization
checklist. Real anonymized, engineer-confirmed incidents are an operational
input that cannot be generated by the codebase. Document the dataset source,
retention policy, and access controls before importing it.

Run the configuration preflight before a release:

```bash
python -m app.config
```

It prints warnings and exits non-zero when production-critical configuration is
missing.

## 7. Compose production overlay

`docker-compose.prod.yml` adds Redis, binds published ports to loopback, and
sets `APP_ENV=production`:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

This overlay uses the `!override` tag for published ports, so it requires
Docker Compose v2.24 or newer. Check with `docker compose version`.

Put a TLS-terminating reverse proxy or platform router in front of the backend.
Do not expose PostgreSQL or Redis publicly.

## 8. Observability and verification

- `GET /health` — process liveness.
- `GET /ready` — database, model artifact, rate limiter, briefing, and Slack
  configuration.
- `GET /semantic-search/status` — pgvector availability and embedding count.
- `GET /llm-generation-summary` — LLM usage and grounding quality.
- `GET /analytics/sla-burn` — per-service SLO burn and on-call owner.

Smoke test after each deploy:

```bash
curl -fsS https://your-api.example.com/health
curl -fsS https://your-api.example.com/ready
```

Then sign in, open an incident, generate a briefing, and confirm the
`grounding_status` badge is `verified` for evidence that exists in the database.

## 9. Operational limits

- The copilot never resolves, deploys, rolls back, or pages automatically.
- PIRs and briefings require an engineer to review them before sharing.
- The classifier is trained on synthetic demo data; severity accuracy is low.
- Duplicate merge resolves the duplicate and links it to the canonical
  incident. It does not delete history.
- Slack acknowledgements and alerts are best-effort and audited in the database.
- Briefings and PIRs fall back to a labelled, deterministic summary built only
  from stored facts when Gemini is unavailable. The fallback never invents
  evidence and is recorded with `model_name = deterministic-fallback`.
- The demo API is kept warm by `.github/workflows/keepalive.yml` (a health ping
  every 10 minutes). Remove it if you stop using the free instance, or GitHub
  will spend the free instance hours.

### Keeping the free instance warm

Free Render services spin down after about 15 minutes without traffic and take
30–40 seconds to answer the next request. Three layers reduce the impact:

1. `keepalive.yml` pings `/health` every 10 minutes. GitHub schedules are
   best-effort and occasionally delayed or skipped, so treat this as mitigation,
   not a guarantee.
2. The web client retries `502`/`503`/`504` and connection failures, and shows a
   wake-up notice while a request is still pending, so a cold start looks like a
   short wait instead of a broken page.
3. Any visit wakes the instance; the second request is served in about a second.

Check whether the pings are firing and trigger one by hand if needed:

```bash
gh run list --workflow=keepalive.yml --limit 5
gh workflow run keepalive.yml --ref main
```

For a guaranteed wake-up, point a free uptime monitor (for example UptimeRobot's
free 5-minute HTTP check) at `https://incident-copilot-api.onrender.com/health`.
A paid Render instance removes the need for any of this.

## 10. Free Postgres expiry

A free Render Postgres instance expires 30 days after creation. This deployment
expires on **2027-01-05**. Before then, either upgrade the database plan or move
the data to a persistent instance:

```bash
# 1. Dump the current database (run from a host with psql and network access)
pg_dump --no-owner --no-privileges \
  --format=custom "$OLD_DATABASE_URL" > incident_copilot.dump

# 2. Restore into the new database
pg_restore --no-owner --no-privileges \
  --dbname "$NEW_DATABASE_URL" incident_copilot.dump

# 3. Confirm migrations and the vector extension match
psql "$NEW_DATABASE_URL" -c "\dx vector"
psql "$NEW_DATABASE_URL" -c "SELECT version_num FROM alembic_version;"
```

Then update `DATABASE_URL` on the API service, redeploy, and check `/ready`
before deleting the old instance. Allow the operator IP in the database's
allow list while dumping if the provider blocks external connections.

After any restore, verify that `incident_embeddings` is empty or uses the
current embedding model; stale vectors are ignored and re-embedded on demand.
