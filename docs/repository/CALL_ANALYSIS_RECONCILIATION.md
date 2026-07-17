# CallAnalysis Reconciliation (Phase 1C)

**Status:** documented, NOT merged. Phase 1 adds **no second model and no schema change** — this
document records the two competing `CallAnalysis` designs that the fork reconciliation produced and
the recommended strategy for merging them in the **Agent Governance phase** (Phase 2 in the plan).

- Branch snapshot: `integrate/phase1b-merge` @ `fc72893`
- Fork reference: `feat/voice-agent-phase1b-complete` @ `ac73cd0`

## 1. The two designs

### 1.1 CURRENT — the model in the merged tree (authoritative)

Defined at `backend/crm/models.py` (`class CallAnalysis`, ~line 398), created by migration
`crm/0016_calllog_prompt_version_calllog_trace_callanalysis` (swapnil Phase 5, "Part P2.5").

| Field | Type | Meaning |
|---|---|---|
| `tenant` | FK → `tenants.Tenant`, null/blank, CASCADE, related_name `call_analyses` | tenant scoping (nullable, like every tenant FK in Phase 1) |
| `call_log` | OneToOne → `CallLog`, CASCADE, related_name **`analysis`** | one analysis per call |
| `rules` | JSON dict | `{rule_name: {"passed": bool, "evidence": str, "weight": int}}` |
| `score` | PositiveSmallIntegerField (0–100) | **weighted pass ratio of deterministic rules** |
| `flags` | JSON list | failed rule names, for filtering |
| `llm` | JSON dict | optional secondary layer (`{"notes": "..."}`) |
| `created_at` | auto_now_add | — |

**Producer pipeline (wired, live):**
`voice/postcall.save_call` → `transaction.on_commit` → `crm.tasks.analyze_call_task.delay(call_log_id)`
→ `crm/services/call_evaluator.analyze_call`.

Behavioral contract (load-bearing — preserve at merge time):

- **Deterministic first.** `evaluate_call()` is a pure function of the `CallLog` row (transcript +
  `CallLog.trace` decision trace). Seven rules with weights: `hold_before_finalize` (3),
  `readback_gap` (2), `timezone_spoken` (2), `excluded_day_compliance` (3), `dnc_respected` (3),
  `tool_failure_rate` (1), `reply_length` (1). Every failed rule names its **evidence**; rules that
  don't apply to a call are **skipped**, not counted as passes.
- **No hallucination guessing.** The model docstring is explicit: "each failed rule names its
  evidence — no unsupported 'hallucination' guesses". The optional LLM layer
  (`call_evaluator._llm_layer`) produces subjective *notes only* and is instructed **not** to judge
  factual accuracy; it "can only ADD color, never overwrite a deterministic result".
- **Idempotent.** `CallAnalysis.objects.update_or_create(call_log=...)` — re-running the task
  refreshes the same row.
- **Degrades cleanly.** No OpenAI key → LLM layer skipped, deterministic result still persisted.
  LLM failure never blocks the deterministic write.
- **Skips sandbox calls.** `postcall.save_call` does not dispatch analysis for `is_test` sessions.
- No per-tenant on/off switch: the deterministic layer always runs; only the LLM layer is gated
  (by key availability, not by tenant config).

### 1.2 PARKED — the fbnayem fork design (not in this tree's models)

Model defined **only on the fork branch** (`feat/voice-agent-phase1b-complete`,
`backend/crm/models.py` ~line 680). Its writer, `backend/crm/tasks_analysis.py`, **is present in
the merged tree but parked**: nothing imports it at runtime (verified — the only references are
docstrings), and Celery autodiscovery only loads `crm.tasks`.

| Field | Type | Meaning |
|---|---|---|
| `call_log` | OneToOne → `CallLog`, CASCADE, related_name **`analysis`** | one analysis per call |
| `ai_score` | PositiveIntegerField, null/blank | **LLM judge's holistic 1–100 score** |
| `hallucination_detected` | BooleanField, default False | LLM's verdict: did the AI make up facts? |
| `objection_handling_score` | PositiveIntegerField, null/blank | LLM 1–100, null when not applicable |
| `improvement_suggestions` | TextField, blank | 1–2 sentences of actionable coaching advice |
| `created_at` | auto_now_add | — |

