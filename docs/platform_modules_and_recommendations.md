# Platform Modules & Recommendations

Below is a complete breakdown of the AI Calling Platform's current architecture, followed by my strategic recommendations for new modules to build and fine-tuning optimizations we can apply to make this a truly enterprise-grade product.

---

## 1. Current Module Architecture

The backend is organized into 5 primary Django applications (Modules), each containing specific Submodules and Functions.

### A. `tenants` (Multi-Tenancy & Platform Administration)
Manages the SaaS logic, user isolation, and platform-wide configuration.

*   **Submodules:**
    *   `models.py`: Defines `Tenant`, `TenantConfig`, `Subscription`, `UsageRecord`, `AuditLog`, `KnowledgeSource`.
    *   `auth_views.py`: Authentication endpoints (`signup`, `impersonate`, `me`).
    *   `config_views.py`: Tenant settings (`agent_settings`, `telephony_settings`, `google_settings`, `voices`).
    *   `kb_views.py`: Knowledge base management (`knowledge`, `knowledge_rebuild`).
    *   `admin_views.py`: Superadmin controls (`tenants_list`, `tenant_suspend`, `audit_feed`, `openai_key`).
    *   `sheets_views.py`: Google Sheets syncing logic (`sheets`, `sheet_sync`).
    *   `team_views.py`: RBAC and team invites.
    *   `template_views.py` & `campaign_views.py`: Omni-channel messaging templates and automated outreach campaigns.
    *   `onboarding_views.py`: First-time setup wizard.
    *   `usage.py` & `audit.py`: Usage metered tracking and security auditing.

### B. `crm` (Customer Relationship Management)
Handles business data (leads, appointments, tasks) for the tenants.

*   **Submodules:**
    *   `models.py`: `Lead`, `CallLog`, `Appointment`, `Task`, `Message`, `GoogleCalendarEvent`, `CampaignStep`.
    *   `services/booking.py`: Functions to create and manage local appointments.
    *   `services/google_calendar.py`: OAuth sync and calendar event imports.
    *   `services/lead_score.py`: AI-driven lead scoring (`score_lead`).
    *   `services/scheduling.py`: Availability slot calculation based on business hours.
    *   `services/retell.py`: Triggering outbound calls via Retell AI (`trigger_outbound_call`).
    *   `tasks.py` & `tasks_analysis.py`: Celery background jobs (Call log processing, transcript analysis, automated follow-ups).
    *   `utils/dedupe.py` & `utils/validate.py`: Data integrity checks.

### C. `api` (External Integrations & User Endpoints)
The bridge between the frontend, the AI voice providers, and the CRM.

*   **Submodules:**
    *   `views.py`: Core REST endpoints (`leads_intake`, `calls_start`, `fn_book_appointment`, `fn_check_availability`, `manage_reschedule`).
    *   `dashboard_views.py`: Analytics endpoints (`funnel_metrics`, `live_calls`, `export_csv`).
    *   `auth.py`: Webhook signature validation for external providers (`verify_retell_webhook`, `verify_twilio_webhook`, `verify_telnyx_webhook`).
    *   `billing.py`: Stripe checkout and customer portal integrations.

### D. `voice` (Self-Hosted AI Voice Engine)
A custom WebSocket-based voice agent bypassing strict reliance on third-party voice SDKs.

*   **Submodules:**
    *   `relay_server.py`: Twilio/Telnyx Conversation Relay WebSocket handler.
    *   `agent.py`: The core LLM state machine.
    *   `rag.py`: Retrieval-Augmented Generation for the Knowledge Base.
    *   `tools.py`: OpenAI function definitions (e.g., `check_availability`, `book_appointment`, `transfer_call`).
    *   `script.py`: Pre-call dynamic script generation for the AI.
    *   `extract.py` & `postcall.py`: Post-call data extraction and summarization.

### E. `templates_sms` (Omnichannel Messaging)
*   **Submodules:**
    *   `messages.py`: Dynamic template rendering for SMS and Email (using Jinja2/Django templating).

---

## 2. Recommendations for New Modules

To elevate this platform from a great tool to a highly scalable, premium SaaS, I recommend adding the following modules:

> [!TIP]
> **1. Advanced Inbound Call Routing (IVR) Module**
> Currently, the system excels at outbound and basic inbound. We should add an interactive visual flow builder so businesses can configure routing before the AI answers. E.g., "Press 1 for Support (routes to human), Press 2 for Sales (routes to AI)."

> [!TIP]
> **2. Native Drip Campaigns & Automations Module**
> The CRM has basic campaigns, but we need a "Workflow Engine" module.
> *   *Functions:* Trigger AI Call if Lead opens email; Send SMS 24 hours after a missed AI Call; Move lead to "DNC" if they say a specific trigger word on the call.

> [!TIP]
> **3. Agency / White-Label Partner Portal Module**
> We built the foundation for `parent_agency_id`, but we need a dedicated UI for agencies.
> *   *Functions:* Agency-level analytics, unified billing (markup margins on AI minutes), custom domain CNAME mapping, and custom SMTP settings.

> [!TIP]
> **4. Third-Party App Marketplace Module (Zapier / Make)**
> Instead of building every integration natively, expose a secure REST/Webhook layer designed specifically for Zapier, Make, and GoHighLevel.
> *   *Functions:* OAuth2 app credentials generation, inbound webhooks for creating leads, outbound webhooks for call completion.

> [!TIP]
> **5. Real-Time Whisper & Barge-In Module**
> For high-ticket sales, give the tenant owner the ability to listen to the AI live on the dashboard and "whisper" instructions to the AI prompt mid-call, or click a button to instantly hijack the call and take over from the AI.

---

## 3. Recommended Fine-Tuning & Optimizations

To improve latency, cost, and AI realism, here is what we must fine-tune next:

> [!IMPORTANT]
> **A. LLM Prompt Fine-Tuning & Caching**
> *   **Issue:** Supplying the entire Knowledge Base via RAG on every turn increases latency and token costs.
> *   **Fix:** Implement **Semantic Cache** (using Redis) to instantly answer common questions (e.g., "What are your hours?") without hitting OpenAI.

> [!IMPORTANT]
> **B. Voice Latency Optimization**
> *   **Issue:** Multi-step function calls (e.g., `check_availability` -> LLM thinks -> responds) can cause a 2-3 second silence.
> *   **Fix:** Implement **Filler Word Streaming**. While the tool executes, the voice engine should instantly stream "Let me check my calendar..." or "Give me one second..." to prevent the user from thinking the call dropped.

> [!IMPORTANT]
> **C. Automated Quality Assurance (A/B Testing)**
> *   **Fix:** Allow tenants to create A/B tests for their `agent_prompt`. The system will alternate between Prompt A and Prompt B for 100 calls, and automatically report which one resulted in a higher booking conversion rate.

> [!IMPORTANT]
> **D. Advanced Interruption Handling**
> *   **Fix:** Fine-tune the voice engine's "endpointing" threshold. If the AI is speaking and the user says "Uh huh", the AI should NOT stop speaking. It should only stop if the user speaks a complete phrase (e.g., "Wait, I have a question").

## Next Steps
Please review these recommendations. If any of the **New Modules** or **Fine-Tuning Optimizations** catch your eye, let me know which one you'd like to implement first, and I will begin drafting the code!
