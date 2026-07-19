# Security Regression Notes — the behavior floor (Phase 1H)

- **As of:** 2026-07-19, `integrate/phase1b-merge` @ `cdd134b`.
- **Purpose:** pin the security guarantees of the live-audit bugfix commit **`fe015b3`**
  ("Fix 4 API bugs found by a live curl audit") and the platform's standing safety
  invariants as **regression-blocking**: a change that weakens any behavior in this file
  must not merge, and the named tests are the enforcement mechanism. If one of those
  tests fails or is deleted/loosened, treat it as a security regression, not a flaky
  test.
- Route-level context lives in [ROUTE_INVENTORY.md](ROUTE_INVENTORY.md) (§3 for `fn_*`,
  §7 for accepted gaps); subsystem context in
  [ARCHITECTURE_CURRENT.md](ARCHITECTURE_CURRENT.md).

## 1. `fn_*` function-endpoint authentication (the auth-ordering fix)

**The bug:** the project-wide `JWTAuthentication` claims the `Bearer` scheme and runs in
DRF's `initial()` — *before* any view body. Retell sends
`Authorization: Bearer <RETELL_FUNCTION_TOKEN>` (not a JWT), so every mid-call function
call 401'd before `verify_function_token` could ever run. The endpoints were completely
unauthenticatable in production.

**The guaranteed shape** (all six endpoints in `backend/api/views.py`):

```python
@api_view(["POST"])
@authentication_classes([])          # ← disable DRF authentication for this view
@permission_classes([AllowAny])
def fn_check_availability(request):
    if not verify_function_token(request):
        return Response({"error": "unauthorized"}, status=401)
```

Load-bearing details — each is regression-blocking on its own:

- **`@authentication_classes([])` is mandatory; `AllowAny` alone is NOT enough.**
  DRF runs *authentication before permissions*, so with the default authenticators still
  active the JWT authenticator rejects the non-JWT bearer token in `initial()` and the
  view body is never reached. `AllowAny` only relaxes the later permissions step.
- **Decorator order matters:** `@authentication_classes([])` must sit *below*
  `@api_view` (decorators apply bottom-up; `@api_view` reads `.authentication_classes`
  at decoration time).
- **In-view token check:** `verify_function_token` (`backend/api/auth.py`) —
  constant-time `hmac.compare_digest` against `settings.RETELL["FUNCTION_TOKEN"]`;
  **fail-closed in production** (unset token ⇒ reject when `DEBUG=False`; dev-only
  fail-open), and a JWT-looking token is just a wrong token (401).
- The six protected endpoints (`backend/api/urls.py` → `/api/functions/...`):
  `fn_check_availability`, `fn_book_appointment`, `fn_appointment_booking`,
  `fn_send_notification`, `fn_log_callback`, `fn_mark_dnc`.

**Enforced by:** `backend/api/tests/test_function_endpoints.py` (correct token 2xx,
wrong/missing token 401, JWT-shaped token 401, per-view wiring assertions). Phase 1G
adds `backend/api/tests/test_fn_hardening.py` (booking replay idempotency, fail-closed
tenant resolution) on top of the same floor.

## 2. TwiML/TeXML injection safety — `voice/twiml_safe.py` is the single renderer

**The bug:** `api/views.py` and `voice/relay_server.py` each kept a hand-maintained copy
of the sample-TeXML builder and neither escaped the `voice` input. A `"` in the query
string closed the XML attribute, letting the remainder be parsed by the carrier as
sibling markup — attacker-supplied `<Redirect>`/`<Dial>` inside our `<Response>`. The
copy-divergence is what let it go unnoticed.

**The guarantees:**

- **One renderer.** Sample TwiML is rendered *only* by
  `backend/voice/twiml_safe.py` (`sample_twiml_xml`, `is_known_voice`, `SAFE_HANGUP`).
  Both consumers import it (`backend/api/views.py` and
  `backend/voice/relay_server.py`); reintroducing a local copy in either file is a
  regression even if the copy looks correct today.
- **Allowlist before render:** an unknown voice id renders `<Hangup/>` (`SAFE_HANGUP`),
  never a 4xx (the consumer is the carrier — an error body gives it no TeXML to act on)
  and never a default-voice fallback (a mislabeled sample is worse than none).
- **Escaping:** `quoteattr()` for attributes (it supplies its own quotes — always
  `voice={...}`, never `voice="{...}"`), `escape()` for text nodes.
- The relay's live-call markup (`_twiml` in `relay_server.py`) carries the same rules:
  the `provider` query param is **allowlisted (`twilio`/`telnyx`) before any
  interpolation**, voice ids are allowlisted against the catalogs (fallback + log — a
  live call never dies on a bad config value), and the greeting/name parameters go
  through `quoteattr()` (an `&` in a lead name like "Tom & Jerry" used to emit malformed
  XML and kill that lead's calls).
- `/voice/action` sanitizes transfer numbers to `[+0-9]` and renders `<Hangup/>` for
  anything unparseable — a broken payload must never leave dead air or dial free text.

**Enforced by:** `SampleTwimlInjectionTests` and `RelayTwimlInjectionTests` in
`backend/api/tests/test_pipeline.py` (both endpoints reject the same injection
payloads), plus Phase 1G's `backend/api/tests/test_twiml_parity.py` (both endpoints
demonstrably render *through* `voice.twiml_safe` — patched sentinel returned by both —
and share the refusal path for unknown voices).