Note: **no `tenant` FK** (tenant reachable only via `call_log.tenant`) and no `Meta.ordering`.

**Producer pipeline (parked):** `run_call_analysis()` (Celery task *or* daemon thread when eager)
→ `analyze_call_quality` — a single `response_format={"type": "json_object"}` OpenAI call using the
`_EVAL_SYS` judge prompt, then `CallAnalysis.objects.create(...)`. Distinctive behavior:

- **Per-tenant gate:** `TenantConfig.enable_ai_scoring` (a fork-only field — `getattr(cfg,
  'enable_ai_scoring', False)` returns False on the current `TenantConfig`, so the parked task
  would no-op today for any tenant that has a config row).
- **Not idempotent by upsert:** skips when `call_log.analysis` already exists ("Already analyzed"),
  else `create()` (vs. the current `update_or_create` refresh semantics).
- **Retries:** `max_retries=3` with exponential backoff.
- **Quality alerting hook** (`_maybe_quality_alert`): fires a `call.quality_alert` tenant webhook
  (`tenants/webhooks.py` — parked) + a tenant-tagged WARNING via `tenants/logctx.py` (parked) when
  `ai_score < QUALITY_ALERT_MIN_SCORE` (default 50) or `hallucination_detected`.
- Ships with a sibling task `extract_lead_fields` (deep lead extraction → Lead fields + re-score)
  that does **not** touch CallAnalysis — reconcile separately.

**Parked consumer:** `tenants/prompt_views.py` (A/B outcome reporting per `CallLog.prompt_version`)
aggregates `Avg("analysis__ai_score")`, `Avg("analysis__objection_handling_score")` and
`Count(..., filter=Q(analysis__hallucination_detected=True))` — i.e. it depends on the **fbnayem**
field names and would break against the current model. (`CallLog.prompt_version` itself *does*
exist in the merged tree, added by `crm/0016`.)

## 2. Field + behavior diff

### Field-level

| Concern | CURRENT (swapnil, in tree) | PARKED (fbnayem, fork) |
|---|---|---|
| Tenant scoping | explicit nullable `tenant` FK | none (implicit via `call_log`) |
| Link to call | OneToOne `call_log`, related_name `analysis` | identical — **collides**; the two models can never coexist |
| Primary number | `score` = deterministic weighted rule pass-ratio (0–100, default 0) | `ai_score` = LLM holistic judgment (1–100, nullable) |
| Rule detail | `rules` JSON with per-rule evidence + weight | — (no equivalent) |
| Failure summary | `flags` list of failed rule names | `hallucination_detected` bool only |
| Hallucination | deliberately **not** asserted without evidence | first-class LLM boolean |
| Objection handling | — | `objection_handling_score` (nullable int) |
| Coaching output | `llm.notes` (tone/pacing/missed cues; explicitly no factual judgment) | `improvement_suggestions` free text |
| Ordering | `-created_at`, verbose_name_plural | none |

### Behavior-level

| Concern | CURRENT | PARKED |
|---|---|---|
| Source of truth | transcript + `CallLog.trace` tool events (deterministic, reproducible) | transcript only, judged by an LLM (subjective, non-reproducible) |
| Cost profile | free unless LLM layer runs | one LLM call per analyzed call, always |
| Tenant opt-out | none (LLM layer keyed on API-key presence) | `enable_ai_scoring` per tenant |
| Re-run semantics | `update_or_create` → refresh | skip-if-exists → first write wins |
| Failure handling | LLM failure logged, deterministic result kept | task retry ×3 w/ backoff |
| Alerting | none | webhook + tenant-tagged log WARNING on low score / hallucination |
| Downstream | `api/tests/test_pipeline.py` asserts row creation; no dashboard endpoint yet | `tenants/prompt_views.py` A/B scorecard (parked) |

