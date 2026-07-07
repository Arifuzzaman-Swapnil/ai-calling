"""
Google Sheet → leads sync (spec §13 intake). Reads new rows from a connected sheet,
creates leads (deduped by phone), and optionally triggers an AI call for each.

Auth: a service-account JSON stored on the SheetSource. Share the sheet with the
service account's client_email (Viewer is enough).
"""
import json
import logging

from django.utils import timezone

from crm.models import Lead, ServiceInterest
from crm.utils.validate import infer_timezone, normalize_email, normalize_phone

logger = logging.getLogger(__name__)

_SCOPES = ["https://www.googleapis.com/auth/spreadsheets.readonly"]

# Field → candidate header substrings for auto-detect when column_map is blank.
_AUTODETECT = {
    "name": ("name", "full name", "contact"),
    "first_name": ("first",),
    "last_name": ("last",),
    "phone": ("phone", "mobile", "cell", "number"),
    "email": ("email", "e-mail"),
    "service": ("service", "interest", "type"),
    "message": ("message", "note", "comment"),
}


def _service(source):
    from google.oauth2 import service_account
    from googleapiclient.discovery import build

    info = json.loads(source.service_account_json)
    creds = service_account.Credentials.from_service_account_info(info, scopes=_SCOPES)
    return build("sheets", "v4", credentials=creds, cache_discovery=False)


def _resolve_columns(headers, column_map) -> dict:
    """Return {field: column_index}. Uses explicit column_map (header names) else auto-detect."""
    lowered = [h.strip().lower() for h in headers]
    out = {}
    if column_map:
        for field, header in column_map.items():
            h = str(header).strip().lower()
            if h in lowered:
                out[field] = lowered.index(h)
        return out
    for field, needles in _AUTODETECT.items():
        for i, h in enumerate(lowered):
            if any(n in h for n in needles):
                out[field] = i
                break
    return out


def _cell(row, cols, field):
    idx = cols.get(field)
    if idx is None or idx >= len(row):
        return ""
    return (row[idx] or "").strip()


def sync_source(source) -> dict:
    """Import new rows from one SheetSource. Returns {created, called, skipped}."""
    created = called = skipped = 0

    svc = _service(source)
    rng = f"{source.worksheet}"
    values = (
        svc.spreadsheets().values()
        .get(spreadsheetId=source.spreadsheet_id, range=rng)
        .execute()
        .get("values", [])
    )

    hr = source.header_row
    if len(values) < hr:
        source.last_synced = timezone.now()
        source.save(update_fields=["last_synced"])
        return {"created": 0, "called": 0, "skipped": 0}

    headers = values[hr - 1]
    data_rows = values[hr:]
    cols = _resolve_columns(headers, source.column_map)

    new_rows = data_rows[source.last_row:]
    for row in new_rows:
        phone = normalize_phone(_cell(row, cols, "phone"))
        if not phone:
            skipped += 1
            continue
        if Lead.objects.filter(tenant=source.tenant, phone=phone).exists():
            skipped += 1
            continue

        name = _cell(row, cols, "name")
        first = _cell(row, cols, "first_name") or (name.split(" ")[0] if name else "")
        last = _cell(row, cols, "last_name") or (" ".join(name.split(" ")[1:]) if name else "")
        service = (_cell(row, cols, "service") or "").lower()
        service = service if service in dict(ServiceInterest.choices) else source.default_service_interest

        lead = Lead.objects.create(
            tenant=source.tenant,
            first_name=first,
            last_name=last,
            phone=phone,
            email=normalize_email(_cell(row, cols, "email")),
            service_interest=service,
            message=_cell(row, cols, "message"),
            lead_source="crm",
            timezone=infer_timezone(phone) or "",
            voice_consent=source.voice_consent,
        )
        created += 1

        if source.auto_call:
            from crm.services.retell import trigger_outbound_call

            if trigger_outbound_call(lead, call_type="qualify").get("started"):
                called += 1

    source.last_row = len(data_rows)
    source.last_synced = timezone.now()
    source.save(update_fields=["last_row", "last_synced"])
    logger.info("Sheet %s sync: created=%s called=%s skipped=%s", source.id, created, called, skipped)
    return {"created": created, "called": called, "skipped": skipped}


def sync_all() -> dict:
    """Sync every enabled SheetSource."""
    from crm.models import SheetSource

    totals = {"created": 0, "called": 0, "skipped": 0}
    for source in SheetSource.objects.filter(enabled=True):
        try:
            r = sync_source(source)
            for k in totals:
                totals[k] += r[k]
        except Exception:
            logger.exception("Sheet sync failed for source %s", source.id)
    return totals
