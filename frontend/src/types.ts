// Mirrors the Django models / serializers (crm/models.py, crm/serializers.py).

export type UrgencyScore = "hot" | "warm" | "nurture" | "unqualified" | "unknown";

export interface LeadListItem {
  id: number;
  full_name: string;
  first_name: string;
  last_name: string;
  phone: string;
  email: string;
  service_interest: string;
  service_interest_display: string;
  status: string;
  status_display: string;
  urgency_score: UrgencyScore;
  disposition: string;
  next_action: string;
  is_dnc: boolean;
  voice_consent: boolean;
  sms_consent: boolean;
  target_locations: string;
  call_attempts: number;
  created_at: string;
}

export interface BinnedLead extends LeadListItem {
  deleted_at: string | null;
  deleted_by_email: string | null;
}

export interface CallScriptObjection {
  trigger: string;
  response: string;
}
export interface CallScript {
  opening?: string;
  goals?: string[];
  questions?: string[];
  objections?: CallScriptObjection[];
  talking_points?: string[];
}

export interface CallLog {
  id: number;
  retell_call_id: string;
  provider: string;
  call_type: string;
  status: string;
  disposition: string;
  disposition_display: string;
  summary: string;
  transcript: string;
  recording_url: string;
  sentiment: string;
  duration_seconds: number | null;
  script?: CallScript;
  created_at: string;
  ended_at: string | null;
  analysis?: CallAnalysis | null;
}

export interface AgentPrompt {
  id: number;
  name: string;
  content: string;
  version: number;
  is_active: boolean;
  weight: number;
  char_count: number;
  created_at: string;
  updated_at: string;
}

export interface PromptReportRow {
  prompt_id: number;
  name: string;
  version: number | null;
  is_active: boolean;
  calls: number;
  booked: number;
  booking_rate: number;
  avg_ai_score: number | null;
  avg_objection_score: number | null;
  hallucination_rate: number;
}

export interface CallAnalysis {
  ai_score: number | null;
  hallucination_detected: boolean;
  objection_handling_score: number | null;
  improvement_suggestions: string;
}

export interface Appointment {
  id: number;
  lead: number;
  lead_name: string;
  lead_phone: string;
  event_type: string;
  event_type_display: string;
  start_time: string | null;
  timezone: string;
  status: string;
  notes: string;
  meet_link?: string;
  is_test?: boolean;
  created_at: string;
}

export interface Message {
  id: number;
  channel: string;
  kind: string;
  kind_display: string;
  destination: string;
  body: string;
  status: string;
  created_at: string;
}

export interface LeadDetail extends LeadListItem {
  message: string;
  lead_source: string;
  source_page: string;
  property_id: string;
  listing_url: string;
  property_type: string;
  budget_min: number | null;
  budget_max: number | null;
  timeline: string;
  financing_status: string;
  email_consent: boolean;
  callback_datetime: string | null;
  next_retry_at: string | null;
  timezone: string;
  call_script: CallScript;
  call_script_updated_at: string | null;
  updated_at: string;
  calls: CallLog[];
  appointments: Appointment[];
  messages: Message[];
}

export interface Metrics {
  total_leads: number;
  hot: number;
  warm: number;
  nurture: number;
  booked: number;
  contacted: number;
  calls_today: number;
  appointments_upcoming: number;
  conversion_pct: number;
  by_status: Record<string, number>;
  by_score: Record<string, number>;
}

export interface Paginated<T> {
  count: number;
  next: string | null;
  previous: string | null;
  results: T[];
}

// ── calendar (tasks, day-off, Google import, unified feed) ──

export interface Task {
  id: number;
  title: string;
  notes: string;
  start: string | null;
  end: string | null;
  all_day: boolean;
  is_done: boolean;
  color: string;
  created_at: string;
  updated_at: string;
}

export interface TimeOff {
  id: number;
  reason: string;
  start: string;
  end: string;
  all_day: boolean;
  created_at: string;
}

export type CalendarKind = "appointment" | "task" | "timeoff" | "google";

export interface CalendarItem {
  kind: CalendarKind;
  id: string;
  ref_id: number;
  title: string;
  subtitle?: string;
  start: string | null;
  end: string | null;
  all_day: boolean;
  status: string;
  color?: string;
  lead?: number | null;
  url?: string;
}

export interface CalendarFeed {
  start: string;
  end: string;
  timezone: string;
  items: CalendarItem[];
}

export interface GoogleStatus {
  configured: boolean;
  connected: boolean;
  email: string;
  sync_enabled: boolean;
  last_synced: string | null;
  last_error: string;
  event_count: number;
}

export interface AvailabilitySlots {
  timezone: string;
  event_type: string;
  slots: string[];
}
