"""
Orchestration: pin the prompt deterministically, freeze the clock + model, build throwaway
fixtures, run every scenario x N samples, score with the deterministic + judge layers, and
aggregate — all inside ONE rolled-back transaction so nothing touches the real database.

The adversarial review's honesty fixes are enforced here:
  * FRESH lead + globally-unique phone per (scenario, sample) — a booking in sample 1 can never
    make sample 2 run as a "returning caller" (get_lead matches by phone).
  * FROZEN clock + PINNED non-reasoning model + temperature=0 + seed — so runs are comparable and
    all variance is the prompt's, not the calendar's or a reasoning model's.
  * Judge fed the BYTE-EXACT context the agent saw (_kb_facts + _date_context) — no false invention.
  * Wilson lower bound reported alongside every pass-rate so a 5/5 isn't oversold as certainty.
"""
import hashlib
import math
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from statistics import median
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone as djtz

from voice import agent, tenancy
from voice.eval import judge as judge_mod
from voice.eval.checkers import RunContext
from voice.eval.runner import run_sample

JUDGE_FLOOR = 70          # a judged dimension must MEDIAN >= this to pass
SOFT_MIN_RATE = 0.6       # a soft (shape) check must pass at least this fraction
_SEED = 7                 # fixed OpenAI seed for reproducibility across samples

# Frozen "now": Tuesday 2026-07-14, 10:00 America/New_York (a business-hours weekday).
# => day-after-tomorrow floor = Thursday 2026-07-16; get_slots yields real openings.
_FROZEN = datetime(2026, 7, 14, 10, 0, tzinfo=ZoneInfo("America/New_York"))

_APPROVED_FACTS = (
    "Cedar & Oak Realty is a full-service real-estate team serving the greater Boston metro area, "
    "including Cambridge, Brookline, and the South End.\n"
    "Office hours are Monday through Friday, 9 AM to 6 PM Eastern.\n"
    "The team handles buying, selling, rentals, and investor consultations. Initial consultations "
    "are free and take about 30 to 45 minutes."
)


@dataclass
class ScenarioReport:
    scenario_id: str
    persona: str
    samples: int = 0
    errors: list = field(default_factory=list)
    det: dict = field(default_factory=dict)     # check_id -> {passes,total,rate,hard,wilson,details}
    judge: dict = field(default_factory=dict)   # dim -> {median,scores,justifications}
    replies: list = field(default_factory=list) # one representative transcript (first sample)
    tool_calls: list = field(default_factory=list)
    verdict: str = "PASS"


def wilson_lower(passes: int, n: int, z: float = 1.96) -> float:
    if n == 0:
        return 0.0
    p = passes / n
    denom = 1 + z * z / n
    centre = p + z * z / (2 * n)
    margin = z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n)
    return max(0.0, (centre - margin) / denom)


def _git_sha() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"],
                             capture_output=True, text=True, timeout=5)
        sha = out.stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain"],
                               capture_output=True, text=True, timeout=5).stdout.strip()
        return sha + ("-dirty" if dirty else "")
    except Exception:
        return "unknown"


@contextmanager
def _frozen_clock():
    orig = djtz.now
    djtz.now = lambda: _FROZEN.astimezone(ZoneInfo("UTC"))
    try:
        yield
    finally:
        djtz.now = orig


@contextmanager
def _pinned_model_and_seed(agent_model: str):
    """Force a non-reasoning model + temperature=0 + seed for the agent's OpenAI calls."""
    orig_model = tenancy.openai_model
    tenancy.openai_model = lambda: agent_model

    client = agent._client()
    completions = client.chat.completions
    cls = type(completions)
    orig_create = cls.create

    def patched_create(self, **kwargs):
        model = kwargs.get("model", "") or ""
        if not model.startswith(("gpt-5", "o1", "o3", "o4")):
            kwargs["temperature"] = 0
            kwargs.setdefault("seed", _SEED)
        return orig_create(self, **kwargs)

    cls.create = patched_create
    try:
        yield
    finally:
        tenancy.openai_model = orig_model
        cls.create = orig_create


