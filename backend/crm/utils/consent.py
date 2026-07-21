"""
Consent + suppression gate (spec §3, §3.1, §17 TCPA).

Every outbound trigger must pass `can_call()` before dialing; SMS sends must
pass `can_sms()`. These are the single chokepoint for compliance.
"""
from crm.utils.hours import is_within_calling_window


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
    if not flags.is_enabled("messaging", tenant=tenant):
        return False, "messaging disabled by operator"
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
    if not flags.is_enabled("messaging", tenant=tenant):
        return False, "messaging disabled by operator"
    ok, reason = _tenant_operable(tenant)
    if not ok:
        return False, reason
    if lead.is_dnc:
        return False, "lead marked do-not-contact"
    if not lead.email_consent:
        return False, "no email consent on record"
    if not lead.email:
        return False, "no email on file"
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
