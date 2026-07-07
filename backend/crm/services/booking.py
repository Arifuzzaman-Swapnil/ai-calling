"""
Single source of truth for "book a slot for a lead".

Both the live-voice path (voice/tools._book_appointment) and the REST function path
(api/views.fn_book_appointment) call `book_for_lead` so the persist-contact → create →
mark-booked sequence can never diverge again (the earlier divergence is what let test
bookings block real slots). Callers compute `start`/`event_type`/`tz` themselves and own
their response formatting; this owns the database writes.
"""
import logging

from crm.models import Disposition
from crm.services import scheduling

logger = logging.getLogger(__name__)


def book_for_lead(*, lead, start, event_type: str, tz: str, first_name: str | None = None,
                  last_name: str | None = None, email: str | None = None,
                  summary: str | None = None, is_test: bool = False):
    """Persist any confirmed contact details, book the slot, mark the lead booked.

    Raises scheduling.BookingError if the slot is taken / invalid. `is_test` bookings are
    saved (so the test flow feels real) but never block real availability.
    """
    fields: list[str] = []
    if first_name is not None:
        lead.first_name = first_name
        fields.append("first_name")
    if last_name is not None:
        lead.last_name = last_name
        fields.append("last_name")
    if email:
        lead.email = email
        fields.append("email")
    if summary:
        lead.message = summary
        fields.append("message")
    if fields:
        fields.append("updated_at")
        lead.save(update_fields=fields)

    notes = ("[test] " if is_test else "") + (summary or lead.message or "")
    appt = scheduling.create_booking(
        lead=lead, start=start, event_type=event_type, tz=tz, notes=notes, is_test=is_test,
    )

    lead.status = "booked"
    lead.disposition = Disposition.BOOKED
    lead.save(update_fields=["status", "disposition", "updated_at"])
    return appt
