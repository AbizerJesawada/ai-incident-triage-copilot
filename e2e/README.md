# Browser end-to-end tests

These tests drive the running React app with `playwright-core` and an installed
Chrome. They are intentionally outside the unit-test suite because they need a
live backend, PostgreSQL, and (for briefings/PIRs) a Gemini key.

## 1. Start the stack

```bash
docker compose up -d
cd frontend && npm run dev -- --host 127.0.0.1 --port 5173
```

## 2. Seed deterministic data

```bash
docker compose exec -T backend python scripts/e2e_seed.py seed
```

Copy the printed JSON into `E2E_SEED` for the test run.

## 3. Install and run

```bash
cd e2e
npm install
E2E_SEED='<paste JSON>' npm test
```

On Windows PowerShell:

```powershell
$env:E2E_SEED = '<paste JSON>'
cd e2e
npm test
```

If Chrome is not at the default Windows path, set `E2E_CHROME_PATH`. On Linux,
set it to the Chrome/Chromium binary. Set `E2E_HEADLESS=false` to watch the run.
Screenshots and `e2e-result.json` are written to `e2e/artifacts/`.

## 4. Clean up

```bash
docker compose exec -T backend python scripts/e2e_seed.py cleanup
```

The suite covers:

- notification unread badge, per-item read, bulk read
- server-side pagination with total counts
- incident assignment and timeline notes
- duplicate detection and merge
- briefing history
- post-incident review generation
- SLO burn rate and on-call schedules

It requires a live `GEMINI_API_KEY` for the briefing and PIR steps.
