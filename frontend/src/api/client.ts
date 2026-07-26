import axios from "axios";

import type {
  Appointment,
  AvailabilitySlots,
  CalendarFeed,
  CallScript,
  GoogleStatus,
  LeadDetail,
  LeadListItem,
  Message,
  Metrics,
  Paginated,
  Task,
  TimeOff,
} from "../types";

const baseURL = import.meta.env.VITE_API_BASE ?? "http://localhost:8000/api";

export const http = axios.create({ baseURL, timeout: 20000 });

// ── auth token storage ──
const ACCESS_KEY = "ac_access";
const REFRESH_KEY = "ac_refresh";

export const tokenStore = {
  get access() {
    return localStorage.getItem(ACCESS_KEY);
  },
  set(access: string, refresh?: string) {
    localStorage.setItem(ACCESS_KEY, access);
    if (refresh) localStorage.setItem(REFRESH_KEY, refresh);
  },
  clear() {
    localStorage.removeItem(ACCESS_KEY);
    localStorage.removeItem(REFRESH_KEY);
  },
};

// Attach the JWT to every request.
http.interceptors.request.use((config) => {
  const t = tokenStore.access;
  if (t) config.headers.Authorization = `Bearer ${t}`;
  return config;
});

// On 401, try to renew the access token with the stored 14-day refresh token and replay the
// request ONCE; only if that fails do we clear the session and bounce to /login. Previously a 401
// logged the user out immediately, so an expired 12-hour access token blanked the whole app even
// though a valid refresh token was sitting unused in localStorage.
let refreshPromise: Promise<string | null> | null = null;

async function refreshAccessToken(): Promise<string | null> {
  const refresh = localStorage.getItem(REFRESH_KEY);
  if (!refresh) return null;
  try {
    // Bare axios (no interceptors) so a failing refresh can never recurse into this handler.
    const r = await axios.post(`${baseURL}/auth/refresh`, { refresh });
    const access = (r.data as { access?: string })?.access;
    if (access) {
      localStorage.setItem(ACCESS_KEY, access);
      return access;
    }
  } catch {
    /* fall through to logout */
  }
  return null;
}

http.interceptors.response.use(
  (r) => r,
  async (error) => {
    const original = error?.config;
    const status = error?.response?.status;
    const isAuthCall = typeof original?.url === "string" && original.url.includes("/auth/");

    if (status === 401 && original && !original._retry && !isAuthCall) {
      original._retry = true;
      refreshPromise = refreshPromise ?? refreshAccessToken();
      const access = await refreshPromise;
      refreshPromise = null;
      if (access) {
        original.headers = original.headers ?? {};
        original.headers.Authorization = `Bearer ${access}`;
        return http(original); // replay the original request with the fresh token
      }
    }

    if (status === 401 && !isAuthCall) {
      tokenStore.clear();
      const path = window.location.pathname;
      if (!["/login", "/signup", "/apply"].some((p) => path.startsWith(p))) {
        window.location.assign("/login");
      }
    }
    return Promise.reject(error);
  },
);

export interface LeadFilters {
  status?: string;
  service_interest?: string;
  urgency_score?: string;
  search?: string;
  page?: number;
  archived?: number;
}

export interface AgentPrompt {
  id: number;
  name: string;
  content: string;
  version: number;
  is_active: boolean;
  weight: number;
  created_at: string;
  updated_at: string;
}
export interface PromptReportRow {
  prompt_id: number;
  name: string;
  version: number;
  is_active: boolean;
  weight: number;
  calls: number | null;
  booked: number | null;
  booking_rate: number | null;
  avg_ai_score: number | null;
  avg_objection_score: number | null;
  hallucination_rate: number | null;
  outcomes_pending?: boolean;
}

// Phase 2 T1.2 — OpenAI-vs-Gemini comparison on real calls.
export interface BrainMetricRow {
  brain_provider: string;
  calls: number;
  booked: number;
  booking_rate: number;
  avg_ai_score: number | null;
  avg_objection_score: number | null;
  hallucination_rate: number;
  avg_duration_seconds: number | null;
  avg_llm_latency_ms: number | null;
}

export interface LiveCall {
  id: number;
  retell_call_id: string;
  status: string;
  duration_seconds: number | null;
  transcript_preview: string;
  lead_id: number | null;
  lead_name: string;
  lead_phone: string;
  started_at: string;
}
export interface FunnelData {
  funnel: { total_leads: number; contacted: number; answered: number; qualified: number; booked: number };
  conversion_rates: { contact_rate: number; answer_rate: number; qualify_rate: number; book_rate: number };
}

export interface AuthResult {
  access: string;
  refresh: string;
  tenant: { name: string; slug: string };
}
export interface Me {
  email: string;
  is_staff: boolean;
  tenant: { name: string; slug: string } | null;
}

export interface AgentSettings {
  agent_name: string;
  business_name: string;
  agent_prompt: string;
  welcome_greeting: string;
  tts_voice: string;
  telnyx_tts_voice: string;
  recording_disclosure: string;
  business_facts: string;
  enable_ai_scoring: boolean;
  logo_url: string;
  primary_color: string;
  email_footer: string;
  custom_domain: string;
  brain_provider: string; // "" = inherit platform default | "openai" | "gemini"
}
export interface VoiceOption {
  id: string;
  label: string;
}
export interface VoiceCatalog {
  twilio: VoiceOption[];
  telnyx: VoiceOption[];
  active_provider: string;
}
export interface TelephonyStatus {
  configured: boolean;
  from_number: string;
  account_sid_masked: string;
  valid: boolean | null;
  provider: string;
  telnyx_configured: boolean;
  telnyx_from_number: string;
  telnyx_api_key_masked: string;
  telnyx_texml_app_id: string;
  telnyx_account_sid: string;
  public_base_configured: boolean;
}
export interface TelephonyInput {
  twilio_account_sid?: string;
  twilio_auth_token?: string;
  twilio_from_number?: string;
  transfer_number?: string;
  telnyx_api_key?: string;
  telnyx_from_number?: string;
  telnyx_texml_app_id?: string;
  telnyx_account_sid?: string;
}

export interface GoogleSettings {
  configured: boolean;
  client_id_masked: string;
  has_secret: boolean;
  redirect_uri: string;
  connected: boolean;
  connected_email: string;
}

export interface SheetSource {
  id: number;
  name: string;
  spreadsheet_id: string;
  worksheet: string;
  header_row: number;
  default_service_interest: string;
  auto_call: boolean;
  voice_consent: boolean;
  enabled: boolean;
  last_row: number;
  last_synced: string | null;
  has_credentials: boolean;
  created_at: string;
}
export interface SheetSourceInput {
  name?: string;
  spreadsheet_id: string;
  worksheet?: string;
  service_account_json: string;
  header_row?: number;
  auto_call?: boolean;
  voice_consent?: boolean;
}

export interface KnowledgeSource {
  id: number;
  kind: string;
  url: string;
  title: string;
  status: string;
  chunks: number;
  created_at: string;
}
export interface KnowledgePayload {
  sources: KnowledgeSource[];
  chunk_count: number;
  last_ingested: string | null;
}

