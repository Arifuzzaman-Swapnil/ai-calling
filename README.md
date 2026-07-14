# ai-calling


# AI Calling System — Project Progress Report

**Project:** AI Calling System — Real-estate lead calling, qualification, booking & CRM
**Original client:** Jahid Khan / Coldwell Banker American Homes (NY area)
**Product direction:** evolved into **"Part P"** — a multi-tenant SaaS platform any business can sign up for
**Report date:** 2026-07-08
**Prepared from:** a full read of the codebase, change logs, and architecture docs
**Spec source:** `jahid_khan_ai_calling_system_dev_requirements.docx`

---

## 1. Executive Summary

The AI Calling System is a production-grade platform in which an **AI voice agent phones real-estate
leads, qualifies them, books consultations on a native calendar, and follows up by SMS/email** — all
behind a hard **TCPA compliance gate** enforced in code.

The project has progressed through three major build phases:

1. **MVP / single-client** (mid-June 2026) — the full lead → call → book → follow-up pipeline for one realtor.
2. **Multi-tenant SaaS conversion** (2026-06-24) — accounts, per-tenant config, billing limits, encrypted secrets, audit logging, self-service KB, in-browser agent tester, platform-admin console.
3. **Multi-provider voice + pre-call intelligence** (2026-06-28) — a second telephony provider (Telnyx), an AI-generated per-lead call script, manual messaging, and relay/agent hardening.

**Current status:** the system is **feature-complete for its core scope and internally verified**
(19 backend tests passing, clean frontend build, relay protocol simulated). The remaining work is
primarily **live-environment validation** (one real Telnyx call), **production hardening**, and a few
**per-tenant configuration polish items** — not net-new core functionality.

| Dimension | Status |
|---|---|
| Core calling pipeline (intake → call → book → follow-up) | ✅ Complete & tested |
| Multi-tenant SaaS platform | ✅ Complete |
| Voice providers | ✅ Twilio · ✅ Telnyx · ✅ Retell (3 paths) |
| Compliance (TCPA) | ✅ Enforced in code |
| Frontend dashboard | ✅ Complete (13 pages) |
| Knowledge base / RAG | ✅ Complete |
| Live end-to-end call in production env | 🟡 Pending (1 real Telnyx call to confirm) |
| Production deployment hardening | 🟡 Partially done (guards in place; needs infra) |

---

## 2. What the System Is

It is the **system of record + integration brain** sitting between an AI voice agent and the real world.
There are **three interchangeable "voice brains,"** and the rest of the system (CRM, scheduling, booking,
scoring, messaging, dashboard, compliance) is shared by all of them:

| Voice path | How the conversation runs | Selected via |
|---|---|---|
| **Self-hosted — Twilio + OpenAI** | Twilio handles phone + speech; our FastAPI relay runs an OpenAI tool-calling loop in-process | `VOICE_PROVIDER=twilio` |
| **Self-hosted — Telnyx + OpenAI** | Same relay + brain; Telnyx TeXML dialing and speech | `VOICE_PROVIDER=telnyx` |
| **Managed — Retell AI** | Conversation runs in Retell's cloud; our backend exposes REST function + webhook endpoints Retell calls | `VOICE_PROVIDER=retell` |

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

---

## 3. Development Timeline & Phase Detail

### Phase 1 — MVP / Single-client core (built ~2026-06-17)

Delivered the entire operational pipeline as **real Django code** (replacing the spec's assumed
no-code n8n + Cal.com + Google Sheets stack):

- **Lead intake** with E.164 phone normalization, 24h dedupe by phone hash, timezone inference from area code.
- **Outbound calling** through a single compliance-gated entry point.
- **Native calendar** — a pure-Python slot engine (working hours, per-event-type durations, lead-time buffer, double-book guard) replacing Cal.com.
- **Post-call scoring** — rule-based (tunable, no ML): hot/warm/nurture + recommended next action.
- **Messaging** — consent-gated SMS (Twilio) + no-answer retry sequence.
- **CRM** — Django admin with color-coded status, consent icons, inline call logs/appointments/messages, one-click "Call now."
- **React dashboard** — Overview (KPIs), Leads, Lead detail, Appointments + a public `/apply` lead form.
- **Compliance** — every call/SMS passes a single chokepoint; STOP/DNC writes an append-only audit trail.

### Phase 2 — Multi-tenant SaaS conversion (2026-06-24)

Converted the single-client tool into a platform ("Part P") any business can sign up for and run their
own agent