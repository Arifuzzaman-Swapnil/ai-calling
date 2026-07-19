# Route Inventory (Phase 1C)

Every HTTP/WebSocket entry point on `integrate/phase1b-merge` @ `cdd134b`, from the four route
sources: `backend/config/urls.py`, `backend/api/urls.py`, `backend/tenants/urls.py` (Django, all
mounted under `/api/` except the admin), and `backend/voice/relay_server.py` (FastAPI relay,
served separately by uvicorn on port 8001 behind `VOICE_PUBLIC_BASE`). The merge-recovery waves
**routed the formerly-parked view modules**: `api/billing.py`, `api/dashboard_views.py`,
`api/log_views.py` (wired in `backend/api/urls.py`) and `tenants/prompt_views.py`,
`tenants/template_views.py`, `tenants/team_views.py`, `tenants/onboarding_views.py` (wired in
`backend/tenants/urls.py`) — all are enumerated below, so this inventory is the current source of
truth over any lingering "parked" note in `docs/repository/PARKED_MODULE_INVENTORY`.

For each **public / webhook / fn_** route the table records: auth type, signature/token check,
tenant resolution, rate limit, idempotency, side effects. Authenticated dashboard routes are
summarized (they share one auth pattern).

## 0. Global request-processing defaults (config/settings.py)

| Setting | Value |
|---|---|
| Default authentication | `JWTAuthentication` (SimpleJWT; access 12h, refresh 14d). Populates `request.user` when a Bearer JWT is present. |
| Default permission | `AllowAny` — sensitive views must (and do) set `IsAuthenticated`/`IsAdminUser` explicitly |
| Global throttles | `AnonRateThrottle` **60/min per IP**, `UserRateThrottle` **600/min per user**; extra scope `public_write` **20/min** |
| Bearer-scheme trap | JWTAuthentication claims the `Bearer` scheme and 401s in DRF `initial()` **before permissions run** — so a view gated by its own bearer token must also set `@authentication_classes([])`. This is the preserved fn_* security bugfix; `AllowAny` alone is NOT enough. |
| Django admin | `/admin/` — session auth, staff only (config/urls.py) |
| Media | `/media/*` served only when `DEBUG=True` |

## 1. Public unauthenticated endpoints (Django)

| Route | Method | Auth | Signature/token check | Tenant resolution | Rate limit | Idempotency | Side effects |
|---|---|---|---|---|---|---|---|
| `/api/health` | GET | AllowAny | none | none | anon 60/min | read-only | none |
| `/api/health/workers` | GET | AllowAny | none | none | anon 60/min | read-only | Celery `inspect().ping()` (broker round-trip, no writes) |
| `/api/leads/intake` | POST | AllowAny | none (public form intake) | `tenant` slug in body/query → authenticated user's tenant → else **400** (single-tenant dev fallback intentionally removed — fail-closed) | `IntakeTenantThrottle` scope `public_write` **20/min keyed per tenant slug** (per IP when no slug) | 24h phone dedupe per tenant returns the existing lead (`deduped: true`) instead of creating | Creates `Lead`; `SuppressedNumber` check → suppressed numbers created DNC-from-birth with all consents stripped and **never dialed**; `call_now` may trigger an outbound call |
| `/api/voice/sample-twiml` | GET/POST | AllowAny | **none — public and unsigned by design** (carrier TwiML fetch) | none (platform-level Telnyx env creds) | anon 60/min | re-fetch re-arms the same recording (best-effort, exception-swallowed) | Renders via `voice/twiml_safe.py` (single shared safe renderer). Guard order is load-bearing: `is_known_voice` allowlist **before** the Telnyx recording side effect; unknown voice → `SAFE_HANGUP`, no carrier API call |
| `/api/auth/signup` | POST | AllowAny | none | creates a new Tenant + owner User | anon 60/min | none (duplicate username rejected by model constraint) | User + Tenant creation |
| `/api/auth/login` | POST | AllowAny (SimpleJWT `TokenObtainPairView`) | password check | n/a | anon 60/min | read-only | issues access+refresh JWTs |
| `/api/auth/refresh` | POST | AllowAny (SimpleJWT `TokenRefreshView`) | refresh-token validation | n/a | anon 60/min | read-only | issues new access JWT |
| `/api/integrations/google/callback` | GET | AllowAny | **signed OAuth `state`** (`google_calendar.user_id_from_state`) + Google `code` exchange | user recovered from state → `tenant_for_user(user)` | anon 60/min | token re-exchange fails safely → redirect `?google=error` (no detail leak) | Stores `GoogleAccount` tokens, kicks off first event sync, redirects to the frontend |

