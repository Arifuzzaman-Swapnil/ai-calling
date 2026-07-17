"""
Read-only tenant-integrity audit (Phase 1D — migration reconciliation guard).

Every business model carries a *nullable* `tenant` FK (kept nullable on purpose —
see docs/MIGRATION_GRAPH.md). Application code must always set it, so any NULL-tenant
or cross-tenant row in the database is drift this command exists to surface:

  1. NULL-tenant rows       — rows no tenant's queryset will ever return (invisible
                              to the dashboard, skipped by isolation filters).
  2. Cross-tenant FK rows   — a row whose `tenant` disagrees with the tenant of the
                              record it points at (e.g. a CallLog on tenant B pointing
                              at tenant A's Lead). Includes rows that claim a tenant
                              while their parent record has none.
  3. User/tenant mismatches — user-scoped calendar rows (Task, TimeOff, GoogleAccount,
                              GoogleCalendarEvent) whose user has memberships, none of
                              which is the row's tenant.

The command makes NO writes — every query is a SELECT — so it is safe to run against
production at any time.

Usage:
    python manage.py audit_tenant_integrity              # human-readable summary
    python manage.py audit_tenant_integrity --json       # machine-readable report
    python manage.py audit_tenant_integrity --strict     # exit non-zero on any finding
    python manage.py audit_tenant_integrity --sample 20  # more example ids per finding
"""
import json

from django.apps import apps
from django.core.management.base import BaseCommand, CommandError
from django.db import connections
from django.db.models import F
from django.utils import timezone

# (model name, [(parent FK whose tenant must match, parent FK is nullable)])
# Parents: Consent/CallLog/Appointment/SlotHold/Message → Lead; CallAnalysis → CallLog;
# SlotHold/Message → Appointment (optional). The remaining models have no tenant-bearing
# parent record, so only the NULL-tenant check applies to them.
MODEL_SPECS = [
    ("Lead", []),
    ("Consent", [("lead", False)]),
    ("CallLog", [("lead", False)]),
    ("Appointment", [("lead", False)]),
    ("SlotHold", [("lead", False), ("appointment", True)]),
    ("CallAnalysis", [("call_log", False)]),
    ("Message", [("lead", False), ("appointment", True)]),
    ("SheetSource", []),
    ("KnowledgeChunk", []),
    ("Task", []),
    ("TimeOff", []),
    ("GoogleAccount", []),
    ("GoogleCalendarEvent", []),
    ("SuppressedNumber", []),
]

# Per-user calendar models: their tenant should be one the row's user is a member of.
USER_SCOPED_MODELS = {"Task", "TimeOff", "GoogleAccount", "GoogleCalendarEvent"}


def _sample_ids(qs, limit):
    return list(qs.order_by("id").values_list("id", flat=True)[:limit])