## 3. Unvalidated-integer input guards

**The bug:** garbage in a query param or a persisted config field reached `int()` / the
ORM unguarded and surfaced as HTTP 500s.

**The guarantees:**

- `_int_param` (`backend/api/views.py`) parses bounded integer query params and
  **clamps** them. The clamp is load-bearing, not hygiene: an unclamped
  `?days=10000000000` raises `OverflowError` when the `timedelta` is *built*, upstream
  of `get_slots`' own window cap — `try/except` around `int()` alone would not catch it.
- Two deliberately different behaviors, both pinned:
  - `/api/availability` (read filter) → degrade to the default, 200;
  - `/api/settings/sheets` (persisted config a later sync acts on) → reject with 400
    (silently storing `1` for `"abc"` would misread the tenant's sheet on every import).

**Enforced by:** `backend/api/tests/test_input_validation.py`.

## 4. Standing invariants (predate `fe015b3`; equally regression-blocking)

| Invariant | Where enforced | Guard tests (examples) |
|---|---|---|
| Tenant isolation — every dashboard read/write is tenant-scoped (`require_tenant`); voice tools resolve leads tenant-scoped | `backend/tenants/utils.py`, `api/views.py`, `voice/tools.py` | `api/tests/test_isolation.py`, `VoiceToolTenantIsolationTests` |
| DNC suppression — DNC honored in code at the dial/SMS chokepoint; purge writes `SuppressedNumber` first; re-imported purged numbers are born DNC; post-call scoring never stomps a mid-call DNC status | `crm/utils/consent.py` (`can_call`), `crm/services/telephony*.py`, purge flow, `voice/postcall.py` | `Scenario10DncPurgeReimportTests`, disposition-routing tests, Phase 1E regression pack |
| Consent — inbound callers gain no outbound-marketing consent by calling in; STOP/`revoke_all` flips all channels with an audit row | `crm/utils/consent.py`, inbound webhook handlers | `Scenario09InboundCallerNoMarketingConsentTests`, `PrivacyEssentialsTests` |
| SlotHold confirmation — hold → read-back → finalize gate before booking; expiry; one active hold per lead | `crm/services/booking.py`, `voice/tools.py` | `SlotHoldConfirmationGateTests` |
| Double-book prevention — transactional `select_for_update` conflict re-check inside `create_booking` (the reason CI runs Postgres); Google-synced busy times also block slots | `crm/services/booking.py`, `crm/services/scheduling.py` (`_google_intervals`) | `Scenario04TwoCallersOneSlotTests`, `RaceSafeRescheduleTests`, `api/tests/test_scheduling_google.py` |
| Carrier webhook signatures — Twilio HMAC, Telnyx Ed25519, Retell SDK; fail-closed in production | `backend/api/auth.py` | pipeline/webhook tests (`SmsStatusWebhookTests`, `TelnyxSmsStatusWebhookTests`) |
| SSRF guard on tenant-supplied URLs — KB-ingestion fetches AND outbound tenant-webhook POSTs (`fire_webhook`) both pass through the same public-URL check | `voice/url_guard.py` (`is_safe_public_url`), `tenants/webhooks.py` | KB ingestion tests |
| Tenant-scoped recording access + safe storage — the `/api/calls/<pk>/recording` stream resolves the CallLog by `require_tenant` + `pk` (no user streams another tenant's audio); `store_recording` is dedup-guarded, size-capped and content-type-checked; HTTP Range is bounded (416 on an out-of-range start) | `api/views.py` (`call_recording`), `voice/recording.py` (`store_recording`) | `RecordingHardeningTests`, `test_duplicate_recording_webhook_one_file` (+ the tenant-isolation pack for the `require_tenant` scoping) |

## 5. Rules for future changes

1. **Never** remove/reorder `@authentication_classes([])` on a `fn_*` view, add a new
   `fn_*`-style endpoint without the same wiring, or move token verification out of the
   view body — and never assume `AllowAny` implies "auth disabled".
2. **Never** render carrier-facing XML outside `voice/twiml_safe.py` (samples) or the
   relay's allowlist+`quoteattr` path (live calls). New carrier XML goes *into*
   `twiml_safe.py`, with tests in both consumers.
3. **Never** feed a request-supplied integer into `int()`/`timedelta`/the ORM without a
   bound-and-clamp (or explicit 400) — copy `_int_param`'s contract.
4. The §4 invariants (tenant isolation, DNC, consent, SlotHold, double-book, webhook
   signatures, SSRF guard) are preserve-at-all-costs; parked modules must gain the same
   gates *before* they are ever routed (see
   [repository/PARKED_MODULE_INVENTORY.md](repository/PARKED_MODULE_INVENTORY.md) for
   the recorded preconditions for the still-parked `campaign_views`, which stays unrouted
   while its `Campaign`/`CampaignStep`/`LeadEnrollment` models are absent). Note:
   `tenants/webhooks.py` was reconciled onto the trunk **with** the SSRF
   guard already in place (it reuses `voice/url_guard.is_safe_public_url` before every
   outbound POST) — the exemplar of doing this correctly.
5. The named test modules are the floor, not the ceiling: extend them with any new
   attack shape you find; weakening or deleting them requires the same scrutiny as
   changing the code they guard.