export interface UsageSummary {
  calls: number;
  call_minutes: number;
  sms: number;
  email: number;
  llm_tokens: number;
  embedding_tokens: number;
}
export interface AdminTenant {
  id: number;
  name: string;
  slug: string;
  status: string;
  owner_email: string;
  created_at: string;
  plan: string | null;
  sub_status: string | null;
  twilio_configured: boolean;
  kb_chunks: number;
  leads: number;
  usage: UsageSummary;
  limits: { call_minutes: number | null; sms: number | null };
}
export interface AuditEntry {
  id: number;
  created_at: string;
  action: string;
  actor: string | null;
  tenant: string | null;
  target_type: string;
  target_id: string;
  ip: string | null;
  /** Free-form per-action detail (scope, reason, hash prefix…). Always present server-side. */
  metadata?: Record<string, unknown>;
}

// ── number suppression (Phase 3, P3-03) ──
/** The raw number is never stored and never returned; only a 12-char hash prefix leaves
 *  the server. See backend/tenants/admin_views.py::_suppression_row. */
export interface SuppressionRow {
  id: number;
  phone_hash_prefix: string;
  scope: "global" | "tenant";
  tenant: string | null;
  reason: string;
  source: string;
  created_by: string | null;
  created_at: string;
}
export interface SuppressionQuery {
  scope?: "global" | "tenant";
  tenant?: string;
  source?: string;
  hash_prefix?: string;
  q?: string;
  from?: string;
  to?: string;
  limit?: number;
  offset?: number;
}
export interface SuppressionPage {
  results: SuppressionRow[];
  count: number;
  limit: number;
  offset: number;
  /** Standing totals over the whole ledger, not the current filter. */
  counts: { total: number; global: number; tenant: number; last_7d: number };
}

// ── dead-letter queue (Phase 3, P3-05) ──
export interface DeadLetterRow {
  id: number;
  task_name: string;
  task_id: string;
  status: "pending" | "replayed" | "discarded";
  error_code: string;
  error_category: string;
  /** Already redacted server-side. */
  error_message: string;
  correlation_id: string;
  tenant: { id: number; slug: string } | null;
  created_at: string;
  replayed_at: string | null;
  replayed_by: string | null;
  replay_count: number;
  replay_task_id: string;
  reviewed_at: string | null;
  reviewed_by: string | null;
  review_note: string;
  has_args: boolean;
  has_kwargs: boolean;
  /** Detail route only — pre-redacted JSON strings, not structures. */
  args?: string;
  kwargs?: string;
}
export interface DeadLetterQuery {
  status?: string;
  task_name?: string;
  tenant_id?: string;
  error_code?: string;
  error_category?: string;
  correlation_id?: string;
  q?: string;
  from?: string;
  to?: string;
  limit?: number;
  offset?: number;
}
export interface DeadLetterPage {
  results: DeadLetterRow[];
  count: number;
  limit: number;
  offset: number;
  facets: {
    statuses: Record<string, number>;
    task_names: { value: string; count: number }[];
    error_categories: Record<string, number>;
  };
}
export interface DeadLetterOutcome {
  dead_letter_id: number;
  ok: boolean;
  action: string;
  detail: string;
  task_id: string;
  status: string;
}
export interface DeadLetterBulkResult {
  requested: number;
  applied: number;
  results: DeadLetterOutcome[];
}

// ── feature flags & emergency controls (Phase 3, P3-02) ──
export interface FeatureFlagRow {
  id: number;
  key: string;
  enabled: boolean;
  tenant: string | null;
  user_id: number | null;
  user_email: string | null;
  environment: string;
  rollout_percent: number | null;
  note: string;
  updated_at: string;
  updated_by: string | null;
  scope: "global" | "tenant" | "user";
}
export interface FlagWrite {
  key: string;
  enabled: boolean;
  /** Required by the server — a blank reason is a 400. */
  note: string;
  tenant_slug?: string;
  user_email?: string;
  environment?: string;
  rollout_percent?: number | null;
  /**
   * Must equal `key` when globally DISABLING a high-blast control (outbound_calls,
   * messaging, sms, email, inbound_calls, provider:*, function_endpoints). The server
   * rejects it with `code: "confirmation_required"` otherwise — enforced there, not here,
   * so no client can skip it.
   */
  confirm?: string;
}

// ── operator health overview (Phase 3, P3-04) ──
export type HealthState = "healthy" | "degraded" | "unavailable" | "unknown";
export interface HealthComponent {
  component: string;
  state: HealthState;
  detail: string;
  latency_ms: number | null;
  checked_at: string;
  /** Non-secret extras: worker_count, tenants_configured, relay_git_sha, reason, … */
  meta: Record<string, unknown>;
}
export interface HealthOverview {
  overall: HealthState;
  generated_at: string;
  cached: boolean;
  release: {
    service?: string;
    environment?: string;
    git_sha?: string;
    build_time?: string;
    relay_git_sha?: string;
    /** Human release tag (v1.4.2); falls back to the SHA when the build supplies none. */
    release_version?: string;
    /** When THIS process started serving — not when the image was built. */
    started_at?: string;
  };
  components: HealthComponent[];
}

// ── shared idempotency ledger (Phase 3, P3-01) ──
export interface LedgerRow {
  id: number;
  operation: string;
  idempotency_key: string;
  status: string; // processing | succeeded | failed_retryable | failed_final | expired
  result_type: string;
  result_id: string;
  response_code: number | null;
  error_code: string;
  tenant: string | null;
  created_at: string;
  updated_at: string;
  locked_until: string | null;
  expires_at: string;
  /** Detail route only — withheld from list responses (can carry booking detail). */
  response_payload?: Record<string, unknown>;
}
export interface LedgerQuery {
  operation?: string;
  status?: string;
  tenant?: string;
  key?: string;
  from?: string;
  to?: string;
  limit?: number;
  offset?: number;
}
export interface LedgerPage {
  results: LedgerRow[];
  count: number;
  limit: number;
  offset: number;
  facets: { operations: Record<string, number>; statuses: Record<string, number> };
  /** The canonical list, so a type with zero rows renders as "never exercised". Every entry
   *  needs a label in Idempotency.tsx's OP_LABEL — its test suite enforces that. */
  protected_operations: string[];
}
export interface OpenAiKeyStatus {
  configured: boolean;
  model: string;
  embed_model: string;
  updated_at: string;
  // Multi-brain (Phase 1.5)
  gemini_configured: boolean;
  gemini_model: string;
  default_brain_provider: string; // openai | gemini
}

export interface AiProvidersPayload {
  openai_api_key?: string;
  openai_model?: string;
  gemini_api_key?: string;
  gemini_model?: string;
  default_brain_provider?: string;
}

