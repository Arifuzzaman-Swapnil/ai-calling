# CallAnalysis Reconciliation (Phase 1C)

**Status:** RECONCILED — merged in **merge-recovery Wave 4**. The two competing `CallAnalysis`
designs the fork reconciliation surfaced are now **one model, one table**: the deterministic
evaluator and the LLM QA judge live side by side on the single `crm.models.CallAnalysis`. This
document records the merged shape, the field-by-field mapping, and the precedence rules that keep
the two layers from stepping on each other. There is **no second model and no parked writer in the
live path** (see §4).

- Branch snapshot: `integrate/phase1b-merge` @ `cdd134b`
- Reconciliation landed by: migration `crm/0018_callanalysis_ai_score_and_more` (adds the four
  judge columns + the `CallLog.prompt` FK) and `crm/services/call_evaluator._llm_qa`.

## 1. The reconciled model

The single `CallAnalysis` now carries two layers: a deterministic protocol-compliance layer and a
subordinate LLM QA layer. Both write the same OneToOne row (`CallLog.analysis`).

### 1.1 Deterministic layer — `rules` / `score` / `flags` / `llm` (authoritative)

Defined at `backend/crm/models.py` (`class CallAnalysis`, ~line 403), originally created by
migration `crm/0016_calllog_prompt_version_calllog_trace_callanalysis` (swapnil Phase 5, "Part
P2.5").

| Field | Type | Meaning |
|---|---|---|
| `tenant` | FK → `tenants.Tenant`, null/blank, CASCADE, related_name `call_analyses` | tenant scoping (nullable, like every tenant FK in Phase 1) |
| `call_log` | OneToOne → `CallLog`, CASCADE, related_name **`analysis`** | one analysis per call |
| `rules` | JSON dict | `{rule_name: {"passed": bool, "evidence": str, "weight": int}}` |
| `score` | PositiveSmallIntegerField (0–100) | **weighted pass ratio of deterministic rules** |
| `flags` | JSON list | failed rule names, for filtering |
| `llm` | JSON dict | optional subjective notes layer (`{"notes": "..."}`) |
| `created_at` | auto_now_add | — |

**Producer pipeline (wired, live):**
`voice/postcall.save_call` → gated on the tenant's `TenantConfig.enable_ai_scoring` (default on) →
`transaction.on_commit` → `crm.tasks.analyze_call_task.delay(call_log_id)` →
`crm/services/call_evaluator.analyze_call`.

Behavioral contract (load-bearing — preserve):

- **Deterministic first.** `evaluate_call()` is a pure function of the `CallLog` row (transcript +
  `CallLog.trace` decision trace). Seven rules with weights: `hold_before_finalize` (3),
  `readback_gap` (2), `timezone_spoken` (2), `excluded_day_compliance` (3), `dnc_respected` (3),
  `tool_failure_rate` (1), `reply_length` (1). Every failed rule names its **evidence**; rules that
  don't apply to a call are **skipped**, not counted as passes.
- **No hallucination guessing in the deterministic layer.** The model docstring is explicit: "each
  failed rule names its evidence — no unsupported 'hallucination' guesses". The optional notes layer
  (`call_evaluator._llm_layer`) produces subjective *notes only* and "can only ADD color, never
  overwrite a deterministic result". (A first-class hallucination *verdict* now exists — but on the
  separate LLM QA layer, §1.2 — never as a deterministic `flags` entry.)
- **Idempotent.** `CallAnalysis.objects.update_or_create(call_log=...)` — re-running the task
  refreshes the same row.
- **Degrades cleanly.** No OpenAI key → both LLM layers (notes + QA) are skipped, the deterministic
  result is still persisted. An LLM failure never blocks the deterministic write.
- **Skips sandbox calls.** `postcall.save_call` does not dispatch analysis for `is_test` sessions.
- **Per-tenant switch.** Dispatch of the whole analysis is gated by `TenantConfig.enable_ai_scoring`
  (**default `True`**, applied in `postcall`). When a dispatch does run, the deterministic layer
  always runs; only the two LLM layers additionally require an OpenAI key.

### 1.2 LLM QA layer — `ai_score` / `hallucination_detected` / `objection_handling_score` / `improvement_suggestions` (folded in, Wave 4)

The four judge fields the fbnayem fork proposed as a *separate* model are now **columns on the same
`CallAnalysis`**, added by migration `crm/0018_callanalysis_ai_score_and_more` as
nullable/blank — additive, no backfill, existing rows unaffected.

