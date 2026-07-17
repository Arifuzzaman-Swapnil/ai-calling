# Architecture Overview

> **Superseded (2026-07-18):** the maintained architecture description is
> [`ARCHITECTURE_CURRENT.md`](ARCHITECTURE_CURRENT.md) (per-subsystem status tags).
> This page stays as a short orientation. Two stale "OpenAI Realtime API" references
> were corrected below: every routed voice path is text-mode (the carrier owns the
> audio); the direct Realtime bridge (`voice/realtime.py`) is parked and unrouted.

This project is a multi-tenant AI-calling platform using Django (CRM, admin, webhooks) and FastAPI (high-performance async voice relay). 

## Core Services

1.  **Django (Backend CRM):**
    -   Handles multi-tenancy (data isolation via foreign keys and request context).
    -   Exposes a REST API for the frontend (React).
    -   Manages asynchronous tasks (Celery) for Google Calendar syncing, emails, and SMS.
    -   Provides webhook endpoints for voice providers (Twilio, Telnyx, Retell) to process post-call events.

2.  **FastAPI (Voice Relay):**
    -   Acts as the WebSocket intermediary between the telephony provider (Twilio `<ConversationRelay>`, Telnyx ConversationRelay) and the OpenAI chat-completions agent loop (text in, text out — the carrier owns the audio).
    -   Shares the Django database and ORM by invoking `django.setup()` on startup.
    -   Translates raw audio streams into system prompts and dynamically executes tool calls using Django services.

3.  **Scheduler (Daemon/Standalone):**
    -   A lightweight thread running either inside the FastAPI relay or via `manage.py run_scheduler`.
    -   Handles E2E retries for uncompleted calls, sweeps stale calls (never answered), sends 30-min/24-hour appointment reminders, and synchronizes new leads from Google Sheets.

4.  **Frontend (React/Vite):**
    -   Provides the tenant dashboard for lead management, AI agent configuration (knowledge base, prompts), scheduling, and telephony configuration.
    -   Built with Vite and TailwindCSS.

## Telephony Integration
-   **Twilio:** Configured per-tenant via OAuth/API keys. Generates TwiML `<Connect><ConversationRelay>` pointing to the FastAPI WebSocket. Employs AMD (Answering Machine Detection) to drop calls answered by voicemail.
-   **Telnyx:** Secondary provider, configured similarly using TeXML.
-   **Retell:** Third-party managed LLM wrapper.

## Data Persistence & Messaging
-   **PostgreSQL:** Primary relational database (models: Tenant, Lead, Appointment, CallLog).
-   **Redis & Celery:** Background task queue for high-latency external API calls (e.g., Google Calendar push, email/SMS dispatch).

## Diagram Flow
```mermaid
graph TD
    A[Frontend UI] -->|REST API| B(Django CRM)
    B --> C[(PostgreSQL)]
    B -->|Celery| D(Redis)
    D --> E(Background Tasks)
    E --> F[Google Calendar / SMTP / Twilio SMS]
    
    G[Twilio / Telnyx] <-->|WebSocket| H(FastAPI Voice Relay)
    H --> C
    H -->|HTTPS| I[OpenAI Chat Completions API]
    G -->|Webhooks| B
```