// ── in-app logs viewer ──
export interface LogQuery {
  scope?: "all";
  tenant_id?: number;
  q?: string;
  level?: string;
  status?: string;
  since_hours?: number;
  limit?: number;
  offset?: number;
  // ── Phase 3, P3-06 ──
  /** ISO date or datetime; composes with since_hours (both apply, narrower wins). */
  from?: string;
  to?: string;
  correlation_id?: string;
  error_category?: string;
  /** Friendly alias over logger_name prefixes: api | relay | worker | provider. */
  source?: string;
  logger?: string;
  has_traceback?: string;
  /** Activity: prefix match. "webhook." is how the webhook-type filter is served. */
  action?: string;
  actor?: string;
  target_type?: string;
  // Calls + activity. On AuditLog these resolve against (target_type, target_id); on
  // CallLog, `lead_id` is a column and `call_id` is the row's own pk. Not supported on
  // system logs, which carry neither — use `correlation_id` there.
  lead_id?: number;
  call_id?: number;
  provider?: string;
  direction?: string;
  call_type?: string;
  disposition?: string;
  recording_status?: string;
  retell_call_id?: string;
}

// ── call lifecycle timeline (Phase 3, P3-06) ──
export interface TimelineEvent {
  at: string;
  source:
    | "call" | "recording" | "message" | "appointment"
    | "system_log" | "audit" | "dead_letter" | "idempotency";
  type: string;
  title: string;
  detail: string;
  level: "info" | "success" | "warning" | "error";
  ref: { kind: string; id: number } | null;
}
export interface CallTimeline {
  call: CallLogRow;
  correlation_id: string;
  events: TimelineEvent[];
  truncated: boolean;
}
export interface LogPage<T> {
  results: T[];
  count: number;
  limit: number;
  offset: number;
}
export interface LogTenant {
  id: number;
  name: string;
}
export interface SystemLogRow {
  id: number;
  level: string;
  logger_name: string;
  message: string;
  traceback: string;
  has_traceback: boolean;
  module: string;
  func: string;
  line: number | null;
  correlation_id: string;
  error_category: string;
  created_at: string;
  tenant: LogTenant | null;
}
export interface ActivityLogRow {
  id: number;
  action: string;
  actor: string | null;
  target_type: string;
  target_id: string;
  ip: string | null;
  metadata: Record<string, unknown>;
  correlation_id: string;
  created_at: string;
  tenant: LogTenant | null;
}
export interface CallLogRow {
  id: number;
  provider: string;
  call_type: string;
  status: string;
  disposition: string;
  duration_seconds: number | null;
  summary: string;
  direction: string;
  correlation_id: string;
  retell_call_id: string;
  has_recording: boolean;
  recording_status: string;
  // ── recording lifecycle (Phase 3, P3-07) ──
  recording_status_label: string;
  recording_verified: boolean;
  /** Presence only — the digest itself never leaves the server. */
  recording_has_checksum: boolean;
  recording_expires_at: string | null;
  recording_deleted_at: string | null;
  /** Stable machine code from CallLog.RecordingError. */
  recording_error: string;
  /** The fixed label for that code — never exception text. */
  recording_error_message: string;
  /** False for unsafe_url (still unsafe) and for deleted/expired (nothing to fetch). */
  recording_retryable: boolean;
  recording_url: string;
  lead: { id: number; name: string; phone: string } | null;
  created_at: string;
  tenant: LogTenant | null;
}

// ── Phase 4: lead intelligence (P4-01 … P4-06) ──

/** Distinguishes "we asked and they didn't know" from "we never asked" (P4-01). */
export type KnowledgeState =
  | "known"
  | "unknown"
  | "not_asked"
  | "refused"
  | "not_applicable";

export type FactStatus = "active" | "superseded" | "disputed" | "retracted";

/** `ai_inference` can never carry explicitly_confirmed — enforced by a DB check constraint. */
export type FactSource =
  | "call"
  | "form"
  | "sms"
  | "email"
  | "import"
  | "manual"
  | "ai_inference";