| Field | Type | Meaning |
|---|---|---|
| `ai_score` | PositiveSmallIntegerField, null/blank | **LLM judge's holistic 1–100 score** |
| `hallucination_detected` | BooleanField, **default False** | LLM's verdict: did the AI state facts not supported by the transcript/script? |
| `objection_handling_score` | PositiveSmallIntegerField, null/blank | LLM 1–100, null when not applicable |
| `improvement_suggestions` | TextField, blank, default `""` | 1–2 sentences of actionable coaching advice |

**Producer:** within the *same* `call_evaluator.analyze_call` run — after the deterministic write
and the optional `_llm_layer` notes — `call_evaluator._llm_qa(call_log)` makes one
`response_format={"type": "json_object"}` OpenAI call using the `_QA_SYS` judge prompt and writes
the four fields via `analysis.save(update_fields=[...])`. Distinctive behavior:

- **Same dispatch, same idempotency.** No separate Celery task — it rides `analyze_call_task` +
  `update_or_create`, so a re-run refreshes the QA fields on the same row (unlike the fork's original
  skip-if-exists `create()`).
- **Gated on key + transcript length.** `_llm_qa` returns `{}` when no OpenAI key is configured or
  the transcript is < 20 chars; the deterministic result is still persisted.
- **Quality alerting.** `call_evaluator._maybe_quality_alert` fires a `call.quality_alert` tenant
  webhook (`tenants.webhooks.fire_webhook`) **plus** a WARNING log when `ai_score <
  settings.QUALITY_ALERT_MIN_SCORE` (**default 60**) or `hallucination_detected`; the alert is
  labeled "possible hallucination". Never raises.
- **Implementation notes vs. the fork's original plan.** `hallucination_detected` shipped as a
  `BooleanField(default=False)` (not the once-proposed nullable "not judged" tri-state); the
  per-tenant gate is `TenantConfig.enable_ai_scoring` applied at **dispatch** time (it gates the
  whole analysis, not just the judge); and there is **no `tenant` FK on the QA fields** because they
  share the single row's existing `tenant` FK.

**Consumer (routed, Wave 4):** `tenants/prompt_views.prompt_report` — served at
`GET /api/settings/prompts/report` — aggregates `Avg("analysis__ai_score")`,
`Avg("analysis__objection_handling_score")` and
`Count(..., filter=Q(analysis__hallucination_detected=True))` per **`CallLog.prompt`** version
(the A/B FK set in `agent.init_session`). It works against the merged model as written.

**Superseded / still parked:** the fork's standalone writer `crm/tasks_analysis.py`
(`run_call_analysis` / `analyze_call_quality`, thread-fallback dispatch, skip-if-exists semantics)
is **superseded by `_llm_qa` and remains parked** — nothing in the live path imports it (it is still
listed as a parked module in `api/tests/test_import_smoke.py` and excluded in `.coveragerc`). Its
sibling `extract_lead_fields` (deep lead extraction → Lead fields + re-score) is a separate concern
that does not touch `CallAnalysis`.

## 2. Layer diff (deterministic vs. LLM QA) — one model, two questions

The two layers now share one row; the diff below is a *within-model* comparison, not two rival
models.

### Field-level

| Concern | Deterministic layer (`rules`/`score`/`flags`/`llm`) | LLM QA layer (`ai_score`/…) |
|---|---|---|
| Tenant scoping | explicit nullable `tenant` FK (shared by both layers) | shares the same row's `tenant` FK |
| Link to call | OneToOne `call_log`, related_name `analysis` | same row — no separate link |
| Primary number | `score` = deterministic weighted rule pass-ratio (0–100, default 0) | `ai_score` = LLM holistic judgment (1–100, nullable) |
| Rule detail | `rules` JSON with per-rule evidence + weight | — (no equivalent) |
| Failure summary | `flags` list of failed rule names | `hallucination_detected` bool |
| Hallucination | deliberately **not** asserted without evidence in `flags` | first-class LLM boolean (`default False`) |
| Objection handling | — | `objection_handling_score` (nullable int) |
| Coaching output | `llm.notes` (tone/pacing/missed cues; explicitly no factual judgment) | `improvement_suggestions` free text |
| Ordering | `-created_at`, verbose_name_plural (`Meta` on the shared model) | — (shares the model's `Meta`) |

### Behavior-level

| Concern | Deterministic layer | LLM QA layer |
|---|---|---|
| Source of truth | transcript + `CallLog.trace` tool events (deterministic, reproducible) | transcript only, judged by an LLM (subjective, non-reproducible) |
| Cost profile | free — no network | one LLM call per analyzed call when a key is configured |
| Gate | tenant `enable_ai_scoring` at dispatch (default on) | same dispatch gate **plus** OpenAI-key presence + transcript ≥ 20 chars |
| Re-run semantics | `update_or_create` → refresh | rides the same `update_or_create` → refresh |
| Failure handling | pure function; always written when dispatched | LLM failure logged, deterministic result kept |
| Alerting | none | `call.quality_alert` webhook + WARNING log on low score / hallucination |
| Downstream | `api/tests/test_pipeline.py` asserts row creation | `prompt_views.prompt_report` A/B scorecard (routed) |

The two layers answer **different questions**: the deterministic one asks *"did the agent follow the
protocol?"* (holds before finalize, DNC respected, timezone spoken — evidence-backed compliance);
the QA layer asks *"was the agent any good, and can we coach it?"* (holistic quality, objection
handling, hallucination risk, improvement text). They are complementary layers on one row — which is
why the reconciliation **extended one model** rather than shipping two.

## 3. How the reconciliation was done (Wave 4 — landed)

1. **One model, one table.** Kept `crm.models.CallAnalysis` (deterministic) as the single model and
   never introduced the fork's rival model — both claimed `CallLog.analysis` (OneToOne, same
   related_name), so coexistence was structurally impossible. Kept the `tenant` FK (the fork design
   lacking it was a downgrade for multi-tenant queries).
