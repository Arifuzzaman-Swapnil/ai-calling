"""
Google Calendar — read-only import (spec §9, Gmail/Google Calendar integration).

OAuth2 "connect your Google account" flow + a one-way sync that pulls the user's
Google Calendar events into our `GoogleCalendarEvent` cache for display alongside
appointments, tasks and day-offs.

Design notes
------------
* Credentials come from settings.GOOGLE_OAUTH (CLIENT_ID / CLIENT_SECRET / REDIRECT_URI),
  which are empty until the operator sets up a Google Cloud OAuth client. Every entry
  point degrades gracefully (`is_configured()` / GoogleNotConfigured) instead of crashing.
* Tokens are stored encrypted (GoogleAccount uses EncryptedTextField).
* `state` is a signed token carrying the initiating user id, so the OAuth redirect
  (which can't carry our JWT) can be tied back to a user on the callback.
* Read-only: scope is calendar.readonly. We never write to the user's Google Calendar.
"""
import os
from datetime import timedelta

from django.conf import settings
from django.core import signing
from django.utils import timezone as dj_tz

# Google sometimes returns a superset of requested scopes (e.g. adds `openid`);
# relax oauthlib's strict equality check so token exchange doesn't raise.
os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")
os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "0")

SCOPES = ["https://www.googleapis.com/auth/calendar.readonly"]
_STATE_SALT = "crm.google_calendar.oauth"
_STATE_MAX_AGE = 600  # seconds


class GoogleNotConfigured(Exception):
    """Raised when GOOGLE_OAUTH credentials are missing or the client libs aren't installed."""


class GoogleSyncError(Exception):
    """Raised when a sync fails (auth revoked, network, API error)."""


def _cfg() -> dict:
    return getattr(settings, "GOOGLE_OAUTH", {}) or {}


def is_configured() -> bool:
    cfg = _cfg()
    return bool(cfg.get("CLIENT_ID") and cfg.get("CLIENT_SECRET") and cfg.get("REDIRECT_URI"))


def _client_config() -> dict:
    cfg = _cfg()
    return {
        "web": {
            "client_id": cfg["CLIENT_ID"],
            "client_secret": cfg["CLIENT_SECRET"],
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [cfg["REDIRECT_URI"]],
        }
    }


def _build_flow(state: str | None = None):
    if not is_configured():
        raise GoogleNotConfigured("Google OAuth credentials are not configured.")
    try:
        from google_auth_oauthlib.flow import Flow
    except ImportError as exc:  # pragma: no cover - dependency missing
        raise GoogleNotConfigured(
            "google-auth-oauthlib is not installed (pip install google-auth-oauthlib)."
        ) from exc
    flow = Flow.from_client_config(_client_config(), scopes=SCOPES, state=state)
    flow.redirect_uri = _cfg()["REDIRECT_URI"]
    return flow


# ── OAuth: connect ──

def authorization_url(user) -> str:
    """Build the Google consent URL. `state` signs the user id for the callback."""
    state = signing.dumps(user.id, salt=_STATE_SALT)
    flow = _build_flow(state=state)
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

    flow = _build_flow(state=state)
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

    cfg = _cfg()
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
            raise GoogleSyncError("No refresh token — reconnect the Google account.")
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