### Self-serve appointment management (public, capability-token-gated)

All five routes resolve the appointment by `reschedule_token` (UUID capability URL sent to the
lead); a wrong token is a plain 404. Anon 60/min. Mutating routes additionally require a light
identity proof: exact email match **or** phone last-4 (`_verify_identity`) → else 403.

| Route | Method | Extra check | Idempotency | Side effects |
|---|---|---|---|---|
| `/api/appointments/manage/<token>` | GET | none (masked output: email/phone redacted) | read-only | none |
| `.../verify` | POST | returns `verified` bool | read-only | none |
| `.../slots` | GET | none | read-only | none |
| `.../reschedule` | POST | identity proof | `scheduling.reschedule_booking` re-checks the slot transactionally (double-book guard); conflicts → 409 | Appointment moved + reschedule confirmation SMS/email tasks |
| `.../cancel` | POST | identity proof | cancel of a cancelled appointment is a no-op status write | `scheduling.cancel_booking` + cancellation email task |

## 2. Carrier webhooks (Django)

All are `POST`, `AllowAny` as the DRF permission, with the **real gate being the per-carrier
signature check as the first statement of the view** (401 on failure). Every verifier fails
**closed in production** and open only in `DEBUG` with no secret configured (`api/auth.py`).
Rate limit: anon 60/min per IP (DRF default).

| Route | Signature check | Tenant resolution | Idempotency | Side effects |
|---|---|---|---|---|
| `/api/webhooks/retell` | `X-Retell-Signature` via Retell SDK (`verify_retell_webhook`) | from call `metadata` (`lead_id` + optional `tenant_id` filter); unknown lead → 404 | `CallLog.update_or_create(retell_call_id=...)` — replays upsert the same row. **Post-call messaging re-fires on redelivery** (see §6) | CallLog upsert, lead field/score/status update (`score_lead`), disposition messaging (confirmation / retry / follow-up SMS) |
| `/api/webhooks/telnyx` | Ed25519 over `"{timestamp}\|{body}"` vs portal public key (`verify_telnyx_webhook`) | via `CallLog` lookup (`retell_call_id="telnyx:{call_sid}"`) | only transitions **non-terminal** statuses (`ended/no_answer/failed` excluded from the queryset) | `call.hangup`: no-transcript → `mark_no_answer` (schedules retry), else status=`ended`; `call.recording.saved` → store recording |
| `/api/webhooks/sms-status/twilio` | `X-Twilio-Signature` (`RequestValidator`) | none — `Message` by `provider_sid` | terminal-status overwrite; unknown sid logged, never 500 | `Message.status` update |
| `/api/webhooks/sms-status/telnyx` | Ed25519 (as above) | none — `Message` by payload `id` | same | `Message.status` update |
| `/api/webhooks/recording/twilio` | `X-Twilio-Signature` | via `CallLog` found by **our own** `call_sid`/`lead_id` query params (stamped on the callback URL at recording start — carrier ids are not trusted for reconciliation) | skips when no CallLog match; storage no-ops if already stored | downloads `RecordingUrl` + stores on the CallLog (tenant Twilio creds for auth) |
| `/api/webhooks/recording/telnyx` | Ed25519 | same own-params scheme | Celery `task_id="fetch-recording:telnyx:{call_sid}"` dedupes concurrent fetches; whichever of webhook/relay-backstop runs first wins, the other no-ops on `recording_file` | enqueues `fetch_telnyx_recording_task`, which pulls the finished audio from **Telnyx's native recordings API** (`GET /v2/recordings` filtered by `call_session_id`) on a worker. Telnyx auto-records at the TeXML-application level, so the relay-hangup backstop (§6 `_finalize`) is the primary Telnyx fetch path; this route is the redundant webhook trigger |
| `/api/messages/send` | `X-Twilio-Signature` (**inbound Twilio SMS webhook**, despite the generic name) | none — `Lead` by `lead_id` (lookup unscoped; the signature is the gate — see §6) | STOP is naturally idempotent; send path enqueues a fresh SMS per call | `STOP/STOPALL/UNSUBSCRIBE/CANCEL` → `revoke_all` (all consents + DNC); otherwise `send_sms_task` |

