"""
Lead scoring + disposition → status mapping (spec §12).

`score_lead` turns the structured fields Retell extracted into hot/warm/nurture/
unqualified and a recommended next action. Kept deliberately simple and rule-based
so the team can tune thresholds without retraining anything.
"""
from crm.models import Disposition, LeadStatus, UrgencyScore

# Phrases (lowercased) that signal a short timeline.
_HOT_TIMELINE = ("asap", "immediately", "this week", "0-30", "within a month", "30 days", "ready now")
_WARM_TIMELINE = ("1-3 month", "1-6 month", "few months", "soon", "this year")


def _timeline_bucket(timeline: str) -> str:
    t = (timeline or "").lower()
    if any(k in t for k in _HOT_TIMELINE):
        return "hot"
    if any(k in t for k in _WARM_TIMELINE):
        return "warm"
    return "nurture" if t else "unknown"


def score_lead(*, disposition: str, collected: dict) -> dict:
    """
    Returns {urgency_score, status, next_action}.
    `collected` = structured fields from the call (timeline, budget, appointment_interest...).
    """
    collected = collected or {}

    # Hard outcomes from disposition take precedence.
    if disposition == Disposition.DO_NOT_CONTACT:
        return _r(UrgencyScore.UNQUALIFIED, LeadStatus.DNC, "suppress / stop automation")
    if disposition in (Disposition.WRONG_NUMBER, Disposition.SPAM):
        return _r(UrgencyScore.UNQUALIFIED, LeadStatus.CLOSED, "no action")
    if disposition == Disposition.BOOKED:
        return _r(UrgencyScore.HOT, LeadStatus.BOOKED, "appointment booked")
    if disposition == Disposition.TRANSFERRED:
        return _r(UrgencyScore.HOT, LeadStatus.TRANSFERRED, "human handling")
    if disposition == Disposition.CALLBACK:
        return _r(UrgencyScore.WARM, LeadStatus.CALLBACK, "scheduled callback")
    if disposition == Disposition.NO_ANSWER:
        return _r(UrgencyScore.UNKNOWN, LeadStatus.NEW, "retry sequence")

    # Otherwise infer from collected signals.
    bucket = _timeline_bucket(collected.get("timeline", ""))
    wants_appt = str(collected.get("appointment_interest", "")).lower() in ("yes", "true", "1")

    if bucket == "hot" or wants_appt:
        return _r(UrgencyScore.HOT, LeadStatus.CONTACTED, "immediate transfer or booking")
    if bucket == "warm":
        return _r(UrgencyScore.WARM, LeadStatus.CONTACTED, "book consultation / follow-up")
    if bucket == "nurture":
        return _r(UrgencyScore.NURTURE, LeadStatus.NURTURE, "add to nurture campaign")
    return _r(UrgencyScore.UNKNOWN, LeadStatus.CONTACTED, "manual review")


def _r(score, status, action):
    return {"urgency_score": score, "status": status, "next_action": action}
