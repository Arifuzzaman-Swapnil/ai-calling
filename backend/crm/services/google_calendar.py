"""
Google Calendar — two-way integration (spec §9 + Meet links).

OAuth2 "connect your Google account" flow, a sync that pulls the user's Google Calendar
events into our `GoogleCalendarEvent` cache, and (new) WRITE support: bookings are pushed
to the connected calendar as events with a **Google Meet link**, which is emailed to both
the lead and the user.

Design notes
------------
* OAuth app credentials resolve **per-tenant first** (TenantConfig.google_client_id/secret,
  pasted in the dashboard Settings page) and fall back to settings.GOOGLE_OAUTH env vars.
  The redirect URI is server-level (env), shown in the Settings UI for Google Cloud setup.
* Tokens are stored encrypted (GoogleAccount uses EncryptedTextField).
* `state` is a signed token carrying the initiating user id, so the OAuth redirect
  (which can't carry our JWT) can be tied back to a user on the callback.
* Scope is calendar.events (+readonly) — reconnect required after upgrading from the old
  read-only scope (`prompt="consent"` already forces it).
"""
import logging
import os
from datetime import timedelta

from django.conf import settings
from django.core import signing
from django.utils import timezone as dj_tz

logger = logging.getLogger(__name__)

# Google sometimes returns a superset of requested scopes (e.g. adds `openid`);
# relax oauthlib's strict equality check so token exchange doesn't raise.
os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")
os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "0")

SCOPES = [
    "https://www.googleapis.com/auth/calendar.events",   # read/write events (Meet links)
    "https://www.googleapis.com/auth/calendar.readonly",  # calendar metadata (primary email)
]
_STATE_SALT = "crm.google_calendar.oauth"
_STATE_MAX_AGE = 600  # seconds


class GoogleNotConfigured(Exception):
    """Raised when GOOGLE_OAUTH credentials are missing or the client libs aren't installed.

    Carries a machine-readable `code` so callers can build a stable API contract instead
    of string-matching the message, which is free to reword."""

    def __init__(self, message: str, code: str = "google_not_configured"):
        super().__init__(message)
        self.code = code


class GoogleSyncError(Exception):
    """Raised when a sync fails (auth revoked, network, API error). See GoogleNotConfigured
    for why this carries a `code`."""

    def __init__(self, message: str, code: str = "google_sync_error"):
        super().__init__(message)
        self.code = code


def _cfg(tenant=None) -> dict:
    """OAuth client config: per-tenant (Settings page) first, else the env-level block.
    The redirect URI always comes from env/settings (it's a server-level route)."""
    env = getattr(settings, "GOOGLE_OAUTH", {}) or {}
    cfg = getattr(tenant, "config", None) if tenant is not None else None
    if cfg is not None and getattr(cfg, "google_configured", False):
        return {
            "CLIENT_ID": cfg.google_client_id,
            "CLIENT_SECRET": cfg.google_client_secret,
            "REDIRECT_URI": env.get("REDIRECT_URI", ""),
        }
    return env


def redirect_uri() -> str:
    """The server-level OAuth redirect URI (register this in Google Cloud Console)."""
    return (getattr(settings, "GOOGLE_OAUTH", {}) or {}).get("REDIRECT_URI", "")


def is_configured(tenant=None) -> bool:
    cfg = _cfg(tenant)
    return bool(cfg.get("CLIENT_ID") and cfg.get("CLIENT_SECRET") and cfg.get("REDIRECT_URI"))


def _client_config(tenant=None) -> dict:
    cfg = _cfg(tenant)
    return {
        "web": {
            "client_id": cfg["CLIENT_ID"],
            "client_secret": cfg["CLIENT_SECRET"],
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [cfg["REDIRECT_URI"]],
        }
    }


