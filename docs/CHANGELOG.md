# Changelog

Developer-facing summary of what changed in each update. Newest first.

---

## 2026-07-13 — Lead bin & audit, screenshot/text knowledge, voice thinking-filler

Three feature sets, each designed and adversarially reviewed before implementation.

### Voice / AI brain
- **Thinking-filler.** A short, neutral, un-interruptible line ("One moment.", "Sure.", …)
  is spoken while the LLM computes, so a reasoning-model pause feels like a person thinking
  instead of dead air. **Timer-raced** (fast turns skip it) with anti-corruption guards:
  `apply_interrupt` only trims a real prefix of the reply, and the live-transfer wait now
  accounts for the filler's playtime.
  Files: `voice/relay_server.py`, `voice/agent.py`.
- **Resilient turn loop.** One warm, reused OpenAI client (single TLS handshake, 10s connect
  timeout, retries) + per-turn error recovery — a transient API blip no longer drops the call.
- **Model-aware `respond()`.** Supports gpt-5.x / o-series *reasoning* models
  (`max_completion_tokens`, no `temperature`) alongside `gpt-4.1`.
- **Greeting fix.** The spoken welcome greeting is seeded into the agent's history so it
  continues the conversation instead of greeting a second time.

### Knowledge base
- **New source kinds** on `KnowledgeSource`: **pasted raw text** and **website screenshots**.
- **Screenshot → facts via GPT-4.1 vision** (`voice/vision.py`): reads a website screenshot into
  clean business facts. `temperature=0`, strict `UNREADABLE` sentinel (bad images are rejected,
  not invented), **cached OCR** (vision isn't re-billed on rebuild), token metering, and the same
  bot-wall / junk filter as every other source.
- Approved facts from all good sources are inlined into the prompt; onboarding auto-ingests the
  business profile.
  Files: `voice/vision.py`, `voice/extract.py`, `voice/ingest.py`, `tenants/kb_views.py`,
  `tenants/models.py`, `config/settings.py`, `frontend/src/pages/Settings.tsx`.

### Lead management
- **Edit a lead** — whitelisted fields only (excludes `call_script` and `is_dnc`, which keep
  their own audited flows).
- **Soft-delete → admin-only Bin** — restore or permanently purge. The UI never hard-deletes
  (all child FKs — CallLog, Consent, Appointment, Message, LeadEnrollment — CASCADE off Lead).
- **Full audit trail** — `lead.created / updated / deleted / restored / purged`, each with the
  actor and a before→after field diff, surfaced in Logs → Activity.
- **Guards so a binned lead is fully inert** (the key correctness fix): excluded from the leads
  list, detail, metrics, funnel, and CSV export; skipped by the scheduler retry, the retry task,
  and appointment reminders; `Call now` / `Send message` return 404. An inbound caller matched to
  a binned record is auto-restored.
- **RBAC** — the bin is gated by `IsTenantAdmin` (owner/admin role); `/auth/me` now returns the
  tenant role so the frontend can show the Bin nav to admins only.
  Files: `crm/models.py`, `crm/serializers.py`, `api/views.py`, `api/urls.py`,
  `api/dashboard_views.py`, `crm/services/scheduler.py`, `crm/tasks.py`, `voice/tools.py`,
  `tenants/auth_views.py`, `frontend/src/pages/{LeadDetail,LeadsBin}.tsx`,
  `frontend/src/{App.tsx,components/Sidebar.tsx,api/client.ts,types.ts}`.

### Migrations
- `crm/0011` — `Lead.is_deleted / deleted_at / deleted_by`.
- `tenants/0014` — `KnowledgeSource.content` + new `kind` choices (`text`, `screenshot`).

### Verification
- Backend HTTP-tested end to end: edit, soft-delete, hidden-from-list, in-bin, call-blocked,
  restore, purge guards, and the audit diff.
- Tenant-isolation regression suite: 14 tests green.
- Frontend `tsc --noEmit`: clean.

---

## 2026-07-12 — Reliable grounded text-mode voice agent (commit `1edd12d`)

- Consolidated the voice agent on **Telnyx ConversationRelay (text mode)** as the single path;
  disabled the raw-audio Realtime path behind `VOICE.ALLOW_REALTIME` (codec-mismatch path made
  unreachable).
- Fixed a fatal TeXML bug (unescaped `&` in the WebSocket URL) and stopped forcing `PreferredCodecs`
  on the dial (which muddied international calls).
- Hardened the `/voice/relay` handler (tolerant setup, query-string fallback, raw-frame logging).
- Upgraded the default voice; tightened replies; wired the grounded per-tenant prompt.
- Added per-tenant system logging (SystemLog + log views + Logs page).