### Billing webhook (Stripe)

Same public-but-signed shape as the carrier webhooks; `api/billing.py`, `AllowAny` as the DRF
permission with the Stripe signature as the real gate.

| Route | Signature check | Tenant resolution | Idempotency | Side effects |
|---|---|---|---|---|
| `/api/webhooks/stripe` | `Stripe-Signature` via `stripe.Webhook.construct_event` + `STRIPE_WEBHOOK_SECRET` (**400** on bad/missing signature). **No secret configured → 200 no-op** (never 500s) | `checkout.session.completed` → `Subscription` by `client_reference_id` (tenant id); `customer.subscription.updated\|deleted` → `Subscription` by `stripe_subscription_id` | replays reapply the same state (get + field write); unknown subscription/tenant → silently ignored, still 200 | stores the Stripe customer/subscription ids; on a status change maps the price id → plan and calls `Subscription.apply_plan` (`starter`/`pro`/`free`) |

Note: **outbound** tenant webhooks (`TenantWebhook`, fired by `tenants.webhooks.fire_webhook` — e.g.
the `call.quality_alert` from post-call QA) are HTTP calls **we make to the tenant**, not entry
points, so they are out of scope for this inventory. There is no inbound tenant-webhook management
route in `backend/tenants/urls.py`.

## 3. Mid-call function endpoints (`fn_*`) — the preserved security bugfix

Six routes, all `POST`. Shared wiring (regression-tested by
`api/tests/test_function_endpoints.py`; **do not weaken**):

- `@authentication_classes([])` **below** `@api_view` (decorators apply bottom-up; `@api_view`
  reads the attribute at decoration time) — disables JWTAuthentication so the non-JWT bearer
  token ever reaches the view. `AllowAny` alone does NOT work: authentication runs before
  permissions.
- First statement: `verify_function_token(request)` — constant-time compare
  (`hmac.compare_digest`) of `Authorization: Bearer <RETELL_FUNCTION_TOKEN>`. Fail-closed in
  production when the token is unset; fail-open only in `DEBUG`.
