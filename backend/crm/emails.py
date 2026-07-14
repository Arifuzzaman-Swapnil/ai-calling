"""
Email copy (spec §10) — confirmations, reminders, follow-ups. Plain-text bodies with
the self-serve reschedule/cancel link. render() returns (subject, body).
"""
from crm.models import Message

_BRAND = "Jahid Khan · Coldwell Banker American Homes"
_SIGN = f"\n\n— {_BRAND}\nServing Queens, Long Island & the greater New York area."


def _meet_block(ctx) -> str:
    """Google Meet line included whenever the booking has a Meet link."""
    link = ctx.get("meet_link") or ""
    return f"\nJoin by Google Meet:\n    {link}\n" if link else ""


def _confirmation(ctx):
    subject = f"Your {ctx['event_type']} is confirmed for {ctx['when']}"
    body = (
        f"Hi {ctx['first_name']},\n\n"
        f"Your {ctx['event_type']} with {_BRAND} is confirmed for:\n\n"
        f"    {ctx['when']}\n"
        f"{_meet_block(ctx)}\n"
        f"Need to reschedule or cancel? Manage your appointment here:\n{ctx['manage_url']}\n"
        f"{_SIGN}"
    )
    return subject, body


def _reschedule_confirm(ctx):
    subject = f"Updated: your {ctx['event_type']} is now {ctx['when']}"
    body = (
        f"Hi {ctx['first_name']},\n\n"
        f"Your appointment has been rescheduled to:\n\n    {ctx['when']}\n"
        f"{_meet_block(ctx)}\n"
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


def _reminder_30m(ctx):
    subject = f"Starting soon: {ctx['event_type']} at {ctx['when']}"
    body = (
        f"Hi {ctx['first_name']},\n\n"
        f"Your {ctx['event_type']} with {_BRAND} starts in about 30 minutes, at {ctx['when']}.\n"
        f"{_meet_block(ctx)}\n"
        f"Need to reschedule? {ctx['manage_url']}{_SIGN}"
    )
    return subject, body


def _no_answer(ctx):
    subject = "We tried to reach you"
    body = (
        f"Hi {ctx['first_name']},\n\n"
        f"We tried calling about your real estate inquiry but couldn't reach you. "
        f"Reply to this email or book a time that suits you and we'll take it from there."
        f"{_SIGN}"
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
    "reminder_30m": _reminder_30m,
    Message.Kind.REMINDER_30M: _reminder_30m,
    "no_answer": _no_answer,
    Message.Kind.NO_ANSWER: _no_answer,
    Message.Kind.FOLLOWUP: _followup,
}


def render(kind: str, ctx: dict):
    """Return (subject, body). ctx supplies first_name/event_type/when/manage_url/next_step."""
    safe = {
        "first_name": "there",
        "event_type": "consultation",
        "when": "",
        "manage_url": "",
        "meet_link": "",
        "next_step": "we'll follow up shortly",
        **(ctx or {}),
    }
    renderer = _RENDERERS.get(kind)
    if not renderer:
        raise ValueError(f"Unknown email kind: {kind}")
    return renderer(safe)
