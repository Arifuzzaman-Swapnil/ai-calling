"""
Phase 3, P3-09 — tests for the release security gate (scripts/audit_gate.py).

The script lives outside the Django app, but CI only runs `manage.py test`, so it is loaded
by path here. A security gate with no tests is exactly the thing that silently stops gating.
"""
import importlib.util
import json
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

from django.test import SimpleTestCase

_SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "audit_gate.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("audit_gate", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["audit_gate"] = module
    spec.loader.exec_module(module)
    return module


gate = _load_module()


def _write(tmp: Path, name: str, payload, *, raw: str | None = None) -> str:
    path = tmp / name
    path.write_text(raw if raw is not None else json.dumps(payload), encoding="utf-8")
    return str(path)


class TrivyPolicyTests(SimpleTestCase):
    """The `ignore-unfixed` split: application deps we can fix block; unfixable base-image
    CVEs are reported so the release is not hostage to Debian's backport schedule."""

    def _findings(self, results):
        return gate.parse_trivy({"Results": results})

    def test_fixable_lang_pkg_high_blocks(self):
        [f] = self._findings([{
            "Class": "lang-pkgs", "Target": "app",
            "Vulnerabilities": [{"VulnerabilityID": "CVE-1", "PkgName": "django",
                                 "Severity": "HIGH", "FixedVersion": "5.2.1"}],
        }])
        self.assertTrue(f.blocking)

    def test_unfixable_os_pkg_high_is_reported_not_blocked(self):
        [f] = self._findings([{
            "Class": "os-pkgs", "Target": "debian",
            "Vulnerabilities": [{"VulnerabilityID": "CVE-2", "PkgName": "libc6",
                                 "Severity": "HIGH", "FixedVersion": ""}],
        }])
        self.assertFalse(f.blocking)

    def test_fixable_os_pkg_high_still_blocks(self):
        """If a rebuild would pick up the fix, not rebuilding is a choice, not a constraint."""
        [f] = self._findings([{
            "Class": "os-pkgs", "Target": "debian",
            "Vulnerabilities": [{"VulnerabilityID": "CVE-3", "PkgName": "openssl",
                                 "Severity": "HIGH", "FixedVersion": "3.0.14"}],
        }])
        self.assertTrue(f.blocking)

    def test_medium_is_reported_not_blocked(self):
        [f] = self._findings([{
            "Class": "lang-pkgs", "Target": "app",
            "Vulnerabilities": [{"VulnerabilityID": "CVE-4", "PkgName": "requests",
                                 "Severity": "MEDIUM", "FixedVersion": "1.0"}],
        }])
        self.assertFalse(f.blocking)

    def test_a_detected_secret_always_blocks(self):
        """The compensating control if a .dockerignore regression bakes a .env back in."""
        [f] = self._findings([{
            "Class": "secret", "Target": "/app/.env",
            "Secrets": [{"RuleID": "aws-access-key", "Title": "AWS key"}],
        }])
        self.assertTrue(f.blocking)
        self.assertEqual(f.severity, "critical")


class PipAuditPolicyTests(SimpleTestCase):
    def test_every_pip_finding_is_treated_as_high(self):
        """pip-audit's JSON carries no severity; blocking on all of them is the strict read."""
        findings = gate.parse_pip_audit({"dependencies": [
            {"name": "django", "vulns": [{"id": "PYSEC-1", "fix_versions": ["5.2"]}]},
        ]})
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].severity, "high")
        self.assertTrue(findings[0].blocking)

    def test_clean_report_yields_nothing(self):
        self.assertEqual(gate.parse_pip_audit({"dependencies": [{"name": "x", "vulns": []}]}), [])


class NpmAuditPolicyTests(SimpleTestCase):
    def test_high_blocks_and_moderate_does_not(self):
        findings = gate.parse_npm_audit({"vulnerabilities": {
            "lodash": {"severity": "high", "via": [{"url": "GHSA-a"}], "title": "x"},
            "chalk": {"severity": "moderate", "via": [{"url": "GHSA-b"}], "title": "y"},
        }})
        by_pkg = {f.package: f for f in findings}
        self.assertTrue(by_pkg["lodash"].blocking)
        self.assertFalse(by_pkg["chalk"].blocking)


