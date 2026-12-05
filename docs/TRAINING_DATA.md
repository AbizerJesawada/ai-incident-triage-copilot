# Training data runbook

The codebase ships synthetic demo data so the project runs out of the box. That
data is **not** suitable for claiming real-world classifier accuracy. Importing
real incidents is an operational task with privacy obligations; the importer
validates and normalizes the file but never fabricates rows.

## Required CSV schema

```csv
title,description,service_name,category,severity
Checkout failures after deploy,Customers cannot complete payment after the rollout.,checkout-api,application_error,high
```

| Column | Rules |
|---|---|
| `title` | At least 5 characters. |
| `description` | At least 10 characters. |
| `service_name` | Non-empty. |
| `category` | `application_error`, `authentication`, `database`, or `network`. |
| `severity` | `low`, `medium`, `high`, or `critical`. |

Rows are whitespace-normalized and deduplicated by title, description, and
service name (case-insensitive). The importer refuses fewer than 20 usable rows
by default.

## Import

Run inside the backend container so paths match the deployed environment:

```bash
docker compose run --rm backend \
  python training/import_labeled_incidents.py \
  --source /data/anonymized_incidents.csv \
  --output artifacts/incidents_training_imported.csv
```

Use `--dry-run` first to validate without writing:

```bash
docker compose run --rm backend \
  python training/import_labeled_incidents.py \
  --source /data/anonymized_incidents.csv \
  --dry-run
```

The summary reports row counts and class distributions only. It never prints
incident text.

## Train, evaluate, and calibrate

```bash
docker compose run --rm -e \
  TRAINING_DATASET_PATH=/app/artifacts/incidents_training_imported.csv \
  backend python training/train_incident_classifier.py

docker compose run --rm -e \
  TRAINING_DATASET_PATH=/app/artifacts/incidents_training_imported.csv \
  backend python training/evaluate_incident_classifier.py

docker compose run --rm -e \
  TRAINING_DATASET_PATH=/app/artifacts/incidents_training_imported.csv \
  backend python training/calibrate_severity_thresholds.py
```

Engineer-confirmed reviews already in the database are exported to
`artifacts/engineer_feedback_training.csv` and included automatically:

```bash
docker compose run --rm backend python training/export_feedback_training_data.py
```

The candidate model is never promoted automatically. Review
`artifacts/candidate_incident_classifier_metadata.json` and the comparison
report, then promote deliberately.

## Privacy and retention checklist

Before importing real data:

1. Remove names, emails, account IDs, IP addresses, and customer content.
2. Replace free-text customer quotes with neutral descriptions.
3. Confirm you have a lawful basis and documented retention period.
4. Restrict access to `artifacts/` and the source CSV.
5. Record the dataset source, anonymization method, and import date.
6. Re-run calibration after every material data or model change.
7. Keep `APP_ENV=production` and human review enabled for every high-impact
   decision.

## Why this is not automated

Real labels require engineers who investigated real incidents. Generating them
from templates would inflate accuracy and undermine the project's safety claims.
The pipeline is complete; the input is an operational responsibility.