2. **Folded the judge fields in as a subordinate layer — one additive migration.** Migration
   `crm/0018` added the four fbnayem fields to the existing model as nullable/blank columns:
   `ai_score`, `hallucination_detected`, `objection_handling_score`, `improvement_suggestions`.
   Additive + nullable → no backfill, no data migration, existing rows unaffected. (The cheaper
   interim variant of packing the judge output into the existing `llm` JSONField was rejected because
   the consumer, `prompt_views.prompt_report`, aggregates these fields with ORM `Avg`/`Count`, which
   wants real columns.)
3. **Precedence rule (live invariant).** Deterministic `rules`/`score`/`flags` remain authoritative
   and are never written by the LLM path; the judge layer only adds fields. `score` (protocol
   compliance) and `ai_score` (LLM holistic) are **separate columns with distinct meanings** — a UI
   must never average or substitute one for the other. The hallucination *verdict* is exposed as the
   first-class `hallucination_detected` boolean and surfaced by `_maybe_quality_alert` as a "possible
   hallucination" suspicion, never written into the deterministic `flags`.
4. **One producer pipeline.** `call_evaluator.analyze_call` runs, in order: `evaluate_call`
   (deterministic write) → `_llm_layer` (subjective notes) → `_llm_qa` (the `_QA_SYS` judge writing
   the four fields) → `_maybe_quality_alert` — all under one `analyze_call_task` dispatch with
   `update_or_create` idempotency. The fork's `tasks_analysis.analyze_call_quality` was retired from
   the live path (its thread-fallback dispatch and skip-if-exists semantics are superseded); the file
   remains physically present but parked. `extract_lead_fields` stays a separate concern.
5. **Alerting is live.** `_maybe_quality_alert` fires `call.quality_alert` via
   `tenants.webhooks.fire_webhook` (now adopted) plus a WARNING log, gated on
   `QUALITY_ALERT_MIN_SCORE` (default 60) or `hallucination_detected`, labeled "possible
   hallucination".
6. **Consumer unblocked + routed.** With the real columns from point 2,
   `tenants/prompt_views.prompt_report`'s aggregations
   (`analysis__ai_score`, `analysis__hallucination_detected`, `analysis__objection_handling_score`)
   work against the merged model and are wired at `GET /api/settings/prompts/report`
   (`IsTenantAdmin`, tenant-scoped).
7. **Tests.** `api/tests/test_pipeline.py` still asserts row creation; the LLM QA path degrades
   cleanly when no key is configured (judge fields left null) and rides the same `update_or_create`
   refresh semantics.

## 4. What Wave 4 changed

The merge that earlier phases only *documented* has now **landed**. Migration `crm/0018` added the
four QA columns (plus the `CallLog.prompt` A/B FK); `crm/services/call_evaluator` gained `_llm_qa`
and `_maybe_quality_alert`; `TenantConfig.enable_ai_scoring` gates dispatch (default on);
`tenants/webhooks.py` is adopted for the quality alert; and `tenants/prompt_views.prompt_report` is
routed. The deterministic layer (`crm/0016`) is unchanged and keeps working exactly as shipped.
`crm/tasks_analysis.py` remains present but **parked and superseded** by `_llm_qa`.