def _build_flow(state: str | None = None, tenant=None):
    if not is_configured(tenant):
        raise GoogleNotConfigured("Google OAuth credentials are not configured.")
    try:
        from google_auth_oauthlib.flow import Flow
    except ImportError as exc:  # pragma: no cover - dependency missing
        raise GoogleNotConfigured(
            "google-auth-oauthlib is not installed (pip install google-auth-oauthlib)."
        ) from exc
    flow = Flow.from_client_config(_client_config(tenant), scopes=SCOPES, state=state)
    flow.redirect_uri = _cfg(tenant)["REDIRECT_URI"]
    return flow


# ── OAuth: connect ──

def authorization_url(user, tenant=None) -> str:
    """Build the Google consent URL. `state` signs the user id for the callback."""
    state = signing.dumps(user.id, salt=_STATE_SALT)
    flow = _build_flow(state=state, tenant=tenant)
    url, _ = flow.authorization_url(
        access_type="offline",        # request a refresh token
        include_granted_scopes="true",
        prompt="consent",             # force refresh_token on every (re)connect
    )
    return url


def user_id_from_state(state: str) -> int:
    """Verify the signed `state` from the OAuth redirect → originating user id."""
    return signing.loads(state, salt=_STATE_SALT, max_age=_STATE_MAX_AGE)


def exchange_code(*, code: str, state: str, tenant, user):
    """Exchange the OAuth `code` for tokens and persist a GoogleAccount for `user`."""
    from crm.models import GoogleAccount

    flow = _build_flow(state=state, tenant=tenant)
    flow.fetch_token(code=code)
    creds = flow.credentials

    account, _ = GoogleAccount.objects.get_or_create(user=user, defaults={"tenant": tenant})
    account.tenant = tenant
    account.access_token = creds.token or ""
    # Google only returns a refresh_token on first consent — keep the existing one otherwise.
    if creds.refresh_token:
        account.refresh_token = creds.refresh_token
    account.token_expiry = creds.expiry and dj_tz.make_aware(creds.expiry, dj_tz.utc) \
        if creds.expiry and dj_tz.is_naive(creds.expiry) else creds.expiry
    account.scopes = " ".join(creds.scopes or SCOPES)
    account.last_error = ""
    account.save()

    # Best-effort: capture the connected Google address from the primary calendar.
    try:
        account.email = _primary_email(creds) or account.email
        account.save(update_fields=["email"])
    except Exception:
        pass
    return account


# ── credentials / refresh ──

def _credentials_for(account):
    """Rebuild google credentials from a GoogleAccount, refreshing if expired."""
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
    except ImportError as exc:  # pragma: no cover
        raise GoogleNotConfigured("google-auth is not installed.") from exc

    cfg = _cfg(getattr(account, "tenant", None))
    creds = Credentials(
        token=account.access_token or None,
        refresh_token=account.refresh_token or None,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=cfg.get("CLIENT_ID"),
        client_secret=cfg.get("CLIENT_SECRET"),
        scopes=(account.scopes or "").split() or SCOPES,
    )
    if not creds.valid:
        if not creds.refresh_token:
            raise GoogleSyncError("No refresh token — reconnect the Google account.",
                                  code="reauth_required")
        creds.refresh(Request())
        account.access_token = creds.token or ""
        account.token_expiry = creds.expiry
        account.save(update_fields=["access_token", "token_expiry"])
    return creds


def _service(creds):
    from googleapiclient.discovery import build
    return build("calendar", "v3", credentials=creds, cache_discovery=False)


def _primary_email(creds) -> str:
    cal = _service(creds).calendars().get(calendarId="primary").execute()
    return cal.get("id", "")


# ── sync (read-only import) ──

def _parse_google_dt(node: dict):
    """A Google event start/end node → (aware datetime|None, all_day bool)."""
    from datetime import date, datetime
    if not node:
        return None, False
    if node.get("dateTime"):
        dt = datetime.fromisoformat(node["dateTime"].replace("Z", "+00:00"))
        if dj_tz.is_naive(dt):
            dt = dj_tz.make_aware(dt, dj_tz.utc)
        return dt, False
    if node.get("date"):  # all-day event (date only)
        d = date.fromisoformat(node["date"])
        return dj_tz.make_aware(datetime(d.year, d.month, d.day), dj_tz.utc), True
    return None, False


