"""
Consent + suppression gate (spec §3, §3.1, §17 TCPA).

Every outbound trigger must pass `can_call()` before dialing; SMS sends must
pass `can_sms()`. These are the single chokepoint for compliance.
"""
import re

from crm.utils.hours import is_within_calling_window

# Deterministic do-not-call phrase detector — the code-level safety net so compliance never
# depends on the model choosing to act (see voice.tools.maybe_honor_dnc).
_DNC_RE = re.compile(
    r"("
    r"take me off (?:your|the|this) (?:list|calling list|call list|calls)"
    r"|remove me from (?:your|the|this) (?:list|calls|database|system|records)"
    r"|(?:please )?stop calling(?: me)?"
    r"|stop contacting me"
    r"|don'?t call me(?: again| any ?more)?"
    r"|do not call me(?: again| any ?more)?"
    r"|never call me(?: again)?"
    r"|quit calling(?: me)?"
    r"|lose my number"
    r"|leave me alone"
    r"|no more calls"
    r"|unsubscribe"
    r"|opt me out|opt out"
    r"|(?:put me on|add me to) (?:your|the) do[ -]?not[ -]?call"
    r")", re.I)
# A rescheduling / callback qualifier right after the phrase flips the meaning
# ("stop calling me until Monday", "don't call me back until next week").
_DNC_QUALIFIER = re.compile(r"^\W*(?:until|unless|before|after|back)\b", re.I)


def looks_like_dnc(text: str) -> bool:
    """True only for an unambiguous do-not-contact request. Scans every match so a real request
    survives a leading callback phrase ("don't call me back, and take me off the list")."""
    t = (text or "").strip()
    return any(not _DNC_QUALIFIER.match(t[m.end():]) for m in _DNC_RE.finditer(t))


def _tenant_operable(tenant) -> tuple[bool, str]:
    """Suspended tenants can't produce outbound side effects (Phase 2, 2G / finding #5) —
    the admin suspend switch is now actually enforced on the call/message hot path."""
    if tenant is not None and getattr(tenant, "status", "") == "suspended":
        return False, "tenant is suspended"
    return True, "ok"


def can_call(lead) -> tuple[bool, str]:
    """Gate an outbound voice call. Returns (allowed, reason).

    Layering (Phase 2, 2G): operator kill switches (feature flags, tenant suspension) run
    FIRST and can only ever deny; the compliance gates below (DNC, consent, suppression,
    calling window) remain the always-on inner layer no flag can bypass."""
    from tenants import flags

    tenant = getattr(lead, "tenant", None)
    if not flags.is_enabled("outbound_calls", tenant=tenant):
        return False, "outbound calls disabled by operator"
    ok, reason = _tenant_operable(tenant)
    if not ok:
        return False, reason
    if lead.is_dnc:
        return False, "lead marked do-not-contact"
    if getattr(lead, "is_archived", False):
        return False, "lead is archived"
    if not lead.voice_consent:
        return False, "no voice consent on record"
    # Standalone suppression list (Part P1.11): survives lead purge/re-import, so a
    # purged DNC number can never be dialed again no matter how it re-enters the CRM.
    from crm.models import SuppressedNumber

    if SuppressedNumber.is_suppressed(lead.phone, tenant=tenant):
        return False, "number is on the suppression list"
    allowed, reason = is_within_calling_window(lead)
    if not allowed:
        return False, reason
    return True, "ok"


def can_sms(lead, respect_quiet_hours: bool = False) -> tuple[bool, str]:
    """Gate an SMS send. Returns (allowed, reason).

    `respect_quiet_hours` applies the same lead-local-timezone window as voice calls
    (Part P1.12) — for marketing-adjacent kinds (recaps, follow-ups), not for
    appointment confirmations/reminders: a 30-minute reminder before an appointment the
    caller chose must not be silenced by the window."""
    from tenants import flags

    tenant = getattr(lead, "tenant", None)
    # Phase 3, P3-02: `messaging` is the OUTER kill covering both channels; `sms` is the
    # per-channel one. Checking both in this order means an already-deployed
    # `messaging=false` row keeps stopping SMS exactly as it did before the split — a kill
    # switch someone may be relying on right now must not silently stop working.
    if not flags.is_enabled("messaging", tenant=tenant):
        return False, "messaging disabled by operator"
    if not flags.is_enabled("sms", tenant=tenant):
        return False, "SMS disabled by operator"
    ok, reason = _tenant_operable(tenant)
    if not ok:
        return False, reason
    if lead.is_dnc:
        return False, "lead marked do-not-contact"
    if not lead.sms_consent:
        return False, "no SMS consent on record"
    if not lead.phone:
        return False, "no phone number"
    # Suppression covers SMS too (Phase 2, 2G): a purged/operator-suppressed number must be
    # unreachable on EVERY channel, not just voice.
    from crm.models import SuppressedNumber

    if SuppressedNumber.is_suppressed(lead.phone, tenant=tenant):
        return False, "number is on the suppression list"
    if respect_quiet_hours:
        allowed, reason = is_within_calling_window(lead)
        if not allowed:
            return False, f"quiet hours: {reason}"
    return True, "ok"


def can_email(lead) -> tuple[bool, str]:
    """Gate an email send. Returns (allowed, reason)."""
    from tenants import flags

    tenant = getattr(lead, "tenant", None)
    # See can_sms: `messaging` is the outer kill, `email` the per-channel one (P3-02).
    if not flags.is_enabled("messaging", tenant=tenant):
        return False, "messaging disabled by operator"
    if not flags.is_enabled("email", tenant=tenant):
        return False, "email disabled by operator"
    ok, reason = _tenant_operable(tenant)
    if not ok:
        return False, reason
    if lead.is_dnc:
        return False, "lead marked do-not-contact"
    if not lead.email_consent:
        return False, "no email consent on record"
    if not lead.email:
        return False, "no email on file"
    # Suppression is person-scoped, not channel-scoped (Phase 3, P3-03): an operator
    # suppressing a number means "stop contacting this person", so email is gated on the
    # lead's phone hash too. A lead with no phone is unaffected.
    from crm.models import SuppressedNumber

    if lead.phone and SuppressedNumber.is_suppressed(lead.phone, tenant=tenant):
        return False, "number is on the suppression list"
    return True, "ok"


def revoke_all(lead, source="sms-stop", note=""):
    """Handle STOP / do-not-contact: flip flags + write an audit row (spec §6, §10)."""
    from crm.models import Consent  # local import

    lead.is_dnc = True
    lead.voice_consent = False
    lead.sms_consent = False
    lead.email_consent = False
    lead.status = "dnc"
    lead.save(update_fields=[
        "is_dnc", "voice_consent", "sms_consent", "email_consent", "status", "updated_at"
    ])
    for channel in (Consent.Channel.VOICE, Consent.Channel.SMS, Consent.Channel.EMAIL):
        Consent.objects.create(
            lead=lead, channel=channel, action=Consent.Action.REVOKED,
            source=source, note=note,
        )
