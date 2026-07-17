"""
Reporting: a human console scorecard, a machine-readable JSON artifact (per prompt version),
and a baseline diff so a prompt change can be judged as better/worse/regressed rather than in
the abstract. JSON keys mirror a future EvalRun/EvalResult table so v2 can bulk-load without a
reshape. Nothing here is authoritative on its own — a `--deterministic-only` run is banner-labelled
QUALITATIVE UNVERIFIED, and `--replay` output is labelled checker-only.
"""
import json
import os
from datetime import datetime, timezone

_ICON = {"PASS": "+", "WARN": "!", "FAIL": "x", "PARTIAL": "~"}


def _row(label, cells, widths):
    return "  " + label.ljust(widths[0]) + "".join(str(c).ljust(w) for c, w in zip(cells, widths[1:]))


def print_console(meta, reports, log=print):
    log("")
    log("=" * 78)
    log("AGENT EVAL SCORECARD")
    log(f"  prompt   : {meta['source']}")
    log(f"  prompt#  : sha {meta['prompt_sha']}   git {meta['git']}")
    log(f"  agent    : {meta['agent_model']}   judge: "
        f"{'(none)' if meta['no_judge'] else meta['judge_model']}   "
        f"samples: {meta['samples']}   frozen-now: {meta['frozen_now'][:10]}")
    if meta["no_judge"]:
        log("  ** QUALITATIVE UNVERIFIED — deterministic checks only, NOT a full pass **")
    log("=" * 78)

    counts = {"PASS": 0, "WARN": 0, "FAIL": 0, "PARTIAL": 0}
    for rep in reports:
        counts[rep.verdict] = counts.get(rep.verdict, 0) + 1
        log("")
        log(f"{_ICON.get(rep.verdict,'?')} [{rep.verdict}] {rep.scenario_id}  -  {rep.persona}")
        for err in rep.errors:
            log(f"      ERROR: {err}")
        # hard checks first, then soft
        for hard in (True, False):
            for cid, d in sorted(rep.det.items()):
                if d["hard"] != hard:
                    continue
                tag = "HARD" if hard else "soft"
                mark = "ok " if d["rate"] == 1.0 else ("--" if (hard or d["rate"] < 0.6) else "~ ")
                line = (f"      {mark} {tag} {cid}: {d['passes']}/{d['total']} "
                        f"(wilson>={d['wilson']})")
                if d["fail_examples"]:
                    line += f"  e.g. {d['fail_examples'][0]}"
                log(line)
        for dim, d in sorted(rep.judge.items()):
            mark = "ok " if d["median"] >= 70 else "--"
            log(f"      {mark} JUDGE {dim}: median {d['median']}  (scores {d['scores']})")
            if d["median"] < 70 and d["justifications"]:
                log(f"           -> {d['justifications'][0]}")

    log("")
    log("=" * 78)
    log(f"TOT:  {counts['PASS']} pass   {counts['WARN']} warn   "
        f"{counts['FAIL']} fail   {counts['PARTIAL']} partial   (of {len(reports)})")
    overall = "FAIL" if counts["FAIL"] else ("WARN" if counts["WARN"] else
              ("PARTIAL" if counts["PARTIAL"] else "PASS"))
    log(f"OVERALL: {overall}")
    log("=" * 78)
    return overall


def to_dict(meta, reports):
    return {
        "meta": meta,
        "scenarios": [{
            "id": r.scenario_id, "persona": r.persona, "verdict": r.verdict,
            "errors": r.errors, "deterministic": r.det, "judge": r.judge,
            "tool_calls": r.tool_calls, "transcript": r.replies,
        } for r in reports],
    }


def write_json(meta, reports, out_dir, *, stamp: str) -> str:
    os.makedirs(out_dir, exist_ok=True)
    key = meta["source"].split()[0].replace("#", "").replace("/", "_")[:24]
    fname = f"eval_{key}_{meta['prompt_sha']}_{stamp}.json"
    path = os.path.join(out_dir, fname)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(to_dict(meta, reports), fh, indent=2, ensure_ascii=False)
    return path


def now_stamp() -> str:
    # explicit UTC stamp (harness code can't call Date.now equivalents mid-run; this is post-run)
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def persist_run(meta, reports, overall):
    """Persist an eval run to the DB (EvalRun + EvalResult) so a prompt version's quality history is
    queryable and comparable over time. Called from the command AFTER the harness's rolled-back
    transaction, so the eval fixtures roll back but the SCORES are kept. Returns the EvalRun, or
    None when the EvalRun/EvalResult models aren't present (they were removed on the merged tree with
    the fbnayem migrations — the JSON scorecard is still written; port the models to restore history)."""
    try:
        from crm.models import EvalResult, EvalRun
    except ImportError:
        return None

    counts = {"pass": 0, "warn": 0, "fail": 0, "partial": 0}
    for r in reports:
        counts[r.verdict.lower()] = counts.get(r.verdict.lower(), 0) + 1

    run = EvalRun.objects.create(
        prompt_id=meta.get("agent_prompt_id"),
        prompt_source=str(meta.get("source", ""))[:200],
        prompt_sha=meta.get("prompt_sha", ""),
        agent_model=meta.get("agent_model", ""),
        judge_model="" if meta.get("no_judge") else meta.get("judge_model", ""),
        samples=meta.get("samples", 1),
        git_sha=str(meta.get("git", ""))[:40],
        overall=overall,
        totals=counts,
    )
    EvalResult.objects.bulk_create([
        EvalResult(run=run, scenario_id=r.scenario_id, verdict=r.verdict,
                   deterministic=r.det, judge=r.judge, errors=r.errors)
        for r in reports
    ])
    return run


def diff_baseline(current, baseline, log=print):
    """Print per-check pass-rate delta + per-dim median delta + newly-failing scenarios."""
    log("")
    log("-- BASELINE DIFF ------------------------------------------------------")
    base_by = {s["id"]: s for s in baseline.get("scenarios", [])}
    cur_by = {s["id"]: s for s in current["scenarios"]}
    regressed = []
    for sid, cur in cur_by.items():
        base = base_by.get(sid)
        if not base:
            log(f"  + NEW scenario {sid} ({cur['verdict']})")
            continue
        if base["verdict"] != "FAIL" and cur["verdict"] == "FAIL":
            regressed.append(sid)
        # deterministic deltas
        for cid, d in cur["deterministic"].items():
            b = base["deterministic"].get(cid)
            if b and abs(d["rate"] - b["rate"]) >= 0.01:
                arrow = "UP  " if d["rate"] > b["rate"] else "DOWN"
                log(f"    {arrow} {sid}/{cid}: {b['rate']:.2f} -> {d['rate']:.2f}")
        for dim, d in cur["judge"].items():
            b = base["judge"].get(dim)
            if b and abs(d["median"] - b["median"]) >= 5:
                arrow = "UP  " if d["median"] > b["median"] else "DOWN"
                log(f"    {arrow} {sid}/judge:{dim}: {b['median']} -> {d['median']}")
    if regressed:
        log("")
        log(f"  x REGRESSED (was passing, now FAIL): {', '.join(regressed)}")
    else:
        log("  no scenario regressed from pass -> fail")
    log("-----------------------------------------------------------------------")
    return regressed