def sync_events(account, *, days_past: int = 7, days_future: int = 60) -> int:
    """Pull the connected calendar's events in [now-days_past, now+days_future] into
    GoogleCalendarEvent. Returns the number of events imported. Tolerant of revocation."""
    from crm.models import GoogleCalendarEvent

    if not account or not account.sync_enabled:
        return 0
    try:
        creds = _credentials_for(account)
        service = _service(creds)
        now = dj_tz.now()
        time_min = (now - timedelta(days=days_past)).isoformat()
        time_max = (now + timedelta(days=days_future)).isoformat()

        fetched_ids: list[str] = []
        page_token = None
        while True:
            resp = service.events().list(
                calendarId="primary", timeMin=time_min, timeMax=time_max,
                singleEvents=True, orderBy="startTime", maxResults=250,
                pageToken=page_token,
            ).execute()
            for ev in resp.get("items", []):
                if ev.get("status") == "cancelled":
                    continue
                start, all_day = _parse_google_dt(ev.get("start"))
                end, _ = _parse_google_dt(ev.get("end"))
                gid = ev.get("id")
                if not gid:
                    continue
                fetched_ids.append(gid)
                GoogleCalendarEvent.objects.update_or_create(
                    user=account.user, google_event_id=gid,
                    defaults={
                        "tenant": account.tenant,
                        "calendar_id": "primary",
                        "summary": (ev.get("summary") or "(no title)")[:500],
                        "location": (ev.get("location") or "")[:500],
                        "html_link": ev.get("htmlLink") or "",
                        "start": start,
                        "end": end,
                        "all_day": all_day,
                        "status": ev.get("status") or "",
                    },
                )
            page_token = resp.get("nextPageToken")
            if not page_token:
                break

        # Drop events that disappeared from Google within the synced window (tenant-scoped).
        stale = GoogleCalendarEvent.objects.filter(
            tenant=account.tenant, user=account.user,
            start__gte=now - timedelta(days=days_past),
            start__lte=now + timedelta(days=days_future),
        ).exclude(google_event_id__in=fetched_ids)
        stale.delete()

        account.last_synced = now
        account.last_error = ""
        account.save(update_fields=["last_synced", "last_error"])
        return len(fetched_ids)
    except (GoogleNotConfigured, GoogleSyncError):
        raise
    except Exception as exc:  # network / API / auth errors
        account.last_error = str(exc)[:255]
        account.save(update_fields=["last_error"])
        raise GoogleSyncError(str(exc)) from exc


def disconnect(account):
    """Remove a connection and its cached events."""
    from crm.models import GoogleCalendarEvent
    GoogleCalendarEvent.objects.filter(user=account.user).delete()
    account.delete()


# ── write: push bookings as Calendar events with a Google Meet link ──

def account_for_tenant(tenant):
    """The GoogleAccount used to push bookings for a tenant — the owner's, else any member's."""
    if tenant is None:
        return None
    from crm.models import GoogleAccount

    acct = GoogleAccount.objects.filter(tenant=tenant, user=tenant.owner_id).first()
    return acct or GoogleAccount.objects.filter(tenant=tenant).first()


#: Keys from `Appointment.collected` that are safe to put in the Calendar description.
#: THE LEAD IS AN ATTENDEE on this event (see `attendees` below), so the description is
#: CUSTOMER-FACING — it lands in their calendar, not just the rep's. P4-18 therefore allows
#: "relevant information" here but forbids internal AI scores and private staff notes.
#:
#: Included: things the caller told us themselves, restated back to them.
#: Deliberately EXCLUDED: objections, open_questions, answers (which carry confidence and
#: confirmation state), and anything from the preparation brief. Seeing "objection:
#: commission feels high" in your own calendar invite would be a serious breach of trust.
_CALENDAR_SAFE_KEYS = (
    ("service_interest", "Interest"),
    ("budget", "Budget"),
    ("location", "Area"),
    ("timeline", "Timeline"),
)


