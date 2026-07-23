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
  has_recording: boolean;
  recording_status: string;
  recording_url: string;
  lead: { id: number; name: string; phone: string } | null;
  created_at: string;
  tenant: LogTenant | null;
}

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
  adminAudit: () =>
    http.get<{ entries: AuditEntry[] }>("/admin/audit").then((r) => r.data.entries),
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
