"""
Shared object factories for the backend test suite (Phase 3, P3 groundwork).

Deliberately named `factories.py`, NOT `test_factories.py` — Django's default test discovery
globs `test*.py`, so the latter would be collected as a (empty) test module.

Existing test modules keep their own local `_tenant`/`_lead` helpers; this is for new modules.
Refactoring the ~40 existing ones would be churn without coverage gain.
"""
from django.contrib.auth.models import User
from django.utils import timezone


def make_user(username: str, *, staff: bool = False, **over) -> User:
    """A plain auth user. `staff=True` is the platform-admin axis every /api/admin/* route uses."""
    defaults = dict(email=f"{username}@example.test", password="pw-not-used-in-tests")
    defaults.update(over)
    user = User.objects.create_user(username=username, **defaults)
    if staff:
        user.is_staff = True
        user.save(update_fields=["is_staff"])
    return user


def make_staff(username: str = "staff") -> User:
    return make_user(username, staff=True)


def make_tenant(slug: str, *, owner: User | None = None, **over):
    """A TRIAL tenant with a fresh owner unless one is supplied."""
    from tenants.models import Tenant

    owner = owner or make_user(f"u_{slug}")
    defaults = dict(owner=owner, name=slug, slug=slug, status=Tenant.Status.TRIAL)
    defaults.update(over)
    return Tenant.objects.create(**defaults)


def make_lead(tenant, n: int = 1, **over):
    """A fully-consented lead — tests that need a gate to DENY should override explicitly, so
    the reason a gate fails is always visible in the test rather than in this default."""
    from crm.models import Lead

    defaults = dict(
        tenant=tenant, phone=f"+1555050{n:04d}", email=f"lead{n}@example.test",
        first_name=f"Lead{n}", voice_consent=True, sms_consent=True, email_consent=True,
        timezone="America/New_York",
    )
    defaults.update(over)
    return Lead.objects.create(**defaults)


def make_call(tenant, lead, **over):
    from crm.models import CallLog

    defaults = dict(tenant=tenant, lead=lead, direction="outbound", status="completed")
    defaults.update(over)
    return CallLog.objects.create(**defaults)


def make_appointment(tenant, lead, *, start_time=None, **over):
    from datetime import timedelta

    from crm.models import Appointment

    defaults = dict(
        tenant=tenant, lead=lead,
        start_time=start_time or (timezone.now() + timedelta(days=1)),
        timezone="America/New_York",
    )
    defaults.update(over)
    return Appointment.objects.create(**defaults)


def auth_client(user):
    """An APIClient already carrying `user`'s credentials (force_authenticate, so no JWT
    round-trip and no dependency on the login throttle)."""
    from rest_framework.test import APIClient

    client = APIClient()
    client.force_authenticate(user=user)
    return client