#: Placeholder values that are system defaults rather than anything the caller said.
#: "Interest: general" in your own calendar invite is noise at best and slightly odd at
#: worst — it implies we recorded something when we recorded nothing.
_PLACEHOLDER_VALUES = frozenset({"general", "unknown", "unqualified", "", "-", "—"})


def _customer_safe_collected(appointment) -> str:
    """A short recap of what the caller told us, for the Calendar description.

    Restating someone's own stated requirements back to them is helpful; exposing our read
    of them is not. Returns "" when nothing safe is available.
    """
    collected = getattr(appointment, "collected", None) or {}
    lines = []
    for key, label in _CALENDAR_SAFE_KEYS:
        value = str(collected.get(key) or "").strip()
        if value and value.lower() not in _PLACEHOLDER_VALUES:
            lines.append(f"  {label}: {value}")
    for row in (collected.get("requirements") or [])[:4]:
        if isinstance(row, dict) and str(row.get("value") or "").strip():
            lines.append(f"  {row.get('label', 'Detail')}: {row['value']}")
    if not lines:
        return ""
    return "What you told us:\n" + "\n".join(lines) + "\n"


def _event_body(appointment) -> dict:
    from crm.services import scheduling

    lead = appointment.lead
    start = appointment.start_time
    end = start + timedelta(minutes=scheduling.duration_minutes(appointment.event_type))
    attendees = []
    if lead.email:
        attendees.append({"email": lead.email})
    body = {
        "summary": f"{appointment.get_event_type_display()} — {lead.full_name or lead.phone}",
        "description": (
            f"Booked via the AI calling assistant.\n"
            f"Lead: {lead.full_name or '(no name)'} · {lead.phone}\n"
            f"Notes: {appointment.notes or '—'}\n"
            f"{_customer_safe_collected(appointment)}"
            f"Manage: {appointment.manage_url}"
        ),
        "start": {"dateTime": start.isoformat()},
        "end": {"dateTime": end.isoformat()},
        "attendees": attendees,
        "reminders": {"useDefault": True},
    }
    return body


def _insert_meet_event(account, appointment) -> str:
    """The actual Google insert. RAISES on failure so the caller can tell a clean failure
    (nothing was created) from an ambiguous one (the request may have reached Google).

    `create_meet_event` is the never-raising wrapper over this; `ensure_event` calls this
    directly because it needs the exception to decide the ledger outcome."""
    creds = _credentials_for(account)
    body = _event_body(appointment)
    body["conferenceData"] = {
        "createRequest": {
            # STABLE per appointment (Phase 2, 2E): a retry after an ambiguous Google
            # insert reuses the same requestId, letting Google dedupe the conference
            # instead of minting a second Meet link (a fresh uuid4 per call did that).
            "requestId": f"appt-{appointment.pk}",
            "conferenceSolutionKey": {"type": "hangoutsMeet"},
        }
    }
    ev = (
        _service(creds).events()
        .insert(calendarId="primary", body=body, conferenceDataVersion=1,
                sendUpdates="all")
        .execute()
    )
    meet = ev.get("hangoutLink", "") or next(
        (ep.get("uri", "") for ep in (ev.get("conferenceData", {}) or {})
         .get("entryPoints", []) if ep.get("entryPointType") == "video"),
        "",
    )
    appointment.google_event_id = ev.get("id", "")
    appointment.meet_link = meet
    appointment.save(update_fields=["google_event_id", "meet_link"])
    return meet


def create_meet_event(account, appointment) -> str:
    """Insert the booking into Google Calendar with a Meet link; saves ids on the
    Appointment and returns the meet link ('' on any failure — best-effort, never raises).

    Backward-compatible wrapper over `ensure_event`, kept because it is the documented public
    helper and its contract is depended on. Since Phase 3 (P3-01) it delegates rather than
    calling `_insert_meet_event` directly, so it can no longer be used to bypass the
    idempotency ledger, the per-appointment row lock or the `calendar_writes` kill switch.
    Prefer `ensure_event` in new code — it reports *why* nothing was created."""
    return ensure_event(appointment, account=account).get("meet_link") or ""


