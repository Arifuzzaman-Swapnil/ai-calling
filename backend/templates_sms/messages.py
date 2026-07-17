"""
SMS copy (spec §10). Keep messages short, identify the business, include opt-out.
Every template ends with "Reply STOP to opt out" for TCPA compliance.

Use render(kind, ctx) to get a ready-to-send string.
"""
from crm.models import Message

_SIGNOFF = "Reply STOP to opt out."
_BRAND = "Jahid Khan, Coldwell Banker American Homes"


def _confirmation(ctx):
    return (
        f"Hi {ctx['first_name']}, your {ctx['event_type']} with {_BRAND} is confirmed for "
        f"{ctx['when']}. Manage/reschedule: {ctx['reschedule_url']}. {_SIGNOFF}"
    )


def _call_followup(ctx):
    return (
        f"Hi {ctx['first_name']}, thanks for speaking with {_BRAND}. "
        f"Next step: {ctx['next_step']}. Book anytime: {ctx['booking_url']}. {_SIGNOFF}"
    )


def _reminder_24h(ctx):
    return (
        f"Reminder: your {ctx['event_type']} with {_BRAND} is tomorrow at {ctx['when']}. "
        f"Details: {ctx['reschedule_url']}. {_SIGNOFF}"
    )


def _reminder_2h(ctx):
    return f"Reminder: your appointment with {_BRAND} is at {ctx['when']} today. {_SIGNOFF}"


def _reminder_30m(ctx):
    return f"See you soon — your appointment with {_BRAND} is in ~30 min ({ctx['when']}). {_SIGNOFF}"


def _no_answer(ctx):
    return (
        f"Hi {ctx['first_name']}, {_BRAND} tried to reach you about your real estate inquiry. "
        f"Book a quick call here: {ctx['booking_url']}. {_SIGNOFF}"
    )


def _post_call(ctx):
    parts = [f"Hi {ctx['first_name']}, thanks for speaking with {_BRAND}."]
    if ctx["summary"]:
        parts.append(ctx["summary"])
    if ctx["when"]:
        parts.append(f"Your {ctx['event_type']} is booked for {ctx['when']}.")
    if ctx["meet_link"]:
        parts.append(f"Join: {ctx['meet_link']}")
    parts.append(_SIGNOFF)
    return " ".join(parts)


def _callback_confirm(ctx):
    parts = [f"Hi {ctx['first_name']}, thanks for speaking with {_BRAND}."]
    if ctx["when"]:
        parts.append(f"We'll call you back on {ctx['when']} as requested.")
    else:
        parts.append("We'll call you back as requested.")
    parts.append(_SIGNOFF)
    return " ".join(parts)


_RENDERERS = {
    Message.Kind.CONFIRMATION: _confirmation,
    Message.Kind.FOLLOWUP: _call_followup,
    Message.Kind.REMINDER_24H: _reminder_24h,
    Message.Kind.REMINDER_2H: _reminder_2h,
    Message.Kind.REMINDER_30M: _reminder_30m,
    Message.Kind.NO_ANSWER: _no_answer,
    Message.Kind.POST_CALL: _post_call,
    Message.Kind.CALLBACK_CONFIRM: _callback_confirm,
}


def render(kind: str, ctx: dict) -> str:
    """Render an SMS body. `ctx` should provide the keys the template uses."""
    safe = {
        "first_name": "there",
        "event_type": "consultation",
        "when": "",
        "reschedule_url": "",
        "booking_url": "",
        "next_step": "we'll follow up shortly",
        "summary": "",
        "meet_link": "",
        **(ctx or {}),
    }
    renderer = _RENDERERS.get(kind)
    if not renderer:
        raise ValueError(f"Unknown SMS kind: {kind}")
    return renderer(safe)
