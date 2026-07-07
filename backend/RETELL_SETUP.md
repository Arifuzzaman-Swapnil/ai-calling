# Retell Dashboard Setup — exact step-by-step (matches this backend)

This is the complete list of changes to make in the Retell dashboard so your **Single-Prompt
agent (Hailey, `agent_…13e`)** talks to **this Django backend**. Every URL / header / field name
below is taken from the actual code, so copy them exactly.

Replace `{NGROK}` everywhere with your public backend URL (e.g. `https://abc123.ngrok-free.app`).
Replace `MYTOKEN` with whatever you set in `.env` as `RETELL_FUNCTION_TOKEN`.

---

## STEP 0 — Make the backend reachable (do this first)

```bash
# terminal 1
cd backend && .venv/Scripts/activate && python manage.py runserver
# terminal 2
ngrok http 8000        # copy the https URL → this is {NGROK}
```

In `backend/.env` set:
```
PUBLIC_BASE_URL=https://abc123.ngrok-free.app      # = {NGROK}
DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1,.ngrok-free.app
RETELL_API_KEY=...            # Retell dashboard → API Keys
RETELL_AGENT_ID=agent_…13e    # this agent's id (top of its page)
RETELL_FROM_NUMBER=+1...       # Retell → Phone Numbers (assigned to this agent)
RETELL_FUNCTION_TOKEN=MYTOKEN  # any secret string (you choose)
RETELL_WEBHOOK_SECRET=         # leave blank for first tests; set later for prod
```
Restart `runserver` after editing `.env`.

> Quick check: open `{NGROK}/api/health` in a browser → should show `{"status":"ok"}`.

---

## STEP 1 — Replace the system prompt

Left editor (currently "Legacy Solution Law Firm / UTC+6"):
- Select all (Ctrl+A) → delete → paste the entire contents of
  [`knowledge/agent_prompt_realestate.md`](knowledge/agent_prompt_realestate.md).

This sets identity (Jahid Khan / Coldwell Banker), phone-as-primary-key logic, Eastern timezone,
and the compliance guardrails.

---

## STEP 2 — Repoint the 4 custom functions (Functions panel → ✏️ on each)

Keep the **function names exactly as they are**. Only change the **URL**, **parameters**, and add an
**Authorization header**. For every function add this header:

```
Authorization: Bearer MYTOKEN
```

### 2a. `check_availability_cal`
- **URL:** `{NGROK}/api/functions/check-availability`  (method POST)
- **Parameters** (add each as a string property):
  | name | type | description (helps the LLM fill it) |
  |---|---|---|
  | `date` | string | Requested date as YYYY-MM-DD |
  | `time` | string | Requested time, e.g. "2:00 PM" or "14:00" |
  | `phone` | string | Caller's phone number |
- Returns spoken text + a `slots` list. If the asked time is free → confirms it; else offers nearest.

### 2b. `book_appointment_cal`
- **URL:** `{NGROK}/api/functions/book-appointment`
- **Parameters:** `name`, `email`, `phone`, `summary`, `date`, `time` (all string).
- Resolves/creates the lead **by phone**, saves the confirmed name/email, books on the native calendar.

### 2c. `appointment_booking`
- **URL:** `{NGROK}/api/functions/appointment-booking`
- **Parameters:** `phone` (string).
- The confirmation step — marks booked and sends the SMS + email confirmation.

### 2d. `send_notification`
- **URL:** `{NGROK}/api/functions/send-notification`
- **Parameters:** `phone` (string), `summary` (string).
- Stores the whole chat/summary on the lead (shows in the dashboard timeline).

> `phone` / `name` / `email` / `summary` also arrive automatically from dynamic variables, so even if
> the model forgets to pass them the backend can still resolve the lead. Defining them as parameters
> is still recommended.

---

## STEP 3 — `end_call`

Native Retell function — **leave it as is**, no URL needed.
(Optional: if you add a `transfer_call`, point it at `{{transfer_number_default}}`.)

---

## STEP 4 — Dynamic variables (fallbacks)

The backend sends these on every outbound call (from `build_dynamic_variables`):
`name, phone, email, summary, first_name, last_name, service_interest, message, lead_id,
transfer_number_default, transfer_number_fallback`.

In **Security & Fallback → Default Dynamic Variables → Set Up**, add fallback values for at least
`name`, `phone`, `email`, `service_interest` so a missing variable never breaks a call.