def _calendar_req_hash(appointment) -> str:
    """Identity only — deliberately NOT the schedule.

    Including start_time would read more literally as "same key, different payload →
    conflict", but it is a foot-gun: an appointment rescheduled BEFORE its first calendar
    push ever succeeded would then conflict forever and never get an event. Identity-only
    still fires a genuine conflict if one appointment pk ever maps to a different
    lead/tenant, which is a real data-integrity signal."""
    from crm.services import idempotency

    return idempotency.request_hash({
        "op": "create",
        "appointment": appointment.pk,
        "tenant": appointment.tenant_id,
        "lead": appointment.lead_id,
        "calendar_id": "primary",
    })


def _failure_is_clean(exc: BaseException) -> bool:
    """True when we KNOW Google did not create anything, so the ledger row may be marked
    FAILED_RETRYABLE. A 4xx (bad credentials, revoked grant, missing calendar) never wrote.
    Anything else — network error, timeout, 5xx, 429 — is ambiguous: the insert may have
    landed, so the record must stay PROCESSING and let the reconcile sweep settle it
    (crm/services/idempotency.py:13-14)."""
    if isinstance(exc, GoogleNotConfigured):
        return True
    # googleapiclient.errors.HttpError exposes the status as exc.resp.status; read it
    # defensively so this never depends on the import being available.
    status = getattr(getattr(exc, "resp", None), "status", None)
    return isinstance(status, int) and 400 <= status < 500 and status != 429