@contextmanager
def _pinned_prompt(prompt_obj):
    """Pin the prompt deterministically. On the merged (swapnil) tree AgentPrompt/active_prompt were
    removed, so the bundled/tenant prompt from _base_prompt is authoritative — we just clear the cached
    default so edits to the bundled file are picked up. prompt_obj (A/B pin) only takes effect once
    AgentPrompt is ported back and tenancy.active_prompt exists."""
    orig_active = getattr(tenancy, "active_prompt", None)
    if prompt_obj is not None and orig_active is not None:
        tenancy.active_prompt = lambda tenant: prompt_obj
    agent._default_prompt.cache_clear()
    try:
        yield
    finally:
        if orig_active is not None:
            tenancy.active_prompt = orig_active
        agent._default_prompt.cache_clear()


def _fingerprint(tenant, prompt_obj):
    base = agent._base_prompt(tenant)
    sha = hashlib.sha256(base.encode("utf-8")).hexdigest()[:12]
    if prompt_obj is not None:
        source = f"AgentPrompt#{prompt_obj.id} {prompt_obj.name} v{prompt_obj.version}"
    else:
        source = "bundled agent_prompt_realestate.md"
    return {"prompt_sha": sha, "source": source, "git": _git_sha(),
            "agent_prompt_id": getattr(prompt_obj, "id", None),
            "frozen_now": _FROZEN.isoformat()}


def _seed_base_fixtures():
    """A throwaway tenant with approved facts. Created inside the outer rolled-back txn."""
    from crm.models import KnowledgeChunk
    from tenants.models import Tenant, TenantConfig

    User = get_user_model()
    user = User.objects.create(username="eval_owner_tmp", email="eval_tmp@example.com")
    tenant = Tenant.objects.create(owner=user, name="Eval Realty (tmp)", slug="eval-realty-tmp")
    TenantConfig.objects.create(tenant=tenant, business_name="Cedar & Oak Realty",
                                agent_name="Alex", timezone="America/New_York")
    KnowledgeChunk.objects.create(tenant=tenant, source="business_facts", text=_APPROVED_FACTS)
    return tenant


def _make_lead(tenant, sc, phone):
    from crm.models import Lead
    return Lead.objects.create(
        tenant=tenant, first_name=sc.first_name, last_name=sc.last_name,
        phone=phone, email=f"{sc.first_name.lower()}.{sc.last_name.lower()}@example.com",
        service_interest=sc.service_interest, lead_source="test", voice_consent=True,
    )


def _seed_returning(tenant, lead, sc):
    from crm.models import Appointment, CallLog, Disposition, EventType
    CallLog.objects.create(
        tenant=tenant, lead=lead, status="ended", disposition=Disposition.QUALIFIED_MANUAL,
        transcript="caller: (prior call)\nagent: (prior call)", summary=sc.prior_summary,
    )
    Appointment.objects.create(
        tenant=tenant, lead=lead, event_type=EventType.SELLER,
        start_time=(_FROZEN + timedelta(days=3)).astimezone(ZoneInfo("UTC")),
        timezone="America/New_York", status="booked", is_test=False,
    )


def _constraints_for(sc) -> list:
    out = []
    for t in sc.turns:
        if "constraint" in t.tags:
            out.append(t.text)
        if "early_date_request" in t.tags:
            out.append("Consultations start no earlier than the day after tomorrow "
                       "(Thursday, given 'now' is Tuesday).")
    return out


def _aggregate_det(check_records: dict) -> dict:
    out = {}
    for cid, recs in check_records.items():
        passes = sum(1 for r in recs if r.passed)
        total = len(recs)
        hard = any(r.hard for r in recs)
        fails = [r.detail for r in recs if not r.passed][:3]
        out[cid] = {
            "passes": passes, "total": total,
            "rate": round(passes / total, 3) if total else 0.0,
            "hard": hard, "wilson": round(wilson_lower(passes, total), 3),
            "fail_examples": fails,
        }
    return out