---

## STEP 5 — Webhook (Webhook Settings)

- **Agent-Level Webhook URL:** change it **from the n8n URL** to:
  ```
  {NGROK}/api/webhooks/retell
  ```
- **Webhook Events:** enable **call_analyzed** (the backend only processes that event; it just
  acknowledges `call_started`/`call_ended`).
- Signing: for first tests keep `RETELL_WEBHOOK_SECRET` **blank** in `.env` (backend allows it through
  in dev). For production, turn on signing in Retell and put the secret in `.env` →
  `RETELL_WEBHOOK_SECRET` (verified via the `X-Retell-Signature` header).

> Important: post-call processing needs `call.metadata.lead_id`. For **backend-initiated** calls this
> is set automatically (the backend attaches `metadata={lead_id,…}`). So always start calls through the
> backend (`/api/calls/start`, admin, `test_call`, intake, or sheet) — not by dialing from Retell
> directly — otherwise the webhook can't match a lead.

---

## STEP 6 — Post-Call Data Retrieval (so the dashboard fills in)

Under **Post-Call Data Extraction → Post Call Data Retrieval → Add**, define these fields with
**exactly these names** (the webhook reads them from `custom_analysis_data`):

| Field name | Type | Notes |
|---|---|---|
| `disposition` | string (enum) | one of: `booked_appointment, transferred_to_human, requested_callback, qualified_manual_followup, interested_not_ready, no_answer, voicemail, wrong_number, do_not_contact, spam` |
| `target_locations` | string | where they want to buy/rent |
| `property_type` | string | single-family/condo/etc. |
| `timeline` | string | e.g. "this week", "1-3 months" (drives hot/warm scoring) |
| `financing_status` | string | pre-approved/cash/exploring |
| `budget_min` | number | |
| `budget_max` | number | |
| `appointment_interest` | string | yes/no (drives scoring) |

You can keep the existing `appointment_booked` / `chosen_date_and_chosen_time` too — they don't hurt.
The built-in **Call Summary / Call Successful / User Sentiment** are also read automatically.

---

## STEP 7 — Number + Publish

- Make sure a **Phone Number** is assigned to this agent (Retell → Phone Numbers). Put it in `.env`
  as `RETELL_FROM_NUMBER`.
- Click **Publish** (top-right) once everything is set.

---

## STEP 8 — Test (in order)

1. **Backend → call trigger:** `python manage.py test_call --phone +1YOURNUMBER`
   → your phone should ring and Hailey should talk.
2. Watch **terminal 1** (runserver): you'll see `POST /api/functions/check-availability`,
   `…/book-appointment`, etc. as the agent calls them, then `POST /api/webhooks/retell` at the end.
3. Open the dashboard (`/admin` or the React app) → the lead now has the call transcript, summary,
   score, and (if booked) an appointment + confirmation message.
4. Also try **Test LLM** (text) and **Test Audio** in Retell before a real call.

---

## STEP 9 — Troubleshooting

| Symptom | Cause → fix |
|---|---|
| Function returns `{"error":"unauthorized"}` | Header missing/wrong → `Authorization: Bearer MYTOKEN` must equal `.env RETELL_FUNCTION_TOKEN`. |
| "I'm having trouble checking the calendar" | Outside working hours / lead-time buffer → pick a **Mon–Fri 10 AM–6 PM ET** slot 3+ days out, or adjust `SCHEDULING` in `config/settings.py`. |
| Webhook returns 404 "lead not found" | Call wasn't started by the backend (no `metadata.lead_id`) → start via `/api/calls/start`/`test_call`/admin/intake. |
| Webhook 401 "invalid signature" | `RETELL_WEBHOOK_SECRET` mismatch → match it to Retell's signing secret, or blank it for dev. |
| Call never dials | Missing `RETELL_API_KEY` / `RETELL_AGENT_ID` / `RETELL_FROM_NUMBER`, or number not assigned to the agent. |
| ngrok URL changed | Update `PUBLIC_BASE_URL` + every function URL + the webhook URL again. |

---

### One-line summary of what changes in the dashboard
**Prompt** (paste real-estate) → **4 function URLs** (→ `{NGROK}/api/functions/...` + Bearer header)
→ **Webhook URL** (→ `{NGROK}/api/webhooks/retell`) → **Post-call fields** (exact names above) →
**assign number + Publish**.