class ExceptionPolicyTests(SimpleTestCase):
    def _finding(self, severity="high"):
        return gate.Finding(scanner="trivy", ident="CVE-1", package="django",
                            severity=severity)

    def test_a_live_exception_waives_a_high(self):
        doc = {"exceptions": [{
            "id": "CVE-1", "scanner": "trivy", "package": "django",
            "expires": date.today() + timedelta(days=10), "approved_by": "@me",
            "reason": "unreachable",
        }]}
        verdict = gate.apply_policy([self._finding()], doc)
        self.assertEqual(len(verdict.waived), 1)
        self.assertEqual(verdict.blocked, [])

    def test_an_expired_exception_stops_waiving(self):
        doc = {"exceptions": [{
            "id": "CVE-1", "scanner": "trivy", "package": "django",
            "expires": date.today() - timedelta(days=1), "approved_by": "@me",
            "reason": "unreachable",
        }]}
        verdict = gate.apply_policy([self._finding()], doc)
        self.assertEqual(len(verdict.blocked), 1)
        self.assertTrue(verdict.problems)

    def test_a_critical_is_not_waivable_by_an_ordinary_exception(self):
        doc = {"exceptions": [{
            "id": "CVE-1", "scanner": "trivy", "package": "django",
            "expires": date.today() + timedelta(days=10), "approved_by": "@me",
            "reason": "x",
        }]}
        verdict = gate.apply_policy([self._finding(severity="critical")], doc)
        self.assertEqual(len(verdict.blocked), 1)

    def test_a_critical_override_does_waive(self):
        doc = {"critical_overrides": [{
            "id": "CVE-1", "scanner": "trivy", "package": "django",
            "expires": date.today() + timedelta(days=5), "approved_by": "@a @b",
            "reason": "accepted by CTO",
        }]}
        verdict = gate.apply_policy([self._finding(severity="critical")], doc)
        self.assertEqual(len(verdict.waived), 1)

    def test_an_exception_for_a_different_scanner_does_not_match(self):
        doc = {"exceptions": [{
            "id": "CVE-1", "scanner": "pip-audit", "package": "django",
            "expires": date.today() + timedelta(days=10), "approved_by": "@me", "reason": "x",
        }]}
        self.assertEqual(len(gate.apply_policy([self._finding()], doc).blocked), 1)


class ValidationTests(SimpleTestCase):
    def test_missing_required_fields_are_reported(self):
        problems = gate.validate_exceptions({"exceptions": [{"id": "CVE-1"}]})
        self.assertTrue(any("scanner" in p for p in problems))
        self.assertTrue(any("reason" in p for p in problems))

    def test_a_window_longer_than_the_policy_is_rejected(self):
        problems = gate.validate_exceptions({
            "policy": {"max_exception_days": 90},
            "exceptions": [{
                "id": "CVE-1", "scanner": "trivy", "package": "p", "reason": "r",
                "approved_by": "@me", "approved_on": date(2026, 1, 1),
                "expires": date(2026, 12, 31),
            }],
        })
        self.assertTrue(any("max is 90d" in p for p in problems))

    def test_a_long_expired_entry_fails_on_its_own(self):
        """Otherwise the list silently accumulates entries nobody revisits."""
        problems = gate.validate_exceptions({
            "policy": {"stale_entry_grace_days": 14},
            "exceptions": [{
                "id": "CVE-1", "scanner": "trivy", "package": "p", "reason": "r",
                "approved_by": "@me", "expires": date.today() - timedelta(days=60),
            }],
        })
        self.assertTrue(any("expired" in p for p in problems))

    def test_a_critical_override_needs_two_approvers(self):
        problems = gate.validate_exceptions({"critical_overrides": [{
            "id": "CVE-1", "scanner": "trivy", "package": "p", "reason": "r",
            "approved_by": "@only-me", "expires": date.today() + timedelta(days=5),
        }]})
        self.assertTrue(any("two approvers" in p for p in problems))

    def test_the_shipped_exception_file_is_valid(self):
        """The file in the repo must always lint — CI runs `validate` on every release."""
        import yaml

        path = Path(__file__).resolve().parents[3] / ".github" / "security-exceptions.yml"
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        self.assertEqual(gate.validate_exceptions(doc), [])


class FailClosedTests(SimpleTestCase):
    """A gate that skips an unreadable report is worse than no gate."""

    def test_corrupt_scan_output_raises_rather_than_being_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _write(Path(tmp), "bad.json", None, raw="definitely not json")
            with self.assertRaises(gate.ScanUnreadable):
                gate._load_json(path)

    def test_missing_scan_output_raises(self):
        with self.assertRaises(gate.ScanUnreadable):
            gate._load_json("/nonexistent/trivy.json")

    def test_a_utf8_bom_is_tolerated(self):
        """Windows and some CI shells emit a BOM, which json.loads rejects outright."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bom.json"
            path.write_text('﻿{"Results": []}', encoding="utf-8")
            self.assertEqual(gate._load_json(str(path)), {"Results": []})

    def test_an_empty_file_is_a_clean_report_not_a_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _write(Path(tmp), "empty.json", None, raw="")
            self.assertIsNone(gate._load_json(path))

    def test_report_only_still_fails_on_an_unreadable_scan(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = _write(Path(tmp), "bad.json", None, raw="{")
            exceptions = Path(tmp) / "ex.yml"
            exceptions.write_text("version: 1\nexceptions: []\n", encoding="utf-8")
            code = gate.main(["gate", "--exceptions", str(exceptions),
                              "--trivy", bad, "--report-only"])
        self.assertEqual(code, 1)

    def test_report_only_passes_on_real_findings(self):
        with tempfile.TemporaryDirectory() as tmp:
            scan = _write(Path(tmp), "trivy.json", {"Results": [{
                "Class": "lang-pkgs", "Target": "app",
                "Vulnerabilities": [{"VulnerabilityID": "CVE-1", "PkgName": "django",
                                     "Severity": "CRITICAL", "FixedVersion": "5.2"}],
            }]})
            exceptions = Path(tmp) / "ex.yml"
            exceptions.write_text("version: 1\nexceptions: []\n", encoding="utf-8")

            self.assertEqual(
                gate.main(["gate", "--exceptions", str(exceptions), "--trivy", scan,
                           "--report-only"]), 0)
            # …and blocks once enforcing.
            self.assertEqual(
                gate.main(["gate", "--exceptions", str(exceptions), "--trivy", scan]), 1)