def ensure_event(appointment, *, account=None) -> dict:
    """THE single Google Calendar create path (Phase 3, P3-01).

    Idempotent three ways: the shared ledger ("calendar:create"), the per-appointment row
    lock, and Google's own stable requestId. Never raises.

    Consolidating the three former call sites (crm/tasks.notify_booking_task,
    reconciliation.backfill_calendar_events, scheduler._reconcile_calendar) also fixes two
    real defects: the two reconcilers never checked the `calendar_writes` kill switch — so
    flipping the emergency calendar stop still let them push events within 15 minutes — and
    scheduler._reconcile_calendar had no row lock at all.

    Returns {"created", "replayed", "skipped", "conflict", "google_event_id", "meet_link"}.
    """
    from django.db import transaction

    from crm.services import idempotency

    out = {"created": False, "replayed": False, "skipped": "", "conflict": False,
           "google_event_id": appointment.google_event_id or "", "meet_link": appointment.meet_link or ""}

    # Cheap pre-checks — no ledger row for work we are never going to do.
    if appointment.google_event_id:
        out["skipped"] = "already_linked"
        return out
    if getattr(appointment, "is_test", False):
        out["skipped"] = "test_appointment"
        return out

    from tenants import flags

    if not flags.is_enabled("calendar_writes", tenant=appointment.tenant):
        out["skipped"] = "flag_disabled"
        return out

    account = account or account_for_tenant(appointment.tenant)
    if account is None:
        out["skipped"] = "no_google_account"
        return out

    acq = idempotency.acquire(
        "calendar:create", f"t{appointment.tenant_id or 0}:a{appointment.pk}",
        tenant=appointment.tenant, req_hash=_calendar_req_hash(appointment),
        lease_seconds=120, ttl_days=7, fail_open=True,
    )

    if acq.conflict:
        logger.error("calendar:create identity conflict for appointment %s", appointment.pk)
        out["conflict"] = True
        return out
    if acq.replay:
        payload = acq.response or {}
        out.update(replayed=True,
                   google_event_id=payload.get("google_event_id", ""),
                   meet_link=payload.get("meet_link", ""))
        # Rehydrate the row if it is blank: a duplicate task run must still be able to put a
        # Meet link into the confirmation SMS/email it is about to render.
        if out["google_event_id"] and not appointment.google_event_id:
            appointment.google_event_id = out["google_event_id"]
            appointment.meet_link = out["meet_link"]
            appointment.save(update_fields=["google_event_id", "meet_link"])
        return out
    if acq.in_progress:
        out["skipped"] = "in_progress"
        return out

    try:
        with transaction.atomic():
            locked = _locked_appointment(appointment.pk)
            if locked is None:
                out["skipped"] = "gone"
                idempotency.mark_failed(acq.record, error_code="APPOINTMENT_MISSING",
                                        retryable=False)
                return out
            if locked.google_event_id:  # a concurrent winner got there first
                out.update(skipped="already_linked", google_event_id=locked.google_event_id,
                           meet_link=locked.meet_link or "")
                idempotency.mark_succeeded(
                    acq.record, payload={"google_event_id": locked.google_event_id,
                                         "meet_link": locked.meet_link or ""},
                    result_type="appointment", result_id=appointment.pk)
                return out
            _insert_meet_event(account, locked)
            # Copy back onto the caller's instance — callers render messages from it.
            appointment.google_event_id = locked.google_event_id
            appointment.meet_link = locked.meet_link
    except Exception as exc:
        if _failure_is_clean(exc):
            logger.warning("calendar:create failed cleanly for appointment %s (%s)",
                           appointment.pk, type(exc).__name__)
            idempotency.mark_failed(acq.record, error_code=type(exc).__name__, retryable=True)
        else:
            # AMBIGUOUS — leave the record PROCESSING. The 120s lease expiry lets acquire()
            # re-enter, and reconciliation.expire_abandoned_idempotency settles it after an
            # hour. Marking it retryable here could create a second Calendar event.
            logger.exception("calendar:create ambiguous failure for appointment %s",
                             appointment.pk)
        return out

    if appointment.google_event_id:
        out.update(created=True, google_event_id=appointment.google_event_id,
                   meet_link=appointment.meet_link or "")
        idempotency.mark_succeeded(
            acq.record,
            payload={"google_event_id": appointment.google_event_id,
                     "meet_link": appointment.meet_link or ""},
            # result_id is the appointment pk, NOT the Google event id: result_id is
            # max_length=40 and Google ids can exceed that. The event id lives in the
            # payload, which is exactly what the replay branch hands back.
            result_type="appointment", result_id=appointment.pk)
    else:
        # Google returned 200 with no id — treat as clean, nothing usable was created.
        idempotency.mark_failed(acq.record, error_code="NO_EVENT_ID", retryable=True)
    return out


def _locked_appointment(pk):
    """Row-locked re-read of an Appointment. Split out so `ensure_event` reads linearly and
    so tests can exercise the lock path without importing the model at module scope."""
    from crm.models import Appointment

    return Appointment.objects.select_for_update().filter(pk=pk).first()


def patch_event_time(account, appointment) -> bool:
    """Move the linked Google event to the appointment's (new) time. Best-effort."""
    if not appointment.google_event_id:
        return False
    try:
        creds = _credentials_for(account)
        from crm.services import scheduling

        start = appointment.start_time
        end = start + timedelta(minutes=scheduling.duration_minutes(appointment.event_type))
        _service(creds).events().patch(
            calendarId="primary", eventId=appointment.google_event_id,
            body={"start": {"dateTime": start.isoformat()}, "end": {"dateTime": end.isoformat()}},
            sendUpdates="all",
        ).execute()
        return True
    except Exception:
        logger.exception("Google event reschedule failed for appointment %s", appointment.id)
        return False


def delete_event(account, appointment) -> bool:
    """Remove the linked Google event (cancellation). Best-effort."""
    if not appointment.google_event_id:
        return False
    try:
        creds = _credentials_for(account)
        _service(creds).events().delete(
            calendarId="primary", eventId=appointment.google_event_id, sendUpdates="all",
        ).execute()
        appointment.google_event_id = ""
        appointment.save(update_fields=["google_event_id"])
        return True
    except Exception:
        logger.exception("Google event delete failed for appointment %s", appointment.id)
        return False
