# ai-calling

**AI Calling System — multi-tenant AI voice-calling CRM for real estate.** An AI voice
agent phones leads, qualifies them, answers questions from a per-tenant knowledge base,
books consultations on a native calendar (with Google Calendar busy-time awareness), and
follows up by SMS/email — all behind a TCPA compliance gate enforced in code.

The defining design decision: **the carrier owns the audio, the backend owns only
text.** Twilio/Telnyx do speech-to-text and text-to-speech at the edge; a FastAPI relay
exchanges text frames with the carrier and runs an OpenAI tool-calling loop against
shared Django services. Three interchangeable voice paths share one CRM/scheduling/
compliance core:

| Voice path | How the conversation runs | Selected via |
|---|---|---|
| Self-hosted — Twilio + OpenAI | Twilio handles phone + speech; our FastAPI relay runs the OpenAI tool-calling loop in-process | `VOICE_PROVIDER=twilio` |
| Self-hosted — Telnyx + OpenAI | Same relay + brain; Telnyx TeXML dialing and speech | `VOICE_PROVIDER=telnyx` |
| Managed — Retell AI (legacy path, retained) | Conversation runs in Retell's cloud; our backend exposes REST function + webhook endpoints | `VOICE_PROVIDER=retell` |

```
Website / manual / Google Sheet
        │
        ▼
POST /api/leads/intake ──► compliance gate (can_call) ──► trigger_outbound_call()
        │                                                        │
        │                                    ┌───────────────────┴───────────────────┐
        │                              twilio/telnyx                              retell
        │                                    │                                       │
        │                        FastAPI relay (:8001)                     Retell cloud agent
        │                        OpenAI brain + tools                       /api/functions/*
        │                        (RAG, booking, calendar)                          │
        │                                    │                                       │
        └──────────────►  native calendar booking · SMS · email · lead scoring  ◄───┘
                                             │
                                        React dashboard (:5173) + Django admin CRM
```

## Repository layout

| Path | What it is |
|---|---|
| `backend/` | Django 5 + DRF (apps: `api`, `crm`, `tenants`) and the FastAPI voice relay (`voice/`); one shared database/ORM |
| `frontend/` | React 18 + Vite + TypeScript tenant dashboard |
| `docs/` | Maintained documentation (start below) plus historical reports |
| `nginx/`, `docker-compose.yml` | Deployment artifacts — **parked**, not CI-exercised (see `docs/PARKED_MODULES.md`) |

## Status — where the truth lives

- **Branch:** `integrate/phase1b-merge` is authoritative
  ([docs/adr/ADR-001-authoritative-branch.md](docs/adr/ADR-001-authoritative-branch.md));
  `main` is updated only after Phase 1 certification.
- **Current repo state:** [docs/REPOSITORY_STATUS.md](docs/REPOSITORY_STATUS.md)
- **What works / what's parked:** every subsystem is tagged WORKING / PARTIALLY
  IMPLEMENTED / PARKED / PLANNED / DEPRECATED in
  [docs/ARCHITECTURE_CURRENT.md](docs/ARCHITECTURE_CURRENT.md)
- **Test/coverage counts:** see the **latest CI run** (`.github/workflows/ci.yml` —
  Postgres, whole-project discovery, `--shuffle`, 68% coverage gate). This README
  deliberately hardcodes no counts.
- **Security floor:** the `fe015b3` bugfix guarantees are regression-blocking —
  [docs/SECURITY_REGRESSION_NOTES.md](docs/SECURITY_REGRESSION_NOTES.md)

## Quickstart (dev)

Backend (Windows paths shown; see `backend/.env.example` for configuration — dev runs
credential-free with graceful fallbacks):

```bash
cd backend
venv/Scripts/python.exe manage.py migrate
venv/Scripts/python.exe manage.py runserver          # Django API :8000
venv/Scripts/python.exe -m uvicorn voice.relay_server:app --port 8001   # voice relay
```

Frontend:

```bash
cd frontend
npm install
npm run dev                                          # dashboard :5173
```

Tests (CI runs the same on Postgres):

```bash
cd backend
venv/Scripts/python.exe manage.py test --shuffle
```

Operational runbook (ngrok, carrier config, live-call checklist): [RUNBOOK.md](RUNBOOK.md).

## Documentation index

Maintained (kept true against the tree):

- [docs/ARCHITECTURE_CURRENT.md](docs/ARCHITECTURE_CURRENT.md) — subsystems + status tags
- [docs/REPOSITORY_STATUS.md](docs/REPOSITORY_STATUS.md) — branch topology summary, Phase 1 state
- [docs/ROUTE_INVENTORY.md](docs/ROUTE_INVENTORY.md) — every route: auth, tenant resolution, idempotency, side effects
- [docs/MIGRATION_GRAPH.md](docs/MIGRATION_GRAPH.md) — migration DAG and merge reconciliation
- [docs/SECURITY_REGRESSION_NOTES.md](docs/SECURITY_REGRESSION_NOTES.md) — regression-blocking guarantees
- [docs/PARKED_MODULES.md](docs/PARKED_MODULES.md) — parked fork code, dispositions, ground rules
- [docs/repository/](docs/repository/) — branch topology, merge reconciliation, parked-module inventory, CallAnalysis reconciliation
- [docs/adr/ADR-001-authoritative-branch.md](docs/adr/ADR-001-authoritative-branch.md)

Historical snapshots (dated; do not treat their counts/claims as current):

- [PROJECT_PROGRESS_REPORT.md](PROJECT_PROGRESS_REPORT.md) (2026-07-08) and
  [PROJECT_PROGRESS_REPORT_FULL.md](PROJECT_PROGRESS_REPORT_FULL.md) (2026-07-17,
  pre-merge audit)
- [docs/FEATURE_MATRIX.md](docs/FEATURE_MATRIX.md) — per-item verification matrix for
  Phases 0–7 (with post-merge correction notes)
- [docs/MANUAL_TEST_GUIDE.md](docs/MANUAL_TEST_GUIDE.md) — manual QA scripts (Bengali)
- `CHANGES_*.md`, `CHANGELOG_*.md`, `TODAY_CHANGES_*.md`, `DAILY_REPORT_*.md`,
  `backend/BACKEND_ARCHITECTURE.md` — build-era changelogs and deep-dives
