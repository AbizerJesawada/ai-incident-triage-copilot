#!/usr/bin/env bash
set -e
cd /home/abizer/projects/ai-incident-triage-copilot || exit 1

git add -A
echo "== staged =="
git diff --cached --stat

git commit -m "Fix investigation evidence, severity filtering, and config drift" -m "Validate demo seed change events with ChangeEventCreate and store the canonical configuration_change value. Add a data migration that repairs legacy invalid rows so the correlation endpoints stop returning 500 on existing demo data.

Filter incidents by predicted_severity (falling back to severity) in both list endpoints, matching the severity the UI displays.

Keep the embedding dimension aligned with the stored vector column, correct the example model to gemini-embedding-001, and let the migration read the configured dimension.

Resolve the evaluation dataset and model from tracked fallbacks so evaluation works on a clean checkout, then retrain and promote the model on the current 50-row dataset.

Retry only reads (and login) after network or gateway failures so a write whose response was lost cannot be sent twice.

Pin runtime dependencies and update the README metrics, route auth, and test count."

git push origin main
echo "== head =="
git log -1 --format='%h %s'
git status --porcelain=v1
git rev-list --left-right --count origin/main...HEAD
