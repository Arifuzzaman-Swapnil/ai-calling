"""
Data migration: assign any CRM records with tenant=NULL to an owner tenant.

Rules:
  - If there is exactly 1 tenant → assign all orphaned records to it.
  - Otherwise → create (or reuse) a "legacy" tenant and assign to it so the
    records are never returned by a real tenant's queryset.

Run BEFORE going live. After verifying the results, consider making the tenant
FK non-nullable via a follow-up schema migration.
"""
from django.db import migrations


LEGACY_SLUG = "legacy"
LEGACY_NAME = "Legacy (pre-tenant)"

MODELS = [
    "crm.Lead",
    "crm.CallLog",
    "crm.Appointment",
    "crm.Message",
    "crm.Consent",
    "crm.SheetSource",
]


def _get_or_create_legacy_tenant(apps):
    Tenant = apps.get_model("tenants", "Tenant")
    User = apps.get_model("auth", "User")

    tenant = Tenant.objects.filter(slug=LEGACY_SLUG).first()
    if tenant:
        return tenant

    # Create a dedicated system user to own the legacy tenant.
    owner, _ = User.objects.get_or_create(
        username=LEGACY_SLUG,
        defaults={"is_active": False, "email": "legacy@localhost"},
    )
    return Tenant.objects.create(
        name=LEGACY_NAME,
        slug=LEGACY_SLUG,
        owner=owner,
        status="suspended",
    )


def backfill(apps, schema_editor):
    Tenant = apps.get_model("tenants", "Tenant")
    tenants = list(Tenant.objects.exclude(slug=LEGACY_SLUG))

    if len(tenants) == 1:
        target = tenants[0]
    else:
        target = _get_or_create_legacy_tenant(apps)

    for label in MODELS:
        app_label, model_name = label.split(".")
        Model = apps.get_model(app_label, model_name)
        qs = Model.objects.filter(tenant__isnull=True)
        count = qs.count()
        if count:
            qs.update(tenant=target)
            print(f"  backfill: {label} — {count} record(s) → tenant '{target.slug}'")


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("crm", "0006_googleaccount_googlecalendarevent_task_timeoff_and_more"),
        ("tenants", "0002_auditlog_subscription_usagerecord"),
    ]

    operations = [
        migrations.RunPython(backfill, reverse_code=noop),
    ]