export interface LeadFact {
  id: number;
  fact_key: string;
  /** Spoken-friendly label, e.g. "budget up to" rather than "max". */
  label: string;
  category: string;
  fact_value: string;
  normalised_value: string;
  knowledge_state: KnowledgeState;
  source_type: FactSource;
  source_call_id: number | null;
  evidence_text: string;
  evidence_turn_id: string;
  confidence: number;
  explicitly_confirmed: boolean;
  status: FactStatus;
  superseded_by_id: number | null;
  is_active: boolean;
  first_seen_at: string;
  last_confirmed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface FirstInteraction {
  original_source: string;
  original_message: string;
  original_service_interest: string;
  original_source_page: string;
  campaign: string | null;
  utm_source: string;
  utm_campaign: string;
  urgency: string;
  location: string;
  budget_text: string;
  expectation: string;
  objection: string;
  consent_snapshot: Record<string, unknown>;
  first_contact_result: string;
  first_contact_call_id: number | null;
  first_contact_at: string | null;
  sealed: boolean;
  occurred_at: string;
}

export interface LatestInteraction {
  latest_call_id: number | null;
  latest_outcome: string;
  latest_channel: string;
  latest_at: string | null;
  confirmed_requirements: {
    fact_key: string;
    label: string;
    value: string;
    confidence: number;
    call_id: number | null;
    confirmed_at: string | null;
  }[];
  current_objection: string;
  sentiment: string;
  next_appointment_id: number | null;
  promised_followup: string;
  promised_followup_at: string | null;
  unresolved_questions: { question: string; asked_on_call_id: number | null }[];
  contact_preference: string;
  next_best_action: string;
  next_best_action_reason: string;
  next_best_action_confidence: number;
  relationship_stage: string;
  updated_at: string;
}

export interface LeadFactsPayload {
  facts: LeadFact[];
  first_interaction: FirstInteraction | null;
  latest_interaction: LatestInteraction | null;
  open_reviews: number;
}

export type LeadFactAction =
  | { action: "confirm"; evidence?: string }
  | { action: "correct"; value: string; evidence?: string }
  | { action: "retract"; reason?: string };

export interface MemoryEvent {
  id: number;
  event_type: string;
  summary: string;
  /** {"old": …, "new": …, "evidence": …} — the diff, kept even if the facts are archived. */
  payload: Record<string, unknown>;
  source_type: FactSource;
  call_id: number | null;
  fact_id: number | null;
  appointment_id: number | null;
  actor: string | null;
  occurred_at: string;
  created_at: string;
}

export interface MemoryQuery {
  call?: number;
  event_type?: string;
  since?: string;
  until?: string;
  limit?: number;
  offset?: number;
}

export type ReviewKind =
  | "conflict"
  | "low_confidence"
  | "needs_readback"
  | "unverified_identity";
export type ReviewStatus = "open" | "accepted" | "rejected" | "superseded";

export interface ReviewItem {
  id: number;
  kind: ReviewKind;
  status: ReviewStatus;
  lead: { id: number; name: string; phone: string };
  proposed: { fact_key?: string; value?: string; category?: string; [k: string]: unknown };
  /** What is on file today — without it the reviewer cannot adjudicate anything. */
  conflicting: {
    id: number;
    fact_key: string;
    value: string;
    explicitly_confirmed: boolean;
    confidence: number;
    evidence_text: string;
    source_call_id: number | null;
  } | null;
  source_call_id: number | null;
  evidence_text: string;
  confidence: number;
  resolution_note: string;
  resolved_by: string | null;
  resolved_at: string | null;
  created_at: string;
}

export interface ReviewQuery {
  status?: ReviewStatus | "all";
  kind?: ReviewKind;
  lead?: number;
  limit?: number;
  offset?: number;
}

export interface ReviewQueuePage extends LogPage<ReviewItem> {
  open_count: number;
}

export interface CampaignRow {
  id: number;
  name: string;
  description: string;
  trigger_event: string;
  is_active: boolean;
  lead_count: number | null;
  created_at: string;
  updated_at: string;
}

export interface CampaignInput {
  name: string;
  description?: string;
  trigger_event?: string;
  is_active?: boolean;
}

// ── Phase 4: custom AI questions (P4-09 … P4-16) ──

/** The 15 answer types the builder offers. */
export type AnswerTypeValue =
  | "short_text" | "long_text" | "yes_no" | "single_choice" | "multi_choice"
  | "number" | "currency" | "date" | "time" | "datetime"
  | "phone" | "email" | "address" | "rating" | "structured";

/** The 8 outcomes an asked question can have. */
export type AnswerStatusValue =
  | "answered" | "partial" | "not_asked" | "skipped"
  | "refused" | "unknown" | "needs_confirmation" | "conflicts";

export type ConditionOperator =
  | "equals" | "not_equals" | "contains" | "not_contains" | "empty" | "not_empty"
  | "greater_than" | "less_than" | "before" | "after";

export type ConditionSource =
  | "answer" | "lead" | "call" | "campaign" | "service" | "appointment_type" | "stage";

export interface ConditionRule {
  source: ConditionSource;
  key?: string;
  operator: ConditionOperator;
  value?: string | number | null;
}

export interface ConditionGroup {
  match: "all" | "any";
  rules: (ConditionRule | ConditionGroup)[];
}

export type ConditionNode = ConditionRule | ConditionGroup | Record<string, never>;

export interface AnswerOption {
  value: string;
  label: string;
}

export interface AIQuestion {
  id: number;
  title: string;
  question_text: string;
  spoken_variations: string[];
  internal_key: string;
  answer_type: AnswerTypeValue;
  answer_options: AnswerOption[];
  validation_rules: Record<string, unknown>;
  is_required: boolean;
  is_active: boolean;
  is_archived: boolean;
  display_order: number;
  campaign: number | null;
  call_type: string;
  service_interest: string;
  appointment_type: string;
  ask_on_inbound: boolean;
  ask_on_outbound: boolean;
  /** 0 = the answer never goes stale; otherwise re-confirm after this many days. */
  stale_after_days: number;
  condition_rules: ConditionNode;
  /** Human summary of `condition_rules`, e.g. "answer.budget greater than 500000". */
  condition_summary: string;
  requires_readback: boolean;
  answer_count: number | null;
  set_count: number | null;
  version: number;
  created_at: string;
  updated_at: string;
}

export type AIQuestionInput = Partial<
  Omit<AIQuestion, "id" | "version" | "created_at" | "updated_at" |
    "condition_summary" | "requires_readback" | "answer_count" | "set_count">
>;

export interface AIQuestionRevision {
  id: number;
  version: number;
  title: string;
  question_text: string;
  spoken_variations: string[];
  answer_type: AnswerTypeValue;
  answer_options: AnswerOption[];
  validation_rules: Record<string, unknown>;
  is_required: boolean;
  condition_rules: ConditionNode;
  reason: string;
  created_by: string | null;
  created_at: string;
}

export interface QuestionPreview {
  spoken: string[];
  answer_type: AnswerTypeValue;
  sample?: {
    ok: boolean;
    outcome?: "refused" | "unknown";
    normalised?: string;
    code?: string;
    message?: string;
    needs_readback?: boolean;
  };
}

export interface QuestionSetItem {
  id: number;
  question: AIQuestion;
  display_order: number;
  required_override: boolean | null;
  is_required: boolean;
}

export interface QuestionSet {
  id: number;
  name: string;
  kind: string;
  description: string;
  version: number;
  is_active: boolean;
  campaign: number | null;
  service_interest: string;
  call_type: string;
  direction: "inbound" | "outbound" | "both";
  /** Blank = any AI representative; otherwise matches TenantConfig.agent_name. */
  agent_name: string;
  items: QuestionSetItem[];
  question_count: number;
  usage_count: number;
  created_at: string;
  updated_at: string;
}

export type QuestionSetInput = Partial<
  Omit<QuestionSet, "id" | "items" | "question_count" | "usage_count" |
    "version" | "created_at" | "updated_at">
>;

export interface CallAnswer {
  id: number;
  question: number;
  question_key: string;
  question_title: string;
  /** What the question says TODAY. */
  question_current_text: string;
  question_version: number;
  /** What was actually asked when this answer was given. */
  question_text_snapshot: string;
  /** The literal sentence the caller heard (differs when the agent rephrased). */
  spoken_question: string;
  /** True when the question has been reworded since this answer. */
  is_stale_wording: boolean;
  answer_type: AnswerTypeValue;
  is_required: boolean;
  raw_answer: string;
  normalised_answer: string;
  answer_status: AnswerStatusValue;
  confidence: number;
  evidence_text: string;
  transcript_turn_id: string;
  explicitly_confirmed: boolean;
  include_in_memory: boolean;
  internal_note: string;
  edited_by: string | null;
  edited_at: string | null;
  call_log: number;
  question_set: number | null;
  question_set_name: string | null;
  /** The booking this answer's call produced, if any (P4-15). */
  related_appointment: {
    id: number;
    event_type: string;
    start_time: string | null;
    status: string;
  } | null;
  answered_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface LeadAnswersPayload {
  results: CallAnswer[];
  latest_ids: number[];
  unanswered_required: { id: number; key: string; title: string; text: string }[];
  conflicts: number;
  needs_confirmation: number;
}

export interface QuestionPlanEntry {
  question_id: number;
  key: string;
  text: string;
  required: boolean;
  answer_type: AnswerTypeValue;
  options: AnswerOption[];
  version: number;
}

export interface QuestionPlanSkip {
  question_id: number;
  key: string;
  reason: string;
  known_value: string;
}

export interface CallQuestionsPayload {
  plan: {
    question_set_id?: number;
    question_set_name?: string;
    question_set_version?: number;
    to_ask?: QuestionPlanEntry[];
    skipped?: QuestionPlanSkip[];
    required_count?: number;
    optional_count?: number;
  };
  answers: CallAnswer[];
  failed_attempts: Record<string, number>;
  completion: {
    total: number;
    answered: number;
    confirmed: number;
    needs_confirmation: number;
    refused: number;
    skipped: number;
    conflicts: number;
  };
}

// ── Phase 4 Tranche C: notes, briefs, analytics (P4-17, P4-19, P4-21) ──

/** One entry in a provenance section of the call note. */
export interface NoteFact {
  label: string;
  value: string;
  evidence: string;
  source_call_id?: number | null;
  confidence?: number;
}

export interface CallNoteStructured {
  purpose: string;
  outcome: string;
  /** The caller said it AND confirmed it. */
  confirmed: NoteFact[];
  /** Captured but never read back — verify before relying on it. */
  unconfirmed: NoteFact[];
  /** The AI's read of the caller, never their words. */
  interpretation: { claim: string; basis: string; confidence?: number; kind?: string }[];
  /** Asked and never answered, or required and never completed. */
  outstanding: { question: string; asked_on_call_id: number | null; reason: string }[];
  questions: {
    question: string; spoken: string; answer: string; status: string;
    confirmed: boolean; required: boolean; evidence: string;
  }[];
  corrections: { label: string; old: unknown; new: unknown; evidence: string }[];
  objections: { detail: string; evidence: string; confirmed: boolean }[];
  preferences: { detail: string; evidence: string; confirmed: boolean }[];
  commitments: {
    lead: { detail: string; evidence: string }[];
    business: { detail: string; evidence: string }[];
  };
  appointment: {
    id: number; event_type: string; start_time: string | null;
    timezone: string; status: string;
  } | null;
  next_action: { action?: string; reason?: string; confidence?: number };
}

export interface CallNotePayload {
  note: {
    short_summary: string;
    crm_note: string;
    structured: CallNoteStructured;
    confirmed_count: number;
    unconfirmed_count: number;
    outstanding_count: number;
    generated_at: string;
  } | null;
  /** The model's own narrative, kept alongside the assembled note. */
  summary: string;
}

export interface BriefContent {
  identity: { name: string; phone: string; email: string; timezone: string };
  appointment: {
    id: number; event_type: string; start_time: string | null;
    timezone: string; meet_link: string;
  };
  original_enquiry: string;
  first_interaction: Record<string, unknown>;
  latest_interaction: Record<string, unknown>;
  questions: {
    question: string; answer: string; status: string;
    confirmed: boolean; evidence: string; call_id: number | null;
  }[];
  confirmed_requirements: NoteFact[];
  objections: { detail: string; evidence: string }[];
  motivation: { claim: string; basis: string; kind?: string }[];
  budget: string;
  timeline: string;
  communication_preference: string;
  commitments: {
    lead?: { detail: string; evidence: string }[];
    business?: { detail: string; evidence: string }[];
  };
  open_questions: { question: string; asked_on_call_id?: number | null }[];
  missing_required: { id: number; key: string; title: string; text: string }[];
  recommended_next_step: string;
  links: {
    call_id: number | null;
    transcript_available: boolean;
    recording_available: boolean;
  };
}

export interface AppointmentBriefPayload {
  brief: {
    id: number;
    version: number;
    content: BriefContent;
    missing_required: { id: number; key: string; title: string; text: string }[];
    source_call_id: number | null;
    generated_at: string;
    generated_by: string | null;
  } | null;
}

export interface QuestionMetricRow {
  question_id: number;
  key: string;
  title: string;
  version: number;
  current_version: number;
  is_required: boolean;
  answer_type: AnswerTypeValue;
  selected: number;
  asked: number;
  answered: number;
  skipped: number;
  refused: number;
  unknown: number;
  partial: number;
  confirmed: number;
  conflicts: number;
  failed_attempts: number;
  /** Mean seconds between asking and answering; null when never measured. */
  avg_answer_seconds: number | null;
  /** Position in the question set, for comparing orderings. */
  display_order: number;
  answer_rate: number | null;
  refusal_rate: number | null;
  partial_rate: number | null;
  confirmation_rate: number | null;
  conflict_rate: number | null;
  confusion_rate: number | null;
  booking_rate: number | null;
  drop_rate: number | null;
  /** False when `asked` is below the minimum sample — every rate above is noise. */
  sufficient_sample: boolean;
}

export interface QuestionRecommendation {
  question_id: number;
  key: string;
  title: string;
  kind: string;
  evidence: string;
  advice: string;
  sample: number;
}

export interface QuestionMetricsPayload {
  rows: QuestionMetricRow[];
  totals: {
    questions: number; asked: number; answered: number;
    answer_rate: number | null; booking_rate: number | null;
  };
  days: number;
  min_sample: number;
  recommendations: QuestionRecommendation[];
}

export type AnswerAction =
  | { action: "confirm"; evidence?: string }
  | { action: "correct"; value: string; evidence?: string }
  | { action: "note"; internal_note: string }
  | { action: "memory"; include_in_memory: boolean };

export const api = {
  // ── auth ──
  signup: (email: string, password: string, business_name: string) =>
    http
      .post<AuthResult>("/auth/signup", { email, password, business_name })
      .then((r) => r.data),
  login: (email: string, password: string) =>
    http
      .post<{ access: string; refresh: string }>("/auth/login", {
        username: email,
        password,
      })
      .then((r) => r.data),
  me: () => http.get<Me>("/auth/me").then((r) => r.data),

  // ── per-tenant settings ──
  getAgentSettings: () => http.get<AgentSettings>("/settings/agent").then((r) => r.data),
  saveAgentSettings: (p: Partial<AgentSettings>) =>
    http.patch<AgentSettings>("/settings/agent", p).then((r) => r.data),
  getVoices: () => http.get<VoiceCatalog>("/settings/voices").then((r) => r.data),
  getVoiceSample: (provider: string, voiceId: string) =>
    http
      .get(`/settings/voices/${provider}/${encodeURIComponent(voiceId)}/sample`, { responseType: "blob" })
      .then((r) => r.data as Blob),
  getCallRecording: (callId: number) =>
    http.get(`/calls/${callId}/recording`, { responseType: "blob" }).then((r) => r.data as Blob),
  getTelephony: (validate = false) =>
    http
      .get<TelephonyStatus>("/settings/telephony", { params: validate ? { validate: 1 } : {} })
      .then((r) => r.data),
  saveTelephony: (p: TelephonyInput) =>
    http.patch<TelephonyStatus>("/settings/telephony", p).then((r) => r.data),

  // ── Google Calendar OAuth credentials (per-tenant) ──
  getGoogleSettings: () => http.get<GoogleSettings>("/settings/google").then((r) => r.data),
  saveGoogleSettings: (p: { google_client_id?: string; google_client_secret?: string }) =>
    http.patch<GoogleSettings>("/settings/google", p).then((r) => r.data),

  // ── Google Sheets lead sources ──
  getSheets: () =>
    http.get<{ sources: SheetSource[] }>("/settings/sheets").then((r) => r.data),
  addSheet: (p: SheetSourceInput) =>
    http
      .post<{ sources: SheetSource[]; share_with?: string; hint?: string }>("/settings/sheets", p)
      .then((r) => r.data),
  deleteSheet: (id: number) => http.delete(`/settings/sheets/${id}`).then((r) => r.data),
  syncSheet: (id: number) =>
    http
      .post<{ created: number; called: number; skipped: number; sources: SheetSource[] }>(
        `/settings/sheets/${id}/sync`,
        {},
      )
      .then((r) => r.data),

  // ── knowledge base ──
  getKnowledge: () => http.get<KnowledgePayload>("/settings/knowledge").then((r) => r.data),
  addKnowledgeUrl: (url: string) => {
    const fd = new FormData();
    fd.append("url", url);
    return http.post("/settings/knowledge", fd).then((r) => r.data);
  },
  addKnowledgeText: (text: string, title?: string) => {
    const fd = new FormData();
    fd.append("text", text);
    if (title) fd.append("title", title);
    return http.post("/settings/knowledge", fd).then((r) => r.data);
  },
  addKnowledgeFile: (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return http.post("/settings/knowledge", fd).then((r) => r.data);
  },
  deleteKnowledge: (id: number) =>
    http.delete(`/settings/knowledge/${id}`).then((r) => r.data),
  rebuildKnowledge: () =>
    http.post<KnowledgePayload & { created: number }>("/settings/knowledge/rebuild", {}).then((r) => r.data),

  // ── test your agent ──
  testStart: (p: { name?: string; service_interest?: string; phone?: string; email?: string }) =>
    http.post<{ session_id: string; greeting: string }>("/agent/test/start", p).then((r) => r.data),
  testTurn: (session_id: string, text: string) =>
    http.post<{ reply: string }>("/agent/test/turn", { session_id, text }).then((r) => r.data),
  testEnd: (session_id: string) =>
    http.post("/agent/test/end", { session_id }).then((r) => r.data),

  // ── platform admin (staff only) ──
  adminTenants: () =>
    http.get<{ tenants: AdminTenant[] }>("/admin/tenants").then((r) => r.data.tenants),
  adminSuspend: (id: number) =>
    http.post<{ id: number; status: string }>(`/admin/tenants/${id}/suspend`).then((r) => r.data),
  // NB: call as `() => api.adminAudit()`, never as a bare `queryFn: api.adminAudit` —
  // React Query passes a QueryFunctionContext as arg 0, which would land in `params`.
  adminAudit: (params: { tenant?: string; action?: string } = {}) =>
    http.get<{ entries: AuditEntry[] }>("/admin/audit", { params }).then((r) => r.data.entries),

  // ── number suppression (Phase 3, P3-03) ──
  adminSuppressions: (params: SuppressionQuery = {}) =>
    http.get<SuppressionPage>("/admin/suppressions", { params }).then((r) => r.data),
  /** POST-for-read on purpose: a raw number in a query string lands in access logs,
   *  any CDN in front, and browser history. Returns EVERY blocking row, unscoped. */
  adminSuppressionCheck: (phone: string) =>
    http
      .post<{ suppressed: boolean; matches: SuppressionRow[] }>("/admin/suppressions/check", { phone })
      .then((r) => r.data),
  adminSuppressCreate: (body: {
    phone: string;
    reason: string;
    tenant_slug?: string;
    /** Required and equal to "GLOBAL" when tenant_slug is omitted — a platform-wide row
     *  blocks every tenant. */
    confirm?: string;
  }) =>
    http
      .post<{ suppressed: boolean; created: boolean; scope: string }>("/admin/suppress-number", body)
      .then((r) => r.data),
  /** `confirm` must equal the row's 12-char hash prefix. */
  adminSuppressionDelete: (id: number, confirm: string, reason?: string) =>
    http
      .delete<{ removed: number }>(`/admin/suppressions/${id}`, { data: { confirm, reason } })
      .then((r) => r.data),

  // ── dead-letter queue (Phase 3, P3-05) ──
  deadLetters: (params: DeadLetterQuery = {}) =>
    http.get<DeadLetterPage>("/admin/dead-letters", { params }).then((r) => r.data),
  deadLetterDetail: (id: number) =>
    http.get<DeadLetterRow>(`/admin/dead-letters/${id}`).then((r) => r.data),
  deadLetterReplay: (id: number) =>
    http.post<DeadLetterOutcome>(`/admin/dead-letters/${id}/replay`).then((r) => r.data),
  deadLetterDiscard: (id: number, note?: string) =>
    http.post<DeadLetterOutcome>(`/admin/dead-letters/${id}/discard`, { note }).then((r) => r.data),
  deadLetterReview: (id: number, note: string) =>
    http.post<DeadLetterOutcome>(`/admin/dead-letters/${id}/review`, { note }).then((r) => r.data),
  /** `confirm` must be exactly `"REPLAY 12"` / `"DISCARD 3"`, matching the id count. */
  deadLetterBulk: (action: "replay" | "discard", ids: number[], confirm: string, note?: string) =>
    http
      .post<DeadLetterBulkResult>("/admin/dead-letters/bulk", { action, ids, confirm, note })
      .then((r) => r.data),

  // ── feature flags & emergency controls (Phase 3, P3-02) ──
  /**
   * Returns the rows AND the environment the server is running as. The page needs the
   * latter to reproduce the resolver's environment filter — without it, an override scoped
   * to staging renders as the platform-wide state (S9).
   */
  adminFlags: () =>
    http
      .get<{ flags: FeatureFlagRow[]; environment: string }>("/admin/flags")
      .then((r) => ({ flags: r.data.flags, environment: r.data.environment || "" })),
  adminSetFlag: (body: FlagWrite) =>
    http.post<FeatureFlagRow>("/admin/flags", body).then((r) => r.data),
  /** Removes the row so the key falls back to its code default. `confirm` is the flag key. */
  adminDeleteFlag: (id: number, confirm: string) =>
    http.delete<{ removed: number }>(`/admin/flags/${id}`, { data: { confirm } }).then((r) => r.data),

  // ── operator health overview (Phase 3, P3-04) ──
  // Always 200, even when overall is "unavailable" — the status code is about fetching the
  // report, not its verdict. `fresh` bypasses the server-side cache (rate-limited there).
  healthOverview: (fresh = false) =>
    http
      .get<HealthOverview>("/health/overview", { params: fresh ? { fresh: 1 } : {} })
      .then((r) => r.data),

  // ── shared idempotency ledger (Phase 3, P3-01) ──
  adminIdempotency: (params: LedgerQuery = {}) =>
    http.get<LedgerPage>("/admin/idempotency", { params }).then((r) => r.data),
  adminIdempotencyDetail: (id: number) =>
    http.get<LedgerRow>(`/admin/idempotency/${id}`).then((r) => r.data),
  adminGetOpenAiKey: () => http.get<OpenAiKeyStatus>("/admin/openai-key").then((r) => r.data),
  adminSetOpenAiKey: (openai_api_key: string, openai_model?: string) =>
    http.put<OpenAiKeyStatus>("/admin/openai-key", { openai_api_key, openai_model }).then((r) => r.data),
  // Multi-brain (Phase 1.5): rotate Gemini creds / set the system-default brain. Same endpoint,
  // partial payload — an unconfigured provider can never be made the default (server enforces).
  adminSetAiProviders: (payload: AiProvidersPayload) =>
    http.put<OpenAiKeyStatus>("/admin/openai-key", payload).then((r) => r.data),

  // ── reads ──
  getMetrics: () => http.get<Metrics>("/metrics").then((r) => r.data),

  // ── in-app logs viewer ──
  getSystemLogs: (params: LogQuery = {}) =>
    http.get<LogPage<SystemLogRow>>("/logs/system", { params }).then((r) => r.data),
  getActivityLogs: (params: LogQuery = {}) =>
    http.get<LogPage<ActivityLogRow>>("/logs/activity", { params }).then((r) => r.data),
  // ── recording lifecycle actions (Phase 3, P3-07) ──
  retryRecording: (callId: number, force = false) =>
    http
      .post<{ queued: boolean; status: string; task_id?: string; detail: string }>(
        `/calls/${callId}/recording/retry`, { force })
      .then((r) => r.data),
  /** Staff only. `confirm` must be exactly `DELETE <id>`; removes the AUDIO only. */
  deleteRecording: (callId: number, confirm: string, reason: string) =>
    http
      .post<{ deleted: boolean; status: string; detail: string }>(
        `/calls/${callId}/recording/delete`, { confirm, reason })
      .then((r) => r.data),

  // ── call lifecycle timeline + filtered CSV export (Phase 3, P3-06) ──
  getCallTimeline: (callId: number, params: { scope?: "all" } = {}) =>
    http.get<CallTimeline>(`/logs/calls/${callId}/timeline`, { params }).then((r) => r.data),
  /** Returns the blob plus whether the server capped the row count. */
  exportLogs: (table: "system" | "activity" | "calls", params: LogQuery = {}) =>
    http
      .get(`/logs/export`, { params: { ...params, table }, responseType: "blob" })
      .then((r) => ({
        blob: r.data as Blob,
        truncated: r.headers["x-export-truncated"] === "1",
      })),

  getCallLogs: (params: LogQuery = {}) =>
    http.get<LogPage<CallLogRow>>("/logs/calls", { params }).then((r) => r.data),

  getLeads: (filters: LeadFilters = {}) =>
    http
      .get<Paginated<LeadListItem>>("/leads", { params: filters })
      .then((r) => r.data),

  getLead: (id: number | string) =>
    http.get<LeadDetail>(`/leads/${id}`).then((r) => r.data),

  getAppointments: (when?: "upcoming" | "past") =>
    http
      .get<Paginated<Appointment>>("/appointments", { params: { when } })
      .then((r) => r.data),

  // ── calendar: unified feed + open slots ──
  getCalendar: (start?: string, end?: string) =>
    http.get<CalendarFeed>("/calendar", { params: { start, end } }).then((r) => r.data),
  getAvailability: (params: { days?: number; limit?: number; event_type?: string } = {}) =>
    http.get<AvailabilitySlots>("/availability", { params }).then((r) => r.data),

  // ── calendar: tasks ──
  getTasks: (start?: string, end?: string) =>
    http.get<Paginated<Task>>("/tasks", { params: { start, end } }).then((r) => r.data),
  createTask: (p: Partial<Task>) => http.post<Task>("/tasks", p).then((r) => r.data),
  updateTask: (id: number, p: Partial<Task>) =>
    http.patch<Task>(`/tasks/${id}`, p).then((r) => r.data),
  deleteTask: (id: number) => http.delete(`/tasks/${id}`).then((r) => r.data),

  // ── calendar: day-off / time off ──
  getTimeOff: () => http.get<Paginated<TimeOff>>("/timeoff").then((r) => r.data),
  createTimeOff: (p: Partial<TimeOff>) => http.post<TimeOff>("/timeoff", p).then((r) => r.data),
  deleteTimeOff: (id: number) => http.delete(`/timeoff/${id}`).then((r) => r.data),

  // ── Google Calendar (read-only import) ──
  googleStatus: () => http.get<GoogleStatus>("/integrations/google/status").then((r) => r.data),
  googleConnect: () =>
    http.post<{ auth_url: string }>("/integrations/google/connect", {}).then((r) => r.data),
  googleSync: () =>
    http
      .post<{ ok: boolean; imported: number; last_synced: string | null }>(
        "/integrations/google/sync",
        {},
      )
      .then((r) => r.data),
  googleDisconnect: () =>
    http.post<{ ok: boolean; connected: boolean }>("/integrations/google/disconnect", {}).then((r) => r.data),

  // ── actions ──
  // `brain` optionally overrides the reasoning brain for THIS call (Phase 1.5); "" = system default.
  callLead: (id: number, brain = "") =>
    http.post(`/leads/${id}/call`, brain ? { brain } : {}).then((r) => r.data),

  markDnc: (id: number, reason = "") =>
    http.post(`/leads/${id}/dnc`, { reason }).then((r) => r.data),

  // DELETE archives (soft delete, restorable); permanent purge is a separate backend
  // endpoint requiring typed confirmation and is deliberately not exposed in the UI yet.
  deleteLead: (id: number) => http.delete(`/leads/${id}`).then((r) => r.data),
  restoreLead: (id: number) => http.post(`/leads/${id}/restore`, {}).then((r) => r.data),
  purgeLead: (id: number) => http.delete(`/leads/${id}/purge`).then((r) => r.data),
  updateLead: (id: number, p: Partial<LeadDetail>) =>
    http.patch<LeadDetail>(`/leads/${id}`, p).then((r) => r.data),

  // ── prompt governance (Wave 3) ──
  listPrompts: () => http.get<AgentPrompt[]>("/settings/prompts").then((r) => r.data),
  createPrompt: (p: { name: string; content: string; weight?: number }) =>
    http.post<AgentPrompt>("/settings/prompts", p).then((r) => r.data),
  updatePrompt: (id: number, p: Partial<AgentPrompt>) =>
    http.patch<AgentPrompt>(`/settings/prompts/${id}`, p).then((r) => r.data),
  deletePrompt: (id: number) => http.delete(`/settings/prompts/${id}`).then((r) => r.data),
  activatePrompt: (id: number) => http.post(`/settings/prompts/${id}/activate`, {}).then((r) => r.data),
  deactivatePrompt: (id: number) => http.post(`/settings/prompts/${id}/deactivate`, {}).then((r) => r.data),
  promptReport: () =>
    http.get<{ report: PromptReportRow[]; note?: string }>("/settings/prompts/report").then((r) => r.data),

  // ── dashboards (Wave 2 restore) ──
  getLiveCalls: () => http.get<{ live_calls: LiveCall[] }>("/calls/live").then((r) => r.data.live_calls),
  getFunnel: () => http.get<FunnelData>("/metrics/funnel").then((r) => r.data),
  metricsByBrain: () =>
    http.get<{ report: BrainMetricRow[] }>("/metrics/by-brain").then((r) => r.data.report),
  exportCsv: (entity: "leads" | "appointments" | "calls" = "leads") =>
    http.get(`/exports`, { params: { entity }, responseType: "blob" }).then((r) => r.data as Blob),

  // ── pre-call AI Q&A script ──
  getLeadScript: (id: number) =>
    http
      .get<{ script: CallScript; updated_at: string | null }>(`/leads/${id}/script`)
      .then((r) => r.data),
  generateLeadScript: (id: number) =>
    http
      .post<{ script: CallScript; updated_at: string | null }>(`/leads/${id}/script/generate`, {})
      .then((r) => r.data),
  saveLeadScript: (id: number, script: CallScript) =>
    http
      .patch<{ script: CallScript; updated_at: string | null }>(`/leads/${id}/script`, { script })
      .then((r) => r.data),

  // ── manual outbound message (SMS / email) ──
  sendLeadMessage: (id: number, payload: { channel: "sms" | "email"; body: string; subject?: string }) =>
    http.post<Message>(`/leads/${id}/message`, payload).then((r) => r.data),

  // ── Phase 4: custom AI questions (P4-09, P4-11) ──
  getQuestions: (params: { archived?: 1 } = {}) =>
    http.get<AIQuestion[]>("/settings/questions", { params }).then((r) => r.data),
  createQuestion: (payload: AIQuestionInput) =>
    http.post<AIQuestion>("/settings/questions", payload).then((r) => r.data),
  updateQuestion: (id: number, payload: AIQuestionInput) =>
    http.patch<AIQuestion>(`/settings/questions/${id}`, payload).then((r) => r.data),
  archiveQuestion: (id: number) =>
    http.delete(`/settings/questions/${id}`).then((r) => r.data),
  restoreQuestion: (id: number) =>
    http.post<AIQuestion>(`/settings/questions/${id}/restore`, {}).then((r) => r.data),
  reorderQuestions: (order: number[]) =>
    http.post<{ order: number[] }>("/settings/questions/reorder", { order }).then((r) => r.data),
  questionRevisions: (id: number) =>
    http
      .get<{ current_version: number; revisions: AIQuestionRevision[] }>(
        `/settings/questions/${id}/revisions`)
      .then((r) => r.data),
  previewQuestion: (payload: AIQuestionInput & { question_id?: number; sample_answer?: string }) =>
    http.post<QuestionPreview>("/settings/questions/preview", payload).then((r) => r.data),

  getQuestionSets: () =>
    http.get<QuestionSet[]>("/settings/question-sets").then((r) => r.data),
  createQuestionSet: (payload: QuestionSetInput) =>
    http.post<QuestionSet>("/settings/question-sets", payload).then((r) => r.data),
  updateQuestionSet: (id: number, payload: QuestionSetInput) =>
    http.patch<QuestionSet>(`/settings/question-sets/${id}`, payload).then((r) => r.data),
  deleteQuestionSet: (id: number) =>
    http.delete(`/settings/question-sets/${id}`).then((r) => r.data),
  setQuestionSetItems: (
    id: number,
    items: { question: number; required_override?: boolean | null }[],
  ) =>
    http.put<QuestionSet>(`/settings/question-sets/${id}/items`, { items }).then((r) => r.data),
  duplicateQuestionSet: (id: number, name?: string) =>
    http
      .post<QuestionSet>(`/settings/question-sets/${id}/duplicate`, name ? { name } : {})
      .then((r) => r.data),
  activateQuestionSet: (id: number, active: boolean) =>
    http
      .post<QuestionSet>(`/settings/question-sets/${id}/activate`, { active })
      .then((r) => r.data),

  // ── Phase 4: collected answers (P4-15, P4-16) ──
  getLeadAnswers: (id: number, params: { call?: number; question_set?: number; status?: string } = {}) =>
    http.get<LeadAnswersPayload>(`/leads/${id}/answers`, { params }).then((r) => r.data),
  patchLeadAnswer: (leadId: number, answerId: number, payload: AnswerAction) =>
    http
      .patch<{ answer: CallAnswer }>(`/leads/${leadId}/answers/${answerId}`, payload)
      .then((r) => r.data),
  // ── Phase 4 Tranche C: notes, briefs, analytics (P4-17, P4-19, P4-21) ──
  getCallNote: (callId: number) =>
    http.get<CallNotePayload>(`/calls/${callId}/note`).then((r) => r.data),
  getAppointmentBrief: (appointmentId: number) =>
    http.get<AppointmentBriefPayload>(`/appointments/${appointmentId}/brief`).then((r) => r.data),
  regenerateAppointmentBrief: (appointmentId: number) =>
    http
      .post<AppointmentBriefPayload>(`/appointments/${appointmentId}/brief`, {})
      .then((r) => r.data),
  getQuestionMetrics: (params: { days?: number; question_set?: number; campaign?: number } = {}) =>
    http.get<QuestionMetricsPayload>("/metrics/questions", { params }).then((r) => r.data),

  getCallQuestions: (callId: number) =>
    http.get<CallQuestionsPayload>(`/calls/${callId}/questions`).then((r) => r.data),

  // ── Phase 4: lead memory (P4-01 … P4-06) ──
  getLeadFacts: (id: number, params: { history?: 1; category?: string } = {}) =>
    http.get<LeadFactsPayload>(`/leads/${id}/facts`, { params }).then((r) => r.data),
  patchLeadFact: (leadId: number, factId: number, payload: LeadFactAction) =>
    http
      .patch<{ fact: LeadFact | null }>(`/leads/${leadId}/facts/${factId}`, payload)
      .then((r) => r.data),
  getLeadMemory: (id: number, params: MemoryQuery = {}) =>
    http.get<LogPage<MemoryEvent>>(`/leads/${id}/memory`, { params }).then((r) => r.data),

  // ── Phase 4: memory review queue (P4-05 / P4-08) ──
  getReviewQueue: (params: ReviewQuery = {}) =>
    http.get<ReviewQueuePage>("/review-queue", { params }).then((r) => r.data),
  resolveReview: (id: number, payload: { accept: boolean; note?: string; value?: string }) =>
    http
      .post<{ item: ReviewItem; fact: LeadFact | null }>(`/review-queue/${id}/resolve`, payload)
      .then((r) => r.data),

  // ── Phase 4: campaigns ──
  getCampaigns: () => http.get<CampaignRow[]>("/settings/campaigns").then((r) => r.data),
  createCampaign: (payload: CampaignInput) =>
    http.post<CampaignRow>("/settings/campaigns", payload).then((r) => r.data),
  updateCampaign: (id: number, payload: Partial<CampaignInput>) =>
    http.patch<CampaignRow>(`/settings/campaigns/${id}`, payload).then((r) => r.data),
  deleteCampaign: (id: number) =>
    http.delete(`/settings/campaigns/${id}`).then((r) => r.data),

  // ── public intake ──
  submitLead: (payload: Record<string, unknown>) =>
    http.post("/leads/intake", payload).then((r) => r.data),

  // ── self-serve reschedule / cancel ──
  manageDetail: (token: string) =>
    http.get(`/appointments/manage/${token}`).then((r) => r.data),
  manageVerify: (token: string, id: { email?: string; phone?: string }) =>
    http.post(`/appointments/manage/${token}/verify`, id).then((r) => r.data),
  manageSlots: (token: string) =>
    http.get<{ timezone: string; slots: string[] }>(`/appointments/manage/${token}/slots`).then((r) => r.data),
  manageReschedule: (token: string, payload: Record<string, unknown>) =>
    http.post(`/appointments/manage/${token}/reschedule`, payload).then((r) => r.data),
  manageCancel: (token: string, id: { email?: string; phone?: string }) =>
    http.post(`/appointments/manage/${token}/cancel`, id).then((r) => r.data),
};
