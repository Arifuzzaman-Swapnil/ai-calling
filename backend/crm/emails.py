"""
Email copy (spec §10) — confirmations, reminders, follow-ups. Plain-text bodies with
the self-serve reschedule/cancel link. render() returns (subject, body).
"""
from crm.models import Message

_BRAND = "Jahid Khan · Coldwell Banker American Homes"
_SIGN = f"\n\n— {_BRAND}\nServing Queens, Long Island & the greater New York area."


def _confirmation(ctx):
    subject = f"Your {ctx['event_type']} is confirmed for {ctx['when']}"
    body = (
        f"Hi {ctx['first_name']},\n\n"
        f"Your {ctx['event_type']} with {_BRAND} is confirmed for:\n\n"
        f"    {ctx['when']}\n\n"
        f"Need to reschedule or cancel? Manage your appointment here:\n{ctx['manage_url']}\n"
        f"{_SIGN}"
    )
    return subject, body


def _reschedule_confirm(ctx):
    subject = f"Updated: your {ctx['event_type']} is now {ctx['when']}"
    body = (
        f"Hi {ctx['first_name']},\n\n"
        f"Your appointment has been rescheduled to:\n\n    {ctx['when']}\n\n"
        f"Manage it anytime: {ctx['manage_url']}{_SIGN}"
    )
    return subject, body


def _cancelled(ctx):
    subject = f"Your {ctx['event_type']} has been cancelled"
    body = (
        f"Hi {ctx['first_name']},\n\n"
        f"Your {ctx['event_type']} has been cancelled. If this was a mistake or you'd like to "
        f"rebook, just reply or visit us again.{_SIGN}"
    )
    return subject, body


def _reminder_24h(ctx):
    subject = f"Reminder: {ctx['event_type']} tomorrow at {ctx['when']}"
    body = (
        f"Hi {ctx['first_name']},\n\nThis is a reminder of your {ctx['event_type']} with {_BRAND} "
        f"tomorrow at {ctx['when']}.\nReschedule/cancel: {ctx['manage_url']}{_SIGN}"
    )
    return subject, body


def _followup(ctx):
    subject = "Thanks for speaking with us"
    body = (
        f"Hi {ctx['first_name']},\n\nThanks for speaking with {_BRAND}. "
        f"Next step: {ctx['next_step']}.{_SIGN}"
    )
    return subject, body


_RENDERERS = {
    Message.Kind.CONFIRMATION: _confirmation,
    "reschedule_confirm": _reschedule_confirm,
    "cancelled": _cancelled,
    Message.Kind.REMINDER_24H: _reminder_24h,
    Message.Kind.FOLLOWUP: _followup,
}


def render(kind: str, ctx: dict):
    """Return (subject, body). ctx supplies first_name/event_type/when/manage_url/next_step."""
    safe = {
        "first_name": "there",
        "event_type": "consultation",
        "when": "",
        "manage_url": "",
        "next_step": "we'll follow up shortly",
        **(ctx or {}),
    }
    renderer = _RENDERERS.get(kind)
    if not renderer:
        raise ValueError(f"Unknown email kind: {kind}")
    return renderer(safe)