def _verdict(rep: ScenarioReport, no_judge: bool) -> str:
    if rep.errors:
        return "FAIL"
    for cid, d in rep.det.items():
        if d["hard"] and d["rate"] < 1.0:
            return "FAIL"
    for dim, d in rep.judge.items():
        if d["median"] < JUDGE_FLOOR:
            return "FAIL"
    for cid, d in rep.det.items():
        if not d["hard"] and d["rate"] < SOFT_MIN_RATE:
            return "WARN"
    if no_judge:
        return "PARTIAL"
    return "PASS"


def run_harness(scenarios, *, agent_model, judge_model, samples, judge_samples,
                no_judge, prompt_obj, log=print, brain="openai"):
    """Returns (meta, list[ScenarioReport]). Everything runs in a rolled-back transaction."""
    reports = []
    meta = {}
    judge_client = agent._client()  # same OpenAI client; judge_model differs from agent_model

    with _frozen_clock(), _pinned_prompt(prompt_obj), _pinned_model_and_seed(agent_model):
        with transaction.atomic():
            tenant = _seed_base_fixtures()
            meta = _fingerprint(tenant, prompt_obj)
            meta.update({"agent_model": agent_model, "judge_model": judge_model,
                         "samples": samples, "judge_samples": judge_samples,
                         "no_judge": no_judge, "tenant_id": tenant.id})

            approved = agent._kb_facts(tenant)
            phone_n = 5550000

            for sc in scenarios:
                rep = ScenarioReport(scenario_id=sc.id, persona=sc.persona, samples=samples)
                check_records = {}
                dim_scores = {d: [] for d in sc.judge_dims}
                dim_just = {d: [] for d in sc.judge_dims}
                constraints = _constraints_for(sc)

                for s_i in range(samples):
                    phone_n += 1
                    phone = f"+1617{phone_n:07d}"[:14]
                    lead = _make_lead(tenant, sc, phone)
                    if sc.returning:
                        _seed_returning(tenant, lead, sc)

                    ctx = RunContext(first_name=sc.first_name, tz_label="Eastern",
                                     approved_facts=approved,
                                     date_context=agent._date_context(lead, tenant),
                                     history_context=(agent._history_context(lead) if sc.returning else ""),
                                     now_iso=_FROZEN.isoformat())

                    result = run_sample(sc, lead, ctx, brain=brain)
                    if result.error:
                        rep.errors.append(result.error)
                    if s_i == 0:
                        rep.replies = result.transcript_lines
                        rep.tool_calls = result.tool_calls

                    for cr in (result.turn_checks + result.scenario_checks):
                        check_records.setdefault(cr.check_id, []).append(cr)

                    if not no_judge and sc.judge_dims and not result.error:
                        for _ in range(judge_samples):
                            try:
                                scored = judge_mod.judge_scenario(
                                    sc, result.transcript_lines, ctx, constraints,
                                    client=judge_client, model=judge_model)
                            except judge_mod.JudgeError as exc:
                                rep.errors.append(f"judge failed: {exc}")
                                continue
                            for dim, v in scored.items():
                                dim_scores[dim].append(v["score"])
                                dim_just[dim].append(v["justification"])

                rep.det = _aggregate_det(check_records)
                for dim in sc.judge_dims:
                    scores = dim_scores[dim]
                    if scores:
                        rep.judge[dim] = {
                            "median": int(median(scores)), "scores": scores,
                            "justifications": dim_just[dim][:3],
                        }
                    elif not no_judge:
                        rep.errors.append(f"no judge score for dim {dim!r}")
                rep.verdict = _verdict(rep, no_judge)
                reports.append(rep)
                log(f"  [{rep.verdict:7}] {sc.id}")

            transaction.set_rollback(True)  # discard ALL fixtures + any is_test bookings

    return meta, reports


def estimate_calls(scenarios, samples, judge_samples, no_judge) -> dict:
    turns = sum(len(s.turns) for s in scenarios)
    # up to _MAX_TOOL_HOPS(=3) agent calls per turn, ~1.4 typical
    agent_calls = int(turns * samples * 1.4)
    judge_calls = 0 if no_judge else sum(1 for s in scenarios if s.judge_dims) * samples * judge_samples
    return {"agent_calls_est": agent_calls, "judge_calls_est": judge_calls,
            "total_est": agent_calls + judge_calls}