The two designs answer **different questions**: the current one asks *"did the agent follow the
protocol?"* (holds before finalize, DNC respected, timezone spoken — evidence-backed compliance);
the parked one asks *"was the agent any good, and can we coach it?"* (holistic quality, objection
handling, hallucination risk, improvement text). They are complementary layers, not rivals — which
is why the merge strategy below extends one model instead of choosing a winner.

## 3. Recommended merge strategy (Agent Governance phase — do NOT do in Phase 1)

1. **One model, one table.** Keep `crm.models.CallAnalysis` (current) as the single model. Never
   introduce the fork's model alongside it — both claim `CallLog.analysis` (OneToOne, same
   related_name), so coexistence is structurally impossible. Keep the `tenant` FK (the fork design
   lacking it is a downgrade for multi-tenant queries).
2. **Fold the judge fields in as a subordinate layer — one additive migration.** Add the four
   fbnayem fields to the existing model as nullable/blank columns: `ai_score`,
   `hallucination_detected` (nullable Boolean, so "not judged" ≠ "judged clean"),
   `objection_handling_score`, `improvement_suggestions`. Additive + nullable → no backfill, no
   data migration, existing rows unaffected.
   - *Cheaper interim variant:* pack the judge output into the existing `llm` JSONField
     (`llm = {"notes", "ai_score", "hallucination_detected", ...}`) with zero migration. Rejected
     as the end state because the port's main consumer (`prompt_views` A/B reporting) aggregates
     these fields with ORM `Avg`/`Count`, which wants real columns.
3. **Precedence rule (non-negotiable):** deterministic `rules`/`score`/`flags` remain
   authoritative and are never written by the LLM path; the judge layer only adds fields. Keep
   `score` (protocol compliance) and `ai_score` (LLM holistic) as **separate numbers with distinct
   labels** in any UI — averaging or substituting one for the other would destroy both meanings.
   Surface an LLM hallucination verdict as a *suspicion* (e.g. a `llm_hallucination_suspected`
   entry in `flags`), preserving the current model's "no unsupported hallucination guesses"
   philosophy.
4. **One producer pipeline.** Extend `call_evaluator.analyze_call` to run the fbnayem `_EVAL_SYS`
   judge as part of its existing optional LLM step (same `analyze_call_task` dispatch,
   `update_or_create` idempotency, evaluate-then-LLM ordering), gated by a ported
   `TenantConfig.enable_ai_scoring` field to control spend. Then retire
   `tasks_analysis.analyze_call_quality` (its thread-fallback dispatch and skip-if-exists semantics
   are superseded). Port `extract_lead_fields` separately — it writes Lead fields, not
   CallAnalysis, and is independently useful.
5. **Alerting comes after its dependencies.** `_maybe_quality_alert` needs `tenants/webhooks.py`
   and `tenants/logctx.py`, both parked with their own dispositions — port it only once those are
   adopted, and label alerts "possible hallucination" per point 3.
6. **Unblock the consumer.** With the columns from point 2, `tenants/prompt_views.py`'s
   aggregations (`analysis__ai_score`, `analysis__hallucination_detected`,
   `analysis__objection_handling_score`) work against the merged model as written; review it for
   tenant scoping before routing (it is a QUARANTINED module — see
   `docs/repository/PARKED_MODULE_INVENTORY`).
7. **Tests to carry over at merge time:** keep `test_pipeline`'s row-creation assertion; add
   coverage for judge-fields-null-when-no-key, per-tenant gate off → deterministic-only, and
   re-run refresh semantics.

## 4. What Phase 1 changed

Nothing in the schema or pipeline. This document + the import-smoke guard
(`api/tests/test_import_smoke.py`) are the only artifacts; `crm/tasks_analysis.py` remains parked
and unrouted, and the current `CallAnalysis` keeps working exactly as shipped in `crm/0016`.
