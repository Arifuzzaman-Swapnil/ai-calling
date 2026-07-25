#!/usr/bin/env python3
"""
Release security gate (Phase 3, P3-09).

ONE script owns the blocking policy for all three scanners. The alternative — spreading it
across `.trivyignore`, `pip-audit --ignore-vuln` and an npm wrapper — means three different
suppression syntaxes, three expiry stories (two of which have none), and no single place to
answer "what are we currently ignoring, and until when".

Each scanner still runs normally and emits JSON; their own exit codes are treated as noise
because this script, not the scanner, decides what blocks a release.

    python scripts/audit_gate.py validate --exceptions .github/security-exceptions.yml
    python scripts/audit_gate.py gate --exceptions .github/security-exceptions.yml \
        --pip-audit pip-audit.json --npm-audit npm-audit.json --trivy trivy-backend.json
    python scripts/audit_gate.py gate ... --report-only      # baseline mode

Exit codes: 0 = pass, 1 = blocked, 2 = the exception file itself is invalid.

## Two policy decisions worth defending

1. **pip-audit findings are all treated as HIGH.** pip-audit's JSON carries NO severity field
   (it reports OSV/PyPI advisories, which have no CVSS). Enriching each finding via the OSV
   API would add a flaky network dependency to the gate itself. With ~30 direct pins,
   blocking on every pip finding is both simpler and stricter, and the exception file absorbs
   the residue.

2. **`ignore-unfixed` is split by Trivy `Class`.** Blanket-ignoring unfixed findings silently
   forgives application dependencies we *can* fix. Blanket-including them forces a waiver for
   every unfixable Debian CVE in `python:3.12-slim`. Splitting on `os-pkgs` vs `lang-pkgs` is
   the honest posture, and Trivy's JSON gives us the distinction for free.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from dataclasses import dataclass, field

try:
    import yaml
except ImportError:  # pragma: no cover
    print("::error::PyYAML is required — `pip install pyyaml`", file=sys.stderr)
    sys.exit(2)

BLOCKING = {"critical", "high"}
SCANNERS = ("trivy", "pip-audit", "npm-audit")


# ───────────────────────────── findings ─────────────────────────────

@dataclass
class Finding:
    scanner: str
    ident: str
    package: str
    severity: str
    title: str = ""
    fixed_version: str = ""
    klass: str = ""          # trivy Class: os-pkgs | lang-pkgs
    blocking: bool = True    # False = reported but never gates

    @property
    def waivable(self) -> bool:
        """CRITICAL needs `critical_overrides`, not the ordinary exception list."""
        return self.severity != "critical"


@dataclass
class Verdict:
    blocked: list[Finding] = field(default_factory=list)
    waived: list[tuple[Finding, dict]] = field(default_factory=list)
    reported: list[Finding] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


# ───────────────────────────── parsers ─────────────────────────────

def parse_pip_audit(payload) -> list[Finding]:
    out: list[Finding] = []
    deps = payload.get("dependencies", payload) if isinstance(payload, dict) else payload
    for dep in deps or []:
        name = dep.get("name", "")
        for vuln in dep.get("vulns", []) or []:
            out.append(Finding(
                scanner="pip-audit",
                ident=vuln.get("id", ""),
                package=name,
                # No severity in the schema — see the module docstring.
                severity="high",
                title=(vuln.get("description") or "")[:160],
                fixed_version=", ".join(vuln.get("fix_versions", []) or []),
            ))
    return out


def parse_npm_audit(payload) -> list[Finding]:
    out: list[Finding] = []
    for name, adv in (payload.get("vulnerabilities") or {}).items():
        severity = (adv.get("severity") or "").lower()
        via = adv.get("via") or []
        ident = ""
        for entry in via:
            if isinstance(entry, dict):
                ident = entry.get("url") or str(entry.get("source", "")) or ""
                break
        out.append(Finding(
            scanner="npm-audit",
            ident=ident or f"npm:{name}",
            package=name,
            severity=severity,
            title=(adv.get("title") or "")[:160],
            fixed_version=str((adv.get("fixAvailable") or "")),
            blocking=severity in BLOCKING,
        ))
    return out


def parse_trivy(payload) -> list[Finding]:
    out: list[Finding] = []
    for result in payload.get("Results") or []:
        klass = result.get("Class", "")
        for v in result.get("Vulnerabilities") or []:
            severity = (v.get("Severity") or "").lower()
            fixed = v.get("FixedVersion") or ""
            # os-pkgs with no upstream fix cannot be actioned by us — report, never block.
            unfixable_os = klass == "os-pkgs" and not fixed
            out.append(Finding(
                scanner="trivy",
                ident=v.get("VulnerabilityID", ""),
                package=v.get("PkgName", ""),
                severity=severity,
                title=(v.get("Title") or "")[:160],
                fixed_version=fixed,
                klass=klass,
                blocking=severity in BLOCKING and not unfixable_os,
            ))
        for s in result.get("Secrets") or []:
            # A leaked secret in an image is always blocking. This is the compensating
            # control if a .dockerignore regression ever bakes a .env back in.
            out.append(Finding(
                scanner="trivy", ident=s.get("RuleID", "secret"),
                package=result.get("Target", ""), severity="critical",
                title=f"secret detected: {s.get('Title', '')}"[:160], klass="secret",
            ))
    return out


# ───────────────────────── exception handling ─────────────────────────

def _date(value) -> dt.date | None:
    if isinstance(value, dt.date):
        return value
    if isinstance(value, dt.datetime):
        return value.date()
    try:
        return dt.date.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def validate_exceptions(doc: dict) -> list[str]:
    """Lint the exception file on its own. Runs even when no scan output exists, so a stale
    or malformed entry is caught before it silently stops suppressing anything."""
    problems: list[str] = []
    policy = doc.get("policy") or {}
    max_days = int(policy.get("max_exception_days", 90))
    grace = int(policy.get("stale_entry_grace_days", 14))
    today = dt.date.today()

    for bucket in ("exceptions", "critical_overrides"):
        entries = doc.get(bucket) or []
        if not isinstance(entries, list):
            problems.append(f"{bucket}: must be a list")
            continue
        for i, e in enumerate(entries):
            where = f"{bucket}[{i}]"
            if not isinstance(e, dict):
                problems.append(f"{where}: must be a mapping")
                continue
            for required in ("id", "scanner", "package", "reason", "approved_by", "expires"):
                if not str(e.get(required, "")).strip():
                    problems.append(f"{where}: missing `{required}`")
            scanner = e.get("scanner")
            if scanner and scanner not in SCANNERS:
                problems.append(f"{where}: scanner must be one of {', '.join(SCANNERS)}")

            expires = _date(e.get("expires"))
            approved = _date(e.get("approved_on"))
            if e.get("expires") and expires is None:
                problems.append(f"{where}: `expires` is not an ISO date (YYYY-MM-DD)")
            if approved and expires:
                limit = max_days if bucket == "exceptions" else 14
                if (expires - approved).days > limit:
                    problems.append(
                        f"{where}: window is {(expires - approved).days}d, max is {limit}d")
            if expires and (today - expires).days > grace:
                problems.append(
                    f"{where}: expired {(today - expires).days}d ago (grace {grace}d) — "
                    "remove it or renew with a fresh review")
            if bucket == "critical_overrides" and len(e.get("approved_by", "").split()) < 2:
                problems.append(f"{where}: a critical override needs two approvers")
    return problems


def _match(finding: Finding, entry: dict) -> bool:
    if entry.get("scanner") != finding.scanner:
        return False
    if str(entry.get("id", "")).strip().lower() != finding.ident.strip().lower():
        return False
    pkg = str(entry.get("package", "")).strip().lower()
    return not pkg or pkg == finding.package.strip().lower()


def apply_policy(findings: list[Finding], doc: dict) -> Verdict:
    verdict = Verdict()
    today = dt.date.today()
    ordinary = doc.get("exceptions") or []
    overrides = doc.get("critical_overrides") or []

    for f in findings:
        if not f.blocking:
            verdict.reported.append(f)
            continue

        pool = overrides if f.severity == "critical" else ordinary
        entry = next((e for e in pool if isinstance(e, dict) and _match(f, e)), None)
        if entry is None:
            verdict.blocked.append(f)
            continue

        expires = _date(entry.get("expires"))
        if expires is None or expires < today:
            # An expired waiver does not silently keep working.
            verdict.blocked.append(f)
            verdict.problems.append(
                f"{f.ident} ({f.package}): exception expired on {entry.get('expires')}")
            continue
        verdict.waived.append((f, entry))
    return verdict


# ───────────────────────────── reporting ─────────────────────────────

def _summary(verdict: Verdict, report_only: bool) -> str:
    lines = ["# Security gate", ""]
    lines.append(f"- **Blocked:** {len(verdict.blocked)}")
    lines.append(f"- **Waived (expiring):** {len(verdict.waived)}")
    lines.append(f"- **Reported only:** {len(verdict.reported)}")
    if report_only:
        lines.append("")
        lines.append("> Running in **report-only** mode — nothing fails the build yet.")
    if verdict.blocked:
        lines += ["", "## Blocking findings", "",
                  "| Scanner | ID | Package | Severity | Fix |", "|---|---|---|---|---|"]
        for f in sorted(verdict.blocked, key=lambda x: (x.severity, x.package)):
            lines.append(
                f"| {f.scanner} | {f.ident} | {f.package} | {f.severity} | {f.fixed_version or '—'} |")
    if verdict.waived:
        lines += ["", "## Waived — these expire", "",
                  "| ID | Package | Expires | Approved by |", "|---|---|---|---|"]
        for f, e in verdict.waived:
            lines.append(f"| {f.ident} | {f.package} | {e.get('expires')} | {e.get('approved_by')} |")
    return "\n".join(lines)


def _write_step_summary(text: str) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(text + "\n")
    except OSError:
        pass


class ScanUnreadable(Exception):
    """A scan output that was asked for but could not be read."""


def _load_json(path: str | None):
    """Load scanner output, FAILING CLOSED.

    A security gate that skips an unreadable report is worse than no gate: a truncated
    upload, an out-of-disk scanner or a crashed step would silently produce "0 blocked, all
    clear". If a path was passed on the command line, that scan is part of the verdict — if
    we cannot read it, we cannot claim the build is clean.

    `utf-8-sig` because Windows toolchains (and some CI shells) emit a UTF-8 BOM, which
    `json.loads` rejects with a confusing "Expecting value: line 1 column 1".
    """
    if not path:
        return None
    try:
        with open(path, encoding="utf-8-sig") as fh:
            content = fh.read().strip()
    except OSError as exc:
        raise ScanUnreadable(f"{path}: {type(exc).__name__}") from exc
    if not content:
        # npm audit writes an empty file when there is nothing to say; that is a real
        # "no findings", not a failure.
        return None
    try:
        return json.loads(content)
    except json.JSONDecodeError as exc:
        raise ScanUnreadable(f"{path}: not valid JSON ({exc.msg} at line {exc.lineno})") from exc


def _load_exceptions(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            return yaml.safe_load(fh) or {}
    except FileNotFoundError:
        print(f"::error::exception file {path} not found", file=sys.stderr)
        sys.exit(2)
    except yaml.YAMLError as exc:
        print(f"::error::exception file {path} is not valid YAML: {exc}", file=sys.stderr)
        sys.exit(2)


# ───────────────────────────── entry point ─────────────────────────────

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    v = sub.add_parser("validate", help="Lint the exception file on its own.")
    v.add_argument("--exceptions", required=True)

    g = sub.add_parser("gate", help="Apply the policy to scanner output.")
    g.add_argument("--exceptions", required=True)
    g.add_argument("--pip-audit")
    g.add_argument("--npm-audit")
    g.add_argument("--trivy")
    g.add_argument("--report-only", action="store_true",
                   help="Print the verdict and always exit 0 (baseline mode).")

    opts = parser.parse_args(argv)
    doc = _load_exceptions(opts.exceptions)

    problems = validate_exceptions(doc)
    if opts.command == "validate":
        for p in problems:
            print(f"::error::{p}")
        print("exception file is valid" if not problems else f"{len(problems)} problem(s)")
        return 2 if problems else 0

    findings: list[Finding] = []
    try:
        if (payload := _load_json(opts.pip_audit)) is not None:
            findings += parse_pip_audit(payload)
        if (payload := _load_json(opts.npm_audit)) is not None:
            findings += parse_npm_audit(payload)
        if (payload := _load_json(opts.trivy)) is not None:
            findings += parse_trivy(payload)
    except ScanUnreadable as exc:
        # Fail closed, and do so even in --report-only: "we could not read the scan" is not
        # a finding to triage later, it is a broken pipeline.
        print(f"::error::cannot read scan output — refusing to pass the gate: {exc}",
              file=sys.stderr)
        return 1

    verdict = apply_policy(findings, doc)
    verdict.problems = problems + verdict.problems

    summary = _summary(verdict, opts.report_only)
    print(summary)
    _write_step_summary(summary)

    for p in verdict.problems:
        print(f"::error::{p}")
    for f in verdict.blocked:
        print(f"::error::{f.scanner} {f.severity.upper()} {f.ident} in {f.package}"
              f"{' — fix: ' + f.fixed_version if f.fixed_version else ''}")
    for f, e in verdict.waived:
        print(f"::warning::waived until {e.get('expires')}: {f.ident} in {f.package}")

    if opts.report_only:
        print("report-only mode — not failing the build")
        return 0
    return 1 if (verdict.blocked or verdict.problems) else 0


if __name__ == "__main__":
    sys.exit(main())