class Command(BaseCommand):
    help = (
        "READ-ONLY audit: report NULL-tenant rows and cross-tenant FK inconsistencies "
        "across all tenant-scoped CRM models. Makes no writes. Use --json for a "
        "machine-readable report and --strict to exit non-zero when problems are found."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--json", action="store_true",
            help="Emit a machine-readable JSON report instead of the human summary.",
        )
        parser.add_argument(
            "--strict", action="store_true",
            help="Exit with a non-zero status (CommandError) if any problem row is found.",
        )
        parser.add_argument(
            "--sample", type=int, default=5,
            help="How many example row ids to include per finding (default 5).",
        )

    # ── checks (all SELECT-only) ─────────────────────────────────────────────

    def _audit_model(self, model, relations, sample):
        """Return the per-model report dict. Never writes."""
        result = {
            "total": model.objects.count(),
            "null_tenant": {},
            "cross_tenant": [],
        }

        null_qs = model.objects.filter(tenant__isnull=True)
        result["null_tenant"] = {
            "count": null_qs.count(),
            "sample_ids": _sample_ids(null_qs, sample),
        }

        for fk, parent_nullable in relations:
            qs = model.objects.filter(tenant__isnull=False)
            if parent_nullable:
                qs = qs.filter(**{f"{fk}__isnull": False})
            # SQL NULL semantics: `parent.tenant_id = child.tenant_id` is unknown when
            # the parent's tenant is NULL, so exclude() keeps those rows — i.e. this
            # flags both "different tenant" and "parent has no tenant while the child
            # claims one". Rows whose OWN tenant is NULL are the null_tenant bucket.
            mismatch = qs.exclude(**{f"{fk}__tenant_id": F("tenant_id")})
            count = mismatch.count()
            if count:
                result["cross_tenant"].append({
                    "via": fk,
                    "count": count,
                    "sample_ids": _sample_ids(mismatch, sample),
                })

        return result

    def _audit_user_tenant(self, model, sample):
        """Rows whose user belongs to memberships, none of which is the row's tenant."""
        TenantMembership = apps.get_model("tenants", "TenantMembership")
        rows = list(
            model.objects.filter(tenant__isnull=False, user__isnull=False)
            .values_list("id", "tenant_id", "user_id")
        )
        if not rows:
            return {"count": 0, "sample_ids": []}
        member_of = {}
        user_ids = {user_id for _, _, user_id in rows}
        for user_id, tenant_id in TenantMembership.objects.filter(
            user_id__in=user_ids
        ).values_list("user_id", "tenant_id"):
            member_of.setdefault(user_id, set()).add(tenant_id)
        # A user with no memberships at all is skipped (nothing to judge against).
        bad = [
            row_id for row_id, tenant_id, user_id in rows
            if member_of.get(user_id) and tenant_id not in member_of[user_id]
        ]
        return {"count": len(bad), "sample_ids": sorted(bad)[:sample]}

    # ── entry point ──────────────────────────────────────────────────────────

    def handle(self, *args, **opts):
        sample = max(0, opts["sample"])
        report = {
            "generated_at": timezone.now().isoformat(),
            "database_engine": connections["default"].settings_dict.get("ENGINE", ""),
            "read_only": True,
            "models": {},
        }

        null_total = cross_total = user_total = scanned = 0
        for name, relations in MODEL_SPECS:
            model = apps.get_model("crm", name)
            entry = self._audit_model(model, relations, sample)
            if name in USER_SCOPED_MODELS:
                entry["user_tenant_mismatch"] = self._audit_user_tenant(model, sample)
                user_total += entry["user_tenant_mismatch"]["count"]
            report["models"][f"crm.{name}"] = entry
            scanned += entry["total"]
            null_total += entry["null_tenant"]["count"]
            cross_total += sum(c["count"] for c in entry["cross_tenant"])

        issues = null_total + cross_total + user_total
        report["totals"] = {
            "rows_scanned": scanned,
            "null_tenant_rows": null_total,
            "cross_tenant_rows": cross_total,
            "user_tenant_mismatch_rows": user_total,
            "issues": issues,
            "clean": issues == 0,
        }

        if opts["json"]:
            self.stdout.write(json.dumps(report, indent=2))
        else:
            self._print_human(report)

        if opts["strict"] and issues:
            raise CommandError(
                f"tenant-integrity audit found {issues} problem row(s): "
                f"{null_total} null-tenant, {cross_total} cross-tenant, "
                f"{user_total} user/tenant mismatch"
            )

    def _print_human(self, report):
        self.stdout.write("Tenant integrity audit (read-only — no rows were modified)")
        self.stdout.write(f"  database: {report['database_engine']}")
        self.stdout.write("")
        for label, entry in report["models"].items():
            problems = []
            if entry["null_tenant"]["count"]:
                problems.append(
                    f"null-tenant={entry['null_tenant']['count']} "
                    f"(e.g. ids {entry['null_tenant']['sample_ids']})"
                )
            for cross in entry["cross_tenant"]:
                problems.append(
                    f"cross-tenant via {cross['via']}={cross['count']} "
                    f"(e.g. ids {cross['sample_ids']})"
                )
            user_mismatch = entry.get("user_tenant_mismatch") or {}
            if user_mismatch.get("count"):
                problems.append(
                    f"user/tenant mismatch={user_mismatch['count']} "
                    f"(e.g. ids {user_mismatch['sample_ids']})"
                )
            status = "; ".join(problems) if problems else "OK"
            line = f"  {label:<26} total={entry['total']:<6} {status}"
            if problems:
                self.stdout.write(self.style.WARNING(line))
            else:
                self.stdout.write(line)

        totals = report["totals"]
        self.stdout.write("")
        if totals["clean"]:
            self.stdout.write(self.style.SUCCESS(
                f"SUMMARY: clean — {totals['rows_scanned']} row(s) scanned across "
                f"{len(report['models'])} models; no null-tenant rows, no cross-tenant "
                "FK inconsistencies."
            ))
        else:
            self.stdout.write(self.style.ERROR(
                f"SUMMARY: {totals['issues']} problem row(s) "
                f"({totals['null_tenant_rows']} null-tenant, "
                f"{totals['cross_tenant_rows']} cross-tenant, "
                f"{totals['user_tenant_mismatch_rows']} user/tenant mismatch) out of "
                f"{totals['rows_scanned']} scanned. Re-run with --json for details."
            ))