- Rate limit: anon 60/min per IP (no authenticated user on these).
- Tenant resolution: **implicit via the resolved lead** (`_resolve_lead`: `lead_id` int-guarded,
  else normalized `phone` as the agent's primary key) — there is no explicit tenant parameter.
- Contract: mid-call errors return polite 200 responses (never a 500 into the agent's ear).

| Route | Reads/creates lead | Idempotency | Side effects |
|---|---|---|---|
| `/api/functions/check-availability` | read (`_resolve_lead`, no create) | read-only | none — scheduling lookups only; failures → apologetic 200 |
| `/api/functions/book-appointment` | **`create=True`** — may create a lead from phone (see §6 tenant-NULL gap) | none at the endpoint; `booking.book_for_lead` → `scheduling.create_booking` runs the transactional row-lock + re-check (the actual double-book guard); conflict → polite 200 | lead contact-field updates, `Appointment` create, lead → booked |
| `/api/functions/appointment-booking` | read (no create) | **none — a retry re-sends the confirmation SMS/email** (known gap, workstream 1G) | `notify_booking` (SMS + email) for the latest appointment; lead → booked |
| `/api/functions/send-notification` | **`create=True`** (see §6) | none — each call appends a new note | `CallLog` note row (`call_type="notification"`) |
| `/api/functions/log-callback` | read by int-guarded `lead_id` only | last-write-wins on the same lead | lead callback time/reason, status/disposition → callback |
| `/api/functions/mark-dnc` | read (no create) | `revoke_all` is idempotent (already-revoked consents stay revoked) | full consent revocation + DNC + suppression; always a courteous 200 |

## 4. Authenticated dashboard API (summary)

Uniform pattern: `IsAuthenticated` (JWT) + `require_tenant(request)` (owner-or-membership; no
tenant → 403 "No tenant for this account") with **every queryset explicitly filtered by that
tenant**. Rate limit: user 600/min. No signatures. Mutations are ordinary CRUD; noteworthy
guards/side effects called out. Two deviations from the base pattern are noted per-row: some routes
raise the bar to **`IsTenantAdmin`** (all prompt routes; team invites + members), and a few resolve
the tenant via `request.user.memberships.first().tenant` (billing, team, onboarding) rather than
`require_tenant`.

| Group | Routes | Notes |
|---|---|---|
| Calls | `POST /api/calls/start` | dials an outbound call for a tenant-scoped lead (409 when not startable) |
| Leads | `GET /api/leads`, `GET/DELETE /api/leads/<pk>`, `POST .../restore`, `POST .../purge`, `POST .../call`, `POST .../dnc`, `POST .../script`(GET/PATCH), `POST .../script/generate`, `POST .../message` | soft-delete/restore/purge lifecycle; purge requires typed phone confirmation and, for a DNC lead, writes a `SuppressedNumber` **before** deleting (suppression survives purge — Part P1.11); `dnc` → `revoke_all`; purge/dnc are audit-logged |
| Recordings | `GET /api/calls/<pk>/recording` | tenant-scoped; single-range `Range` support (206/416) |
| Appointments | `GET/POST /api/appointments` | create books via `scheduling.create_booking` (same double-book guard) + confirmation messaging; 409 on conflict |
| Availability | `GET /api/availability` | `_int_param` bounded-int guard (`days`≤365, `limit`≤100) — the OverflowError fix; part of the preserved bugfix set |
| Metrics / Calendar | `GET /api/metrics`, `GET /api/calendar` | read-only aggregates; `_parse_range_param` guards range input |
| Dashboards | `GET /api/calls/live`, `GET /api/metrics/funnel`, `GET /api/exports` | `dashboard_views`; `require_tenant`-scoped read-only. `calls/live` = active (`registered`/`ongoing`) calls; `metrics/funnel` = lead-stage funnel + conversion rates; `exports` streams a tenant-scoped CSV (`?entity=leads\|appointments\|calls`) |
| Logs | `GET /api/logs/system`, `GET /api/logs/activity`, `GET /api/logs/calls` | `log_views`; tenant-scoped via `tenant_for_user`. A **staff** user may pass `?scope=all` (optionally `?tenant_id=`) for cross-tenant rows; `logs/system` returns raw tracebacks to staff only. Bounded `?since_hours`/`?limit` guards |
| Billing | `POST /api/billing/checkout`, `POST /api/billing/portal` | `api/billing.py`; tenant via `memberships.first()`. Both **503** when `STRIPE_SECRET_KEY` is unset; create a Stripe Checkout / customer-portal session (Stripe API side effect, no local writes). Stripe's inbound webhook is in §2 |
| Tasks / TimeOff | `GET/POST /api/tasks`, `GET/PATCH/DELETE /api/tasks/<pk>`, same for `/api/timeoff` | tenant-scoped CRUD |
| Google | `GET .../google/status`, `POST .../connect`, `POST .../sync`, `POST .../disconnect` | per-user+tenant `GoogleAccount`; sync imports busy events (feeds the no-double-book port) |
| Settings | `GET/PATCH /api/settings/agent\|telephony\|scheduling\|google`, `GET /api/settings/voices`, `GET .../voices/<provider>/<voice_id>/sample`, `GET/POST/DELETE(+sync) /api/settings/sheets*`, `GET/POST/DELETE(+rebuild) /api/settings/knowledge*` | voice ids validated against the catalog on write (render-time allowlist still applies as backstop); secrets masked on read |
| Prompts (A/B) | `GET/POST /api/settings/prompts`, `GET /api/settings/prompts/report`, `GET/PUT/PATCH/DELETE /api/settings/prompts/<pk>`, `POST .../activate`, `POST .../deactivate` | `prompt_views`; **`IsTenantAdmin`**; per-tenant `AgentPrompt` versions. New versions start inactive; `activate` is exclusive by default (or a weighted A/B pool with `{"exclusive": false}`); `report` aggregates live per-version outcomes over `CallLog.prompt` — booking rate + `analysis__ai_score`/objection/hallucination |
| Templates | `GET/POST /api/settings/templates`, `GET/PUT/PATCH/DELETE /api/settings/templates/<pk>`, `POST .../preview`, `POST .../test` | `template_views`; `require_tenant`-scoped `MessageTemplate` CRUD. `preview` renders the Django-template body with dummy context; `test` sends a real SMS via the tenant's Twilio creds and **refuses a suppressed/DNC number (409)** |
| Team | `POST /api/team/invites`, `POST /api/team/invites/accept`, `GET /api/team/members` | `team_views`; tenant via `memberships.first()`. `invites` + `members` are **`IsTenantAdmin`**, `accept` is `IsAuthenticated`. Invite creates a 7-day `TenantInvite` + emails the link; accept consumes the token → `TenantMembership` (rejects a user who already belongs to a tenant) |
| Onboarding | `POST /api/onboarding/wizard` | `onboarding_views`; tenant via `memberships.first()`. Writes `TenantConfig` (business/agent profile + industry-flavored prompt) and best-effort ingests the entered business facts into the knowledge base (chunk + embed) so the agent is informed from day one |
| Sandbox agent | `POST /api/agent/test/start\|turn\|end` (`tenants/sandbox_views.py`, renamed from `test_views.py` to dodge Django's `test*.py` discovery glob) | in-browser test agent; sessions flagged `is_test` — test bookings are saved but **never block real availability**, and test sessions are excluded from post-call analysis |
| Auth | `GET /api/auth/me` | current user + tenant |

## 5. Platform admin (staff only)

`IsAdminUser` (staff flag), cross-tenant by design: `GET /api/admin/tenants`,
`GET /api/admin/tenants/<pk>`, `POST /api/admin/tenants/<pk>/suspend`, `GET /api/admin/audit`,
`GET/PUT /api/admin/openai-key` (platform OpenAI key, masked on read). Plus the Django admin at
`/admin/` (session auth). Rate limit: user 600/min.

## 6. FastAPI relay (`voice/relay_server.py`, port 8001 behind `VOICE_PUBLIC_BASE`)

The relay bridges carrier ConversationRelay ⇄ the OpenAI agent. **No route carries a signature
check** — these URLs are handed to the carrier in TwiML/TeXML and fetched by it directly; the
defense is allowlisting + safe rendering + no data exposure (see Known gaps). Its startup hook
also hosts the DB-driven scheduler thread (`SCHEDULER_ENABLED` toggle) — retries, reminders,
sheet polling.

| Route | Method | Auth | Tenant resolution | Idempotency | Side effects |
|---|---|---|---|---|---|
| `/voice/twiml` | GET/POST | none (carrier fetch) | `tenant_id` param → lead's tenant → dialed number (`TenantPhoneNumber.e164`); inbound lead by caller-ID within that tenant | re-fetch renders the same XML; Telnyx recording start deduped by Celery `task_id="start-recording:telnyx:{call_sid}"` | Renders `<Connect><ConversationRelay>` markup. Guards (preserved bugfix set): `provider` allowlisted (`twilio`/`telnyx` else configured default) **before** interpolation; voice id allowlisted against the catalog (fallback + log — a live call never dies on a bad config value); `quoteattr()` on greeting/params (the `&`-in-name XML bug); Telnyx → enqueue the recording-start task, which now only marks the `CallLog` `pending` (Telnyx **auto-records** at the TeXML-application level, so no start-API call is issued — the audio is pulled at hangup, see `_finalize` / `/voice/recording-callback` below) |
| `/voice/health` | GET | none | none | read-only | none |
| `/voice/action` | GET/POST | none | none | pure render | `<Connect action>` target: HandoffData `transfer` → `<Dial>` with the number sanitized to `[+0-9]` only; anything else/unparseable → `<Hangup/>` (a broken payload must never leave dead air) |
| `/voice/recording-callback` | GET/POST | none | via our own `call_sid`/`lead_id` query params (carrier payload shape deliberately ignored) | Celery `task_id="fetch-recording:telnyx:{call_sid}"` | enqueues `fetch_telnyx_recording_task` — the verified pull of the recording from Telnyx's native recordings API (`GET /v2/recordings` by `call_session_id`) |
| `/voice/sample-twiml` | GET/POST | none | none | re-fetch re-arms recording (best-effort) | Twin of the Django route (§1): `twiml_safe.is_known_voice` allowlist **before** the Telnyx recording side effect; unknown → `SAFE_HANGUP` |
| `/voice/relay` | WebSocket | none (URL issued in our own TwiML; carrier connects) | from the `setup` message's `customParameters` (`lead_id`, `tenant_id`, `provider`, `direction`) | session keyed by callSid; `_finalize` guarded by `session.ended` (runs once) | The live call: agent turns (OpenAI), tool side effects — SlotHold **hold → read-back → finalize** confirmation gate with the transactional double-book guard (`crm/services/booking.py`), DNC marking, transfer/end arming — recording start, per-turn state persistence, and on disconnect `_finalize` → `voice/postcall.save_call` (CallLog + transcript, lead re-score with DNC/callback statuses protected from being stomped, post-call SMS, analysis dispatch, Telnyx recording backstop fetch) |

## 7. Known gaps / accepted risks (documented here, owned elsewhere — do not "fix" silently)

| Gap | Where | Status |
|---|---|---|
| `fn_appointment_booking` retry re-sends the confirmation SMS/email | §3 | Workstream **1G** (reuse SlotHold/appointment idempotency; replay must return the original result) |
| `_resolve_lead(create=True)` can create `tenant=NULL` leads | `fn_book_appointment`, `fn_send_notification` | Workstream **1G** (fail-closed tenant resolution) |
| Retell webhook redelivery re-fires post-call messaging (CallLog upsert itself is idempotent) | §2 | mitigated by signature (only Retell can replay); candidate for a processed-event guard in a later phase |
| Relay HTTP routes + `sample-twiml` accept unsigned requests | §1, §6 | by design for carrier fetches; mitigated by provider/voice allowlists, `twiml_safe`, number sanitization, and no data in responses. Carrier signature validation on TwiML fetches is future hardening |
| `/api/messages/send` lead lookup is tenant-unscoped | §2 | gate is the Twilio signature; tighten when tenant-scoped inbound numbers land |
| `manage_*` identity proof is email or phone-last-4 | §1 | accepted light verification for self-serve links (token is the primary secret) |

**Invariants to preserve on any route change:** fn_* auth wiring (`@authentication_classes([])`
+ `verify_function_token`), `voice/twiml_safe.py` as the single safe TwiML renderer, `_int_param`
bounded-int guards, tenant scoping via `require_tenant`, DNC suppression + consent revocation
paths, and the SlotHold confirmation / double-book guard.
