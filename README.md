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

### Prerequisites
- Python 3.12
- Node.js 20.x
- Git
- SQLite is used by default for dev — no database install needed. PostgreSQL 16 / Redis 7 are only needed for prod-parity or Celery, and are provisioned automatically if you use `docker-compose.yml` (parked/unverified — see Repository layout above).
- Only needed to place a real phone call: an OpenAI API key, a Twilio or Telnyx account, and [ngrok](https://ngrok.com) (or another public HTTPS tunnel).

### 1. Configure environment files
```bash
cp backend/.env.example backend/.env
cp frontend/.env.example frontend/.env
```
- **`backend/.env`** — ~40 settings grouped by feature (Django core, database, Twilio/Telnyx/Retell, OpenAI voice, Google Calendar, email, Celery/Redis, Sentry, etc.). Left blank, dev boots fine on SQLite with credential-free fallbacks. To place a real call, fill in at least: `OPENAI_API_KEY`, `VOICE_PROVIDER` (`twilio` or `telnyx`), the matching carrier block, and `VOICE_PUBLIC_BASE` / `PUBLIC_BASE_URL` (your ngrok URLs). Full annotated reference: [backend/.env.example](backend/.env.example).
- **`frontend/.env`** — one variable, `VITE_API_BASE` (defaults to `http://localhost:8000/api`, matching the backend port below).

### 2. Backend — Django API + FastAPI voice relay
```bash
cd backend
python -m venv venv
venv/Scripts/python.exe -m pip install -r requirements.txt   # Windows; use venv/bin/python on macOS/Linux
venv/Scripts/python.exe manage.py migrate
venv/Scripts/python.exe manage.py runserver 0.0.0.0:8000     # Django API → http://localhost:8000
```
In a second terminal, start the voice relay (same venv):
```bash
cd backend
venv/Scripts/python.exe -m uvicorn voice.relay_server:app --port 8001   # Voice relay → http://localhost:8001
```

### 3. Frontend — React dashboard
```bash
cd frontend
npm install
npm run dev                                          # → http://localhost:5173
```

### Shortcut
Equivalent to steps 2-3, via the root `Makefile` (Windows: run from Git Bash with GNU make installed):
```bash
make setup         # backend venv + deps + backend/.env, frontend npm deps
make run-backend    # terminal 1 — Django API
make run-relay       # terminal 2 — voice relay
make run-frontend    # terminal 3 — dashboard
```

### Verify
- `http://localhost:8000/api/health/ready` — backend
- `http://localhost:8001/voice/health` — voice relay
- `http://localhost:5173` — dashboard

### Tests
```bash
cd backend && venv/Scripts/python.exe manage.py test --shuffle   # CI runs the same on Postgres
cd frontend && npm run build                                     # type-check + production bundle
```

Full live-call setup (ngrok tunnels, carrier webhook config, placing a real test call): [RUNBOOK.md](RUNBOOK.md).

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
