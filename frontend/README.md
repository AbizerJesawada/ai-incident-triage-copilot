# Frontend

React + Vite client for the AI Incident Triage Copilot.

## Local development

From this directory:

```bash
npm ci
npm run dev
```

The app runs at <http://localhost:5173> and calls the API at
`VITE_API_BASE_URL` (default `http://localhost:8000`). Copy `.env.example` to
`.env` only if you need a different API URL.

## Checks

```bash
npm run lint
npm run build
```

See the [root README](../README.md) for the full stack setup, API contract, and
Fix Memory design notes.
