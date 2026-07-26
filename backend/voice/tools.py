"""
OpenAI tool (function-calling) definitions + handlers for the voice agent.

These are the SAME four capabilities the Retell agent had — but here they run as
OpenAI tools and call our existing services directly (no HTTP self-call). Pure reuse
of crm.services.scheduling + booking/lead logic. All handlers are SYNC (the agent
runs them inside a threadpool from the async WS server).
"""
import json
import logging
import time as time_mod
from dataclasses import dataclass, field as dc_field
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone as djtz
from pydantic import BaseModel, ConfigDict, ValidationError

# Reuse the helpers + mappers already written for the REST function views.
from api.views import (
    _compose_start_iso,
    _day_slots,
    _event_type_for_lead,
    _fmt_time,
    _norm_time,
    _pretty_date,
    _split_name,
)
from crm.models import Lead
from crm.services import booking, scheduling
from crm.utils.validate import normalize_email, normalize_phone

logger = logging.getLogger(__name__)


# ─────────────────────────── structured tool contract (Part P1.8) ───────────────────────────
# Every handler returns a ToolResult, not a bare string, so the same contract works across
# voice modes (ConversationRelay text tools today, Retell function views, any future mode).
# `status` uses the four outcomes the spec defines; `code` is a stable machine-readable slug;
# `user_message` is the directive text the LLM phrases its reply from (unchanged in spirit
# from the old string returns); `data` is structured payload; `internal_details` never
# reaches the model — logs only.

STATUS_SUCCESS = "success"
STATUS_CONFLICT = "conflict"
STATUS_INVALID = "invalid_request"
STATUS_TEMPORARY = "temporary_failure"


@dataclass
class ToolResult:
    status: str
    code: str
    user_message: str
    data: dict = dc_field(default_factory=dict)
    internal_details: str = ""

    def to_llm_json(self) -> str:
        return json.dumps({
            "status": self.status, "code": self.code,
            "user_message": self.user_message, "data": self.data,
        })


def _success(code: str, msg: str, **data) -> ToolResult:
    return ToolResult(STATUS_SUCCESS, code, msg, data)


def _conflict(code: str, msg: str, **data) -> ToolResult:
    return ToolResult(STATUS_CONFLICT, code, msg, data)


def _invalid(code: str, msg: str, **data) -> ToolResult:
    return ToolResult(STATUS_INVALID, code, msg, data)


def _temporary(code: str, msg: str, internal: str = "", **data) -> ToolResult:
    return ToolResult(STATUS_TEMPORARY, code, msg, data, internal_details=internal)


# ─────────────────────────── tool schemas (OpenAI) ───────────────────────────

OPENAI_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "check_availability",
            "description": "Check whether a requested date/time is open, or list a day's open times. "
                           "Always call before claiming a time is free.",
            "parameters": {
                "type": "object",
                "properties": {
                    "date": {"type": "string", "description": "Date as YYYY-MM-DD."},
                    "time": {"type": "string", "description": "Time like '2:00 PM'. Omit to list the whole day."},
                },
                "required": ["date"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_scheduling_preferences",
            "description": "Record a scheduling constraint the caller just stated, so every future "
                           "availability check respects it. Call this the moment they say something "
                           "like 'not Monday', 'only afternoons', 'nothing before 2pm', or state their "
                           "own timezone/location. Only pass the field(s) they actually mentioned.",
            "parameters": {
                "type": "object",
                "properties": {
                    "exclude_weekday": {"type": "string", "description": "A weekday to AVOID, e.g. 'Monday'."},
                    "exclude_date": {"type": "string", "description": "A specific date to avoid, YYYY-MM-DD."},
                    "prefer_weekday": {"type": "string", "description": "A weekday the caller WANTS, e.g. 'Friday'."},
                    "preferred_period": {"type": "string", "description": "'morning', 'afternoon', or 'evening'."},
                    "earliest_time": {"type": "string", "description": "Nothing before this time, 24h HH:MM, business timezone."},
                    "latest_time": {"type": "string", "description": "Nothing after this time, 24h HH:MM, business timezone."},
                    "caller_timezone": {"type": "string", "description": "The caller's own IANA timezone if "
                                        "they stated where they are or what timezone they mean, e.g. "
                                        "'Asia/Dhaka', 'America/Los_Angeles'."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "switch_language",
            "description": "Switch the language you SPEAK on the call. Call this once the caller has "
                           "agreed to continue in another language (you offered it). Pass the language "
                           "as 'es' (Spanish), 'fr' (French), 'zh' (Chinese), or 'en' to go back to "
                           "English. After it succeeds, speak ONLY in that language for the rest of the "
                           "call. If it reports the language is unavailable, do NOT switch — offer a "
                           "callback from a team member who speaks it instead.",
            "parameters": {
                "type": "object",
                "properties": {
                    "language": {"type": "string", "description": "Language to switch to: es, fr, zh, or en (a code or the name)."},
                },
                "required": ["language"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_lead_details",
            "description": "Save a qualification detail the caller just volunteered onto their record. "
                           "Call this the MOMENT you learn something — what they want to do, where, "
                           "budget, timeline, property type, financing. One call can carry one field "
                           "or several; call it again as more comes up. Only pass the field(s) they "
                           "actually mentioned. Never interrogate — capture what surfaces naturally.",
            "parameters": {
                "type": "object",
                "properties": {
                    "service_interest": {"type": "string", "description": "What they want: buy, sell, rent, invest, mortgage, or foreclosure."},
                    "target_locations": {"type": "string", "description": "Area(s) of interest, e.g. 'Fresh Meadows, Queens'."},
                    "property_type": {"type": "string", "description": "Property type, e.g. 'single-family house', 'condo', '2-bed apartment'."},
                    "budget_min": {"type": "string", "description": "Bottom of their budget as a number or phrase, e.g. '500000' or '500k'."},
                    "budget_max": {"type": "string", "description": "Top of their budget, e.g. '750000' or '750k'."},
                    "timeline": {"type": "string", "description": "When they want to act, e.g. 'in 3 months', 'ASAP', 'just browsing'."},
                    "financing_status": {"type": "string", "description": "Financing / pre-approval status, e.g. 'pre-approved', 'paying cash', 'needs a lender'."},
                    "notes": {"type": "string", "description": "Any other useful detail with no field of its own — bedrooms/bathrooms, motivation, current situation (renting/owning), must-haves."},
                    "evidence": {"type": "string", "description": "REQUIRED. Quote what the caller actually said, as close to their words as you can. This is stored as the proof behind the saved detail — never paraphrase into something they did not say."},
                    "confirmed": {"type": "boolean", "description": "True ONLY if you read the value back and they explicitly agreed ('that's right', 'yes'). False if they merely mentioned it in passing. Default false."},
                },
                "required": ["evidence"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "clear_scheduling_preference",
            "description": "Remove a previously recorded scheduling constraint when the caller changes "
                           "their mind, e.g. 'actually Monday works now'.",
            "parameters": {
                "type": "object",
                "properties": {
                    "field": {"type": "string", "description": "Which preference to clear: "
                              "'excluded_weekdays', 'excluded_dates', 'preferred_weekdays', "
                              "'preferred_period', 'earliest_time', 'latest_time', or 'all'."},
                },
                "required": ["field"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "note_hesitation",
            "description": "Call this the moment the caller hesitates or is reluctant about "
                           "booking a time (e.g. 'let me think about it', 'I'm not sure'). Tracks "
                           "hesitation so you never give more than one gentle nudge before backing "
                           "off, per policy.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "hold_appointment_slot",
            "description": "Hold the chosen date/time — this does NOT book it yet. Call this after the "
                           "caller names ONE specific day and time. You MUST then read the full date and "
                           "time back and get an explicit yes before calling finalize_appointment.",
            "parameters": {
                "type": "object",
                "properties": {
                    "date": {"type": "string", "description": "Chosen date YYYY-MM-DD."},
                    "time": {"type": "string", "description": "Chosen time, e.g. '2:00 PM'."},
                },
                "required": ["date", "time"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "finalize_appointment",
            "description": "Actually book the held slot. Call this ONLY after reading the full date and "
                           "time back and the caller explicitly said yes. Confirm the customer's name and "
                           "email first, then pass them.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Customer's confirmed full name."},
                    "email": {"type": "string", "description": "Customer's confirmed email."},
                    "summary": {"type": "string", "description": "One line of what they want."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "reschedule_appointment",
            "description": "Move the caller's existing upcoming appointment to a new date/time "
                           "(returning callers). Ask their preferred new day + time first.",
            "parameters": {
                "type": "object",
                "properties": {
                    "date": {"type": "string", "description": "New date YYYY-MM-DD."},
                    "time": {"type": "string", "description": "New time, e.g. '2:00 PM'."},
                },
                "required": ["date", "time"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "send_notification",
            "description": "Save a summary/recap of the call for the team. Call once near the end.",
            "parameters": {
                "type": "object",
                "properties": {"summary": {"type": "string", "description": "Full recap of the conversation."}},
                "required": ["summary"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lookup_info",
            "description": "Look up approved facts about Jahid, his services, service area, contact "
                           "info, property search, or scheduling from the knowledge base. Call this "
                           "BEFORE answering any factual question; answer only from what it returns.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "The customer's question."}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lookup_current_info",
            "description": "Look up a CURRENT/external fact that is NOT about Jahid's business "
                           "(e.g. today's mortgage rates, current market news) — ONLY after "
                           "`lookup_info` returned nothing. Never guess these facts yourself.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "The external question."}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "mark_dnc",
            "description": "The caller asked not to be contacted again. Records do-not-contact "
                           "immediately (revokes all consents) and ends the call after your next "
                           "reply. Call this the moment they clearly ask to stop being contacted.",
            "parameters": {
                "type": "object",
                "properties": {"reason": {"type": "string", "description": "Their words, briefly, e.g. 'asked to stop calling'."}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "end_call",
            "description": "Hang up gracefully after your next reply. Call this once the conversation "
                           "is complete (after send_notification) or the caller says goodbye.",
            "parameters": {
                "type": "object",
                "properties": {"reason": {"type": "string", "description": "Why the call is ending, e.g. 'booked and confirmed'."}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "transfer_call",
            "description": "Connect the caller to a human team member NOW. Only when they explicitly "
                           "ask for a person or the situation clearly needs one. If it reports no "
                           "transfer number is configured, do NOT claim you transferred them — offer "
                           "a callback or an appointment instead.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "schedule_callback",
            "description": "The caller wants a call back at a specific later time instead of talking "
                           "now or booking. Records the callback so the team actually calls then.",
            "parameters": {
                "type": "object",
                "properties": {
                    "date": {"type": "string", "description": "Callback date YYYY-MM-DD."},
                    "time": {"type": "string", "description": "Callback time, e.g. '2:00 PM' (business timezone unless they said otherwise)."},
                },
                "required": ["date", "time"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cancel_appointment",
            "description": "Cancel the caller's next upcoming appointment (returning callers). "
                           "Confirm they really want to cancel before calling this.",
            "parameters": {
                "type": "object",
                "properties": {"reason": {"type": "string", "description": "Why they're cancelling, briefly."}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_human_followup",
            "description": "Ask a human team member to follow up when you can't fully help: repeated "
                           "misunderstanding, a complaint, negotiation, or anything needing human "
                           "judgment. Include everything the human needs so the caller never has to "
                           "repeat themselves.",
            "parameters": {
                "type": "object",
                "properties": {
                    "summary": {"type": "string", "description": "The brief: who they are, what they need, "
                                "qualification so far, objections, promised actions."},
                    "urgency": {"type": "string", "description": "'high', 'normal', or 'low'."},
                },
                "required": ["summary"],
            },
        },
    },

    # ───────────────── Phase 4 (P4-07): evidence-backed lead memory ─────────────────
    # Every one of these requires `evidence` — a verbatim quote of what the caller said.
    # That is not decoration: `intelligence.services.facts` refuses to mark a critical value
    # confirmed without it, and the stored quote is what lets a disputed fact be adjudicated
    # later instead of argued about.
    #
    # `confirmed` means "I read this back and they agreed", NOT "I am fairly sure". The
    # model gets this wrong if the description is vague, so each one spells it out.
    #
    # Two roadmap tool names are deliberately NOT added: `request_human_followup` and
    # `mark_do_not_contact` already exist as `create_human_followup` and `mark_dnc`. A second
    # name for an identical action makes the model pick inconsistently and forces every
    # downstream analytic to union the two — the capability is what the roadmap asks for.
    {
        "type": "function",
        "function": {
            "name": "update_lead_identity",
            "description": "Save or correct the caller's own identity details — name, email, phone, "
                           "address. Use this the moment they give or correct one. For email and "
                           "phone you MUST spell it back and hear them agree before setting "
                           "confirmed=true; an unconfirmed email means their booking confirmation "
                           "never arrives.",
            "parameters": {
                "type": "object",
                "properties": {
                    "field": {"type": "string", "description": "One of: first_name, last_name, full_name, email, phone, address."},
                    "value": {"type": "string", "description": "The value exactly as they gave it."},
                    "evidence": {"type": "string", "description": "REQUIRED. Verbatim quote of what they said."},
                    "confirmed": {"type": "boolean", "description": "True ONLY after you read it back and they agreed."},
                },
                "required": ["field", "value", "evidence"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "record_lead_fact",
            "description": "Record something you learned about the caller that has no more specific "
                           "tool. Prefer update_lead_details for standard qualification (budget, "
                           "timeline, location, property type) and the dedicated tools for "
                           "preferences, objections and commitments.",
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {"type": "string", "description": "One of: need, budget, location, timeline, financing, decision_maker, communication, other."},
                    "key": {"type": "string", "description": "Short snake_case name for the fact, e.g. 'household_size'."},
                    "value": {"type": "string", "description": "The value, in their words."},
                    "evidence": {"type": "string", "description": "REQUIRED. Verbatim quote of what they said."},
                    "confirmed": {"type": "boolean", "description": "True ONLY after you read it back and they agreed."},
                },
                "required": ["category", "key", "value", "evidence"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "confirm_lead_fact",
            "description": "Mark something we already had on file as confirmed, after you read it "
                           "back and the caller agreed it is still correct. Use this instead of "
                           "re-recording an unchanged value.",
            "parameters": {
                "type": "object",
                "properties": {
                    "key": {"type": "string", "description": "The fact key, e.g. 'timeline' or 'budget.max'."},
                    "evidence": {"type": "string", "description": "REQUIRED. Verbatim quote of them agreeing."},
                },
                "required": ["key", "evidence"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "correct_lead_fact",
            "description": "The caller says something we have on file is WRONG. Use this rather than "
                           "record_lead_fact — a correction is authoritative and replaces the old "
                           "value, while keeping the old one in their history.",
            "parameters": {
                "type": "object",
                "properties": {
                    "key": {"type": "string", "description": "The fact key being corrected, e.g. 'budget.max'."},
                    "value": {"type": "string", "description": "The corrected value, in their words."},
                    "evidence": {"type": "string", "description": "REQUIRED. Verbatim quote of the correction."},
                },
                "required": ["key", "value", "evidence"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "record_preference",
            "description": "Record how the caller prefers things done — best time to reach them, "
                           "preferred contact channel, viewing preferences, must-haves. Call it once "
                           "per distinct preference.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Short snake_case name, e.g. 'best_time' or 'preferred_channel'."},
                    "value": {"type": "string", "description": "The preference, in their words."},
                    "evidence": {"type": "string", "description": "REQUIRED. Verbatim quote of what they said."},
                    "confirmed": {"type": "boolean", "description": "True ONLY after you read it back and they agreed."},
                },
                "required": ["name", "value", "evidence"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "record_objection",
            "description": "The caller pushed back or raised a concern — price, timing, trust, "
                           "competition, needing to consult someone. Record it so we handle it "
                           "properly next time instead of walking into it again.",
            "parameters": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "description": "Short snake_case type, e.g. 'price', 'timing', 'spouse', 'trust'."},
                    "detail": {"type": "string", "description": "What they actually objected to, in their words."},
                    "evidence": {"type": "string", "description": "REQUIRED. Verbatim quote of the objection."},
                },
                "required": ["kind", "detail", "evidence"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "record_commitment",
            "description": "Someone promised to do something. Record BOTH directions: what the caller "
                           "said they would do, and anything YOU promised on our behalf. Getting the "
                           "direction wrong breaks the follow-up, so set `who` carefully.",
            "parameters": {
                "type": "object",
                "properties": {
                    "who": {"type": "string", "description": "'lead' if the caller promised it, 'business' if you did."},
                    "what": {"type": "string", "description": "The promise, specifically."},
                    "due": {"type": "string", "description": "When it is due, if stated, e.g. 'this afternoon', 'Friday'."},
                    "evidence": {"type": "string", "description": "REQUIRED. Verbatim quote of the promise."},
                },
                "required": ["who", "what", "evidence"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "record_followup_request",
            "description": "The caller asked something you could not fully answer, or asked to be "
                           "sent or told something later. Record it so nothing they asked for is "
                           "silently dropped.",
            "parameters": {
                "type": "object",
                "properties": {
                    "request": {"type": "string", "description": "What they asked for or asked about."},
                    "evidence": {"type": "string", "description": "REQUIRED. Verbatim quote of the request."},
                },
                "required": ["request", "evidence"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_next_best_action",
            "description": "Record what the team should do next with this lead, when the call makes "
                           "that clear. Call it at most once, near the end.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "Short imperative, e.g. 'send fee breakdown', 'call back Tuesday'."},
                    "reason": {"type": "string", "description": "Why — one sentence grounded in the call."},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "record_question_answer",
            "description": "Save the caller's answer to one of the questions in your call plan. "
                           "Call it as soon as they answer — one call per question. Use `key` "
                           "exactly as it appears in the plan.\n"
                           "If the answer needs a different format (an email, a phone number, a "
                           "date, an amount) and I reject it, I'll give you the exact sentence to "
                           "say — say that and try again.\n"
                           "Use `status` when there is no real answer: 'refused' if they'd rather "
                           "not say (I will never ask again), 'unknown' if they genuinely don't "
                           "know, 'skipped' if you already knew it.",
            "parameters": {
                "type": "object",
                "properties": {
                    "key": {"type": "string", "description": "The question's key from your call plan."},
                    "answer": {"type": "string", "description": "What they said, in their own words."},
                    "evidence": {"type": "string", "description": "REQUIRED. Verbatim quote of their answer."},
                    "confirmed": {"type": "boolean", "description": "True ONLY if you read the value back and they agreed."},
                    "status": {"type": "string", "description": "Leave empty for a normal answer. Otherwise: refused, unknown, skipped, not_asked."},
                    "spoken_question": {"type": "string", "description": "The exact wording YOU used, if you rephrased the planned question."},
                },
                "required": ["key", "evidence"],
            },
        },
    },
]


# ─────────────────────────── tool argument validation ───────────────────────────
# The LLM's function-calling JSON is untrusted input (it's model output, not a fixed
# contract) — a malformed field (wrong type, garbage nesting) must never reach a handler
# as a raw kwarg. Extra keys are ignored rather than rejected: a stray field the model
# adds shouldn't fail an otherwise-fine call.

class _ToolArgs(BaseModel):
    model_config = ConfigDict(extra="ignore")


class _CheckAvailabilityArgs(_ToolArgs):
    date: str = ""
    time: str = ""


class _UpdateSchedulingPreferencesArgs(_ToolArgs):
    exclude_weekday: str = ""
    exclude_date: str = ""
    prefer_weekday: str = ""
    preferred_period: str = ""
    earliest_time: str = ""
    latest_time: str = ""
    caller_timezone: str = ""


class _SwitchLanguageArgs(_ToolArgs):
    language: str = ""


class _UpdateLeadDetailsArgs(_ToolArgs):
    service_interest: str = ""   # buy / sell / rent / invest / mortgage / foreclosure / ...
    target_locations: str = ""
    property_type: str = ""
    budget_min: str = ""
    budget_max: str = ""
    timeline: str = ""
    financing_status: str = ""
    notes: str = ""              # freeform extras: beds/baths, motivation, situation, must-haves
    # Phase 4: every fact write carries its evidence. These MUST be declared here as well as
    # in the JSON schema — `model_config = extra="ignore"` means an undeclared field is
    # silently dropped by `model_validate` in run_tool, so the handler would receive an
    # empty `evidence` no matter what the model sent.
    evidence: str = ""
    confirmed: bool = False


class _ClearSchedulingPreferenceArgs(_ToolArgs):
    field: str = ""


class _HoldAppointmentSlotArgs(_ToolArgs):
    date: str = ""
    time: str = ""


class _FinalizeAppointmentArgs(_ToolArgs):
    name: str = ""
    email: str = ""
    summary: str = ""


class _RescheduleAppointmentArgs(_ToolArgs):
    date: str = ""
    time: str = ""


class _SendNotificationArgs(_ToolArgs):
    summary: str = ""


class _LookupInfoArgs(_ToolArgs):
    query: str = ""


class _LookupCurrentInfoArgs(_ToolArgs):
    query: str = ""


class _MarkDncArgs(_ToolArgs):
    reason: str = ""


class _EndCallArgs(_ToolArgs):
    reason: str = ""


class _TransferCallArgs(_ToolArgs):
    pass


class _ScheduleCallbackArgs(_ToolArgs):
    date: str = ""
    time: str = ""


class _CancelAppointmentArgs(_ToolArgs):
    reason: str = ""


class _NoteHesitationArgs(_ToolArgs):
    pass


class _CreateHumanFollowupArgs(_ToolArgs):
    summary: str = ""
    urgency: str = "normal"


# ── Phase 4 (P4-07) memory tools ──
# `evidence` is declared on every one of these. It is marked required in the JSON schema so
# the model supplies it, but kept defaulted here so a model that omits it still reaches the
# handler — which then stores the fact UNCONFIRMED rather than dropping it. Losing a fact
# because the model forgot a quote would be a worse failure than storing it unverified.

class _UpdateLeadIdentityArgs(_ToolArgs):
    field: str = ""
    value: str = ""
    evidence: str = ""
    confirmed: bool = False


class _RecordLeadFactArgs(_ToolArgs):
    category: str = "other"
    key: str = ""
    value: str = ""
    evidence: str = ""
    confirmed: bool = False


class _ConfirmLeadFactArgs(_ToolArgs):
    key: str = ""
    evidence: str = ""


class _CorrectLeadFactArgs(_ToolArgs):
    key: str = ""
    value: str = ""
    evidence: str = ""


class _RecordPreferenceArgs(_ToolArgs):
    name: str = ""
    value: str = ""
    evidence: str = ""
    confirmed: bool = False


class _RecordObjectionArgs(_ToolArgs):
    kind: str = ""
    detail: str = ""
    evidence: str = ""


class _RecordCommitmentArgs(_ToolArgs):
    who: str = "lead"
    what: str = ""
    due: str = ""
    evidence: str = ""


class _RecordFollowupRequestArgs(_ToolArgs):
    request: str = ""
    evidence: str = ""


class _SetNextBestActionArgs(_ToolArgs):
    action: str = ""
    reason: str = ""


class _RecordQuestionAnswerArgs(_ToolArgs):
    key: str = ""
    answer: str = ""
    evidence: str = ""
    confirmed: bool = False
    status: str = ""
    spoken_question: str = ""


_ARG_SCHEMAS = {
    "check_availability": _CheckAvailabilityArgs,
    "update_scheduling_preferences": _UpdateSchedulingPreferencesArgs,
    "update_lead_details": _UpdateLeadDetailsArgs,
    "switch_language": _SwitchLanguageArgs,
    "clear_scheduling_preference": _ClearSchedulingPreferenceArgs,
    "hold_appointment_slot": _HoldAppointmentSlotArgs,
    "finalize_appointment": _FinalizeAppointmentArgs,
    "reschedule_appointment": _RescheduleAppointmentArgs,
    "send_notification": _SendNotificationArgs,
    "lookup_info": _LookupInfoArgs,
    "lookup_current_info": _LookupCurrentInfoArgs,
    "mark_dnc": _MarkDncArgs,
    "end_call": _EndCallArgs,
    "transfer_call": _TransferCallArgs,
    "schedule_callback": _ScheduleCallbackArgs,
    "cancel_appointment": _CancelAppointmentArgs,
    "note_hesitation": _NoteHesitationArgs,
    "create_human_followup": _CreateHumanFollowupArgs,
    # Phase 4 (P4-07)
    "update_lead_identity": _UpdateLeadIdentityArgs,
    "record_lead_fact": _RecordLeadFactArgs,
    "confirm_lead_fact": _ConfirmLeadFactArgs,
    "correct_lead_fact": _CorrectLeadFactArgs,
    "record_preference": _RecordPreferenceArgs,
    "record_objection": _RecordObjectionArgs,
    "record_commitment": _RecordCommitmentArgs,
    "record_followup_request": _RecordFollowupRequestArgs,
    "set_next_best_action": _SetNextBestActionArgs,
    "record_question_answer": _RecordQuestionAnswerArgs,
}


# ─────────────────────────── lead resolution ───────────────────────────

def _session_tenant(session):
    from voice import tenancy

    return tenancy.resolve_tenant(getattr(session, "tenant_id", None))


def get_lead(session) -> Lead | None:
    """Resolve the session's lead by id, else by phone (create if needed), tenant-scoped."""
    tenant = _session_tenant(session)
    if session.lead_id:
        qs = Lead.objects.filter(id=session.lead_id)
        if tenant is not None:
            qs = qs.filter(tenant=tenant)
        lead = qs.first()
        if lead:
            return lead
    e164 = normalize_phone(session.phone) if session.phone else None
    if not e164:
        return None
    qs = Lead.objects.filter(phone=e164)
    if tenant is not None:
        qs = qs.filter(tenant=tenant)
    lead = qs.order_by("-created_at").first()
    if not lead:
        # Consent on creation (Part P2.8): calling us is NOT consent to be marketed to.
        # An unknown INBOUND caller gets a lead record so the call works and history is
        # kept, but with voice_consent=False — outbound dialing stays blocked until they
        # explicitly opt in. Only the browser "Test your agent" sandbox self-consents.
        is_test = getattr(session, "is_test", False)
        lead = Lead.objects.create(
            tenant=tenant, phone=e164,
            lead_source="test" if is_test else "manual",
            voice_consent=is_test,
        )
    session.lead_id = lead.id
    return lead


def maybe_honor_dnc(session, text) -> bool:
    """Code-level do-not-call safety net. If the caller clearly asks not to be contacted, suppress
    the lead immediately (is_dnc + revoked consent + a Consent audit row via revoke_all) so
    compliance NEVER depends on the model remembering to call the mark_dnc tool. Idempotent;
    returns whether a request was detected."""
    from crm.utils.consent import looks_like_dnc, revoke_all

    if not looks_like_dnc(text):
        return False
    lead = get_lead(session)
    if lead is None:
        return True
    if not lead.is_dnc:
        try:
            revoke_all(lead, source="voice-dnc",
                       note=f"Caller asked not to be contacted: {str(text).strip()[:160]!r}")
        except Exception:
            logger.exception("DNC suppression failed for lead %s", getattr(lead, "id", "?"))
            return True
    note = "Caller requested DO NOT CALL — lead suppressed and removed from outreach."
    session.summary = (f"{getattr(session, 'summary', '')} {note}").strip()[:5000]
    return True


import re as _re_confusion  # noqa: E402

_CONFUSION_RE = _re_confusion.compile(
    r"\b("
    r"(did\s?n[o']?t|do\s?n[o']?t|not) understand"
    r"|say that again|come again|repeat that|repeat again|(can|could) you repeat|please repeat"
    r"|once more|one more time|did\s?n[o']?t (catch|get) that|what did you say|what was that"
    r"|slow down|too fast|speak slower|slower please|bit slower"
    r"|can\s?n[o']?t hear|hard to hear|breaking up|bad connection|pardon"
    # caller feels UNHEARD / talked over — de-escalation should kick in (adaptive delivery)
    r"|can you (hear|listen to) me|are you (there|listening)|did you hear (me|that|what i)"
    r"|(you'?re|you are|your) not (hearing|understanding|getting|listening to) me"
    r"|not listening|are you even|stop (talking|interrupting)|let me (talk|finish|speak)"
    r")\b",
    _re_confusion.IGNORECASE,
)


def note_confusion(session, text) -> bool:
    """Adaptive-delivery signal (code-level, deterministic). If the CALLER signals they didn't
    understand / asks to repeat / asks to slow down, bump session.confusion_count. Telnyx TTS speed
    is fixed, so agent.respond() uses this count to switch the agent to shorter, simpler, spelled-out
    replies — the real "slow down". Returns whether a confusion cue was detected."""
    if not text or not _CONFUSION_RE.search(str(text)):
        return False
    try:
        session.confusion_count = getattr(session, "confusion_count", 0) + 1
    except Exception:
        pass
    return True


_SI_SYNONYMS = {
    "buy": "buying", "buyer": "buying", "purchase": "buying", "buying": "buying",
    "sell": "selling", "seller": "selling", "selling": "selling",
    "rent": "rental", "renter": "rental", "rental": "rental", "lease": "rental",
    "invest": "investor", "investor": "investor", "investment": "investor", "investing": "investor",
    "mortgage": "mortgage", "refinance": "mortgage", "foreclosure": "foreclosure", "career": "career",
}


def _parse_money(s):
    """Best-effort parse of a spoken budget ('500k', '$1.2M', '750,000') into an int; None if unclear."""
    if s in (None, ""):
        return None
    t = str(s).strip().lower().replace("$", "").replace(",", "").replace(" ", "")
    mult = 1
    if t.endswith("k"):
        mult, t = 1000, t[:-1]
    elif t.endswith("m"):
        mult, t = 1_000_000, t[:-1]
    try:
        return int(float(t) * mult)
    except (ValueError, TypeError):
        return None


def _switch_language(session, language="", **_):
    """Switch the call's spoken language. Sets session.pending_language; the relay drains it and
    sends ConversationRelay a {"type":"language"} message to change STT + TTS. Only languages with a
    real voice actually switch — an unsupported one tells the model to offer a human callback instead
    of speaking a language we can't voice."""
    from voice import languages as L

    lang = L.resolve_lang(language)
    if not lang or not L.is_known(lang):
        return _invalid("unknown_language",
                        "I'm not set up for that language — offer to continue in English or arrange a callback.")
    if not L.is_supported(lang):
        return _invalid("language_unsupported",
                        f"I can't speak {L.label_for(lang)} on the call. Do NOT switch — offer a callback "
                        f"from a {L.label_for(lang)}-speaking team member (use create_human_followup).")
    session.language = lang
    session.pending_language = lang
    return _success("switch_language", f"Switching to {L.label_for(lang)}.", language=lang)


#: update_lead_details argument → (LeadFact key, fact category). The Lead columns these used
#: to write directly are now kept in step by intelligence.services.facts._sync_lead_column,
#: so the dashboard and the legacy prompt blocks are unaffected — but the evidence,
#: confidence and correction history now survive, which they did not before.
_DETAIL_FACT_KEYS = {
    "service_interest": ("need.service_interest", "need"),
    "target_locations": ("location.target", "location"),
    "property_type": ("need.property_type", "need"),
    "budget_min": ("budget.min", "budget"),
    "budget_max": ("budget.max", "budget"),
    "timeline": ("timeline", "timeline"),
    "financing_status": ("financing", "financing"),
}


def _update_lead_details(session, service_interest="", target_locations="", property_type="",
                         budget_min="", budget_max="", timeline="", financing_status="",
                         notes="", evidence="", confirmed=False, **_):
    """Save qualification details the caller volunteered (merge — only what's provided,
    callable repeatedly as details emerge).

    Phase 4 (P4-01/P4-02/P4-05): this used to assign straight onto Lead columns with
    `save(update_fields=...)`, so a caller correcting their budget silently destroyed the
    previous value and nothing recorded who said it or whether they had confirmed it. Every
    field now goes through `intelligence.services.facts.record_fact`, which supersedes
    rather than overwrites, stores the caller's own words as evidence, and routes a
    disagreement with an already-confirmed value to the review queue instead of letting an
    unconfirmed mid-call aside win.

    A value the caller merely mentioned is stored UNCONFIRMED; `confirmed=True` requires the
    model to have read it back and heard agreement. Never raises out; a missing lead (unknown
    inbound caller) is folded into the call summary so nothing is lost.
    """
    from crm.models import ServiceInterest
    from intelligence.services import facts

    lead = get_lead(session)
    if lead is None:
        extras = " | ".join(x.strip() for x in
                            [service_interest, target_locations, property_type, timeline,
                             financing_status, notes] if x and x.strip())
        if extras:
            session.summary = (f"{getattr(session, 'summary', '')} Details: {extras}").strip()[:5000]
        return _success("update_lead_details", "Noted.", saved=False)

    valid_si = {c[0] for c in ServiceInterest.choices}
    si = (service_interest or "").strip().lower()
    si_norm = _SI_SYNONYMS.get(si, si if si in valid_si else "")

    values = {
        "service_interest": si_norm,
        "target_locations": (target_locations or "").strip()[:255],
        "property_type": (property_type or "").strip()[:120],
        "budget_min": _parse_money(budget_min),
        "budget_max": _parse_money(budget_max),
        "timeline": (timeline or "").strip()[:120],
        "financing_status": (financing_status or "").strip()[:120],
    }

    call_log = _session_call_log(session)
    evidence = (evidence or "").strip()
    saved, queued = [], []
    for arg, value in values.items():
        if value in (None, ""):
            continue
        fact_key, category = _DETAIL_FACT_KEYS[arg]
        try:
            _, outcome = facts.record_fact(
                lead=lead, fact_key=fact_key, value=value, category=category,
                source_call=call_log, evidence_text=evidence,
                # Volunteered-in-passing detail is genuinely middling confidence: the caller
                # said it, but nobody checked it back. Confirmed read-backs come in at 0.95.
                confidence=0.95 if confirmed else 0.7,
                explicitly_confirmed=bool(confirmed),
                tenant=getattr(lead, "tenant", None),
            )
        except Exception:
            logger.exception("fact write failed for %s on lead %s", fact_key, lead.pk)
            continue
        (queued if outcome == "review" else saved).append(arg)

    # Freeform detail with no fact key of its own stays on qualification_notes, which has
    # always been append-only.
    if (notes or "").strip():
        existing = (lead.qualification_notes or "").strip()
        lead.qualification_notes = (f"{existing}\n{notes.strip()}".strip() if existing
                                    else notes.strip())[:2000]
        lead.save(update_fields=["qualification_notes", "updated_at"])
        saved.append("notes")

    if queued:
        # The caller contradicted something already confirmed. Don't pretend it's saved and
        # don't argue — a human resolves it, and the agent moves on.
        return _success(
            "update_lead_details",
            "Thanks — I've made a note of that; someone on the team will double-check it "
            "against what we had on file.",
            saved=bool(saved), needs_review=queued,
        )
    return _success("update_lead_details", "Got it, noted.", saved=bool(saved))


def _session_call_log(session):
    """The CallLog this live session belongs to, so facts and answers cite their source call.

    Resolved the same two ways `postcall.save_call` resolves it, and for the same reason:
    **Telnyx exposes two different ids.** The REST dial keys the row `telnyx:{call_control_id}`
    (a `v3:…` id) while the ConversationRelay `setup` frame hands us an unrelated UUID, so an
    exact-id match alone misses every Telnyx outbound call. That miss is why answers on Telnyx
    silently returned `saved=False` — the tool reported success to the model and wrote nothing.

    Deliberately NOT fixed by rewriting the dial row's `retell_call_id` to the session id: the
    Telnyx hangup webhook (`api/views.py:469`) looks the row up by the call-control id, so
    renaming it would trade a lost answer for a lost hangup.

    Still best-effort — an inbound call with no lead has no row at all, and a fact without a
    call citation beats no fact.
    """
    try:
        from django.conf import settings

        from crm.models import CallLog

        prefix = getattr(session, "provider", "") or settings.VOICE.get("PROVIDER", "twilio")
        sid = getattr(session, "call_sid", "")
        if not (prefix and sid):
            return None
        exact = CallLog.objects.filter(retell_call_id=f"{prefix}:{sid}").first()
        if exact is not None:
            return exact
        lead_id = getattr(session, "lead_id", None)
        if not lead_id:
            return None
        # The dial-time row: most recent still-open one for this lead on this carrier.
        return (CallLog.objects.filter(lead_id=lead_id, provider=prefix)
                .exclude(status__in=["ended", "failed"])
                .order_by("-created_at").first())
    except Exception:
        logger.exception("call-log lookup failed for session %s",
                         getattr(session, "call_sid", "?"))
        return None


def ensure_session_call_log(session, lead, tenant=None, script=None):
    """Make sure this live session has a CallLog to hang answers and facts off (P4-12/P4-13).

    Outbound dials create the row up front; **inbound never did** — `postcall.save_call` wrote
    it at hangup. But `CallQuestionAnswer.call_log` is non-nullable, so for the whole duration
    of an inbound call there was nowhere to put an answer, and `_record_question_answer`
    short-circuited to `saved=False`. Every inbound answer was spoken, acknowledged, and lost.

    Creates nothing when a row already resolves, so an outbound call (either carrier) keeps its
    dial-time row, its usage record and its `call_type`.

    `status="ongoing"` matches the dial-time rows — see the matching `direction="inbound"`
    exclusion in `crm.services.scheduler`, without which the stale-call sweep would treat an
    orphaned inbound row as a missed outbound call and *dial the caller back*.
    """
    if getattr(session, "is_test", False) or lead is None:
        return None
    existing = _session_call_log(session)
    if existing is not None:
        return existing
    try:
        from django.conf import settings

        from crm.models import CallLog
        from utils.correlation import get_correlation_id

        prefix = getattr(session, "provider", "") or settings.VOICE.get("PROVIDER", "twilio")
        sid = getattr(session, "call_sid", "")
        if not (prefix and sid):
            return None
        direction = getattr(session, "direction", "") or "inbound"
        call_log, _created = CallLog.objects.get_or_create(
            retell_call_id=f"{prefix}:{sid}",
            defaults={
                "tenant": tenant if tenant is not None else getattr(lead, "tenant", None),
                "lead": lead,
                "provider": prefix,
                # P4-02/P4-17: the first code anywhere to write this column. It has four
                # readers, one of which (`notes._purpose`) branches on "inbound" and could
                # never reach that branch.
                "direction": direction,
                "call_type": "inbound" if direction == "inbound" else "qualify",
                "status": "ongoing",
                "script": dict(script or {}),
                "correlation_id": get_correlation_id() or "",
                "brain_provider": getattr(session, "brain_provider", "") or "",
                "brain_model": getattr(session, "brain_model", "") or "",
                "voice_runtime": getattr(session, "voice_runtime", "") or "carrier_text",
            },
        )
        return call_log
    except Exception:
        logger.exception("call-log creation failed for session %s",
                         getattr(session, "call_sid", "?"))
        return None


def _coerce_spoken_date(date: str, tenant) -> str:
    """If the model passed a spoken phrase ("next monday", "day after tomorrow") instead of an ISO
    date, resolve it to a concrete YYYY-MM-DD in the business timezone. Already-ISO or unresolvable
    input is returned unchanged (validate_date_string then handles it) — purely a safety net."""
    import re as _re

    d = (date or "").strip()
    if not d or _re.match(r"^\d{4}-\d{2}-\d{2}$", d):
        return date
    try:
        from crm.services.datetime_resolver import resolve_datetime

        resolved = resolve_datetime(d, tz=scheduling.business_timezone(tenant))
        return resolved.get("date") or date
    except Exception:
        return date


# ─────────────────────────── handlers ───────────────────────────

def _tz_event(lead):
    """(business timezone, event type). Spoken times are interpreted and booked in the
    BUSINESS timezone — the lead's own timezone is used only to also tell them their
    local equivalent (see _speak_when). Prevents a far-tz caller's '11 AM' from booking
    a middle-of-the-night appointment for the business."""
    tenant = getattr(lead, "tenant", None) if lead is not None else None
    return scheduling.business_timezone(tenant), _event_type_for_lead(lead)


def _speak_when(dt, tz: str, lead=None, session=None) -> str:
    """'Friday Jul 17 at 11:00 AM Eastern Time' + the caller's local equivalent when their
    timezone differs from the business timezone. Always a named zone ("Eastern Time"),
    never a bare offset or a DST-ambiguous abbreviation like "EST" (Part P1.1). The
    caller's own timezone prefers session.caller_timezone (explicitly stated this call,
    highest confidence) over the lead's on-file timezone (inferred from area code at
    intake, can be wrong) when both are available."""
    from crm.services.datetime_resolver import spoken_zone_name

    local = dt.astimezone(ZoneInfo(tz))
    out = (f"{local.strftime('%A %b %d at %I:%M %p').replace(' 0', ' ')} "
           f"{spoken_zone_name(tz, at=dt)}")
    caller_tz = (getattr(session, "caller_timezone", "") or "") if session is not None else ""
    lead_tz = caller_tz or ((getattr(lead, "timezone", "") or "") if lead is not None else "")
    if lead_tz and lead_tz != tz:
        try:
            theirs = dt.astimezone(ZoneInfo(lead_tz))
            out += (f" — that's {theirs.strftime('%I:%M %p').lstrip('0')} "
                    f"{theirs.strftime('%A')} in the caller's local time")
        except Exception:
            pass
    return out


def _preference_kwargs(session) -> dict:
    """The caller's currently-active scheduling constraints (Part P1.2), ready to splat
    into any scheduling.get_slots call so a stated exclusion/preference is never silently
    dropped on a later availability check within the same call."""
    return {
        "excluded_weekdays": list(getattr(session, "excluded_weekdays", []) or []),
        "excluded_dates": list(getattr(session, "excluded_dates", []) or []),
        "preferred_weekdays": list(getattr(session, "preferred_weekdays", []) or []),
        "preferred_period": getattr(session, "preferred_period", "") or None,
        "earliest_time": getattr(session, "earliest_time", "") or None,
        "latest_time": getattr(session, "latest_time", "") or None,
    }


def _check_availability(session, date="", time="", **_):
    """Ask-first, then 2-alternatives scheduling. We never dump a long list of slots:
    - a specific date+time → check exactly that; if taken, offer only the 2 nearest;
    - no time yet → tell the agent to ASK the caller's preferred day+time (2 as fallback)."""
    lead = get_lead(session)
    tenant = _session_tenant(session)
    tz, event_type = (_tz_event(lead) if lead
                      else (scheduling.business_timezone(tenant), _event_type_for_lead(None)))
    date = (date or "").strip()
    hm = _norm_time(time or "")
    now = djtz.now()
    prefs = _preference_kwargs(session)

    if date:
        from crm.services.datetime_resolver import validate_date_string

        date = _coerce_spoken_date(date, tenant)
        ok, reason = validate_date_string(date, tenant=tenant)
        if not ok:
            return _invalid("invalid_date",
                            f"That date doesn't look right ({reason}). Use the dated calendar above — "
                            f"never guess a date — and ask the caller to confirm which day they mean.")

    def _two_nearest(on_date=None):
        """The 2 closest openings — same day first if a date is given, else the soonest overall."""
        if on_date:
            day = _day_slots(event_type, tz, on_date, tenant=tenant)
            if day:
                return day[:2]
        return scheduling.get_slots(event_type, tz, now, now + timedelta(days=10), limit=2,
                                    tenant=tenant, **prefs)

    def _offer(slots):
        return " or ".join(_speak_when(s, tz, lead, session=session) for s in slots)

    # A specific date AND time was requested → check exactly that slot.
    if date and hm:
        requested = f"{date}T{hm}:00"
        if scheduling.is_free(event_type, requested, tz, tenant=tenant):
            aware = datetime.fromisoformat(requested).replace(tzinfo=ZoneInfo(tz))
            when = _speak_when(aware, tz, lead, session=session)
            return _success("slot_available",
                            f"{when} is AVAILABLE. Confirm it in one short sentence, then hold it.",
                            slot=f"{date}T{hm}:00", timezone=tz)
        alts = _two_nearest(date)
        if alts:
            return _conflict("slot_conflict",
                             f"{hm} on {_pretty_date(date)} is not available. Apologize briefly and "
                             f"offer ONLY these two closest times, then let them choose: {_offer(alts)}.",
                             alternatives=[s.isoformat() for s in alts])
        return _conflict("no_availability",
                         "That time isn't open and nothing is available soon. Offer to have the "
                         "team follow up.")

    # No specific time yet → ASK for their preferred day+time (never read a list). Give 2 only as a
    # fallback if they explicitly ask what's open.
    alts = _two_nearest(date or None)
    fallback = f" If they insist on options, offer only: {_offer(alts)}." if alts else ""
    if date:
        return _invalid("missing_time",
                        f"They named a day ({_pretty_date(date)}) but no time. Ask what time that "
                        f"day suits them.{fallback}")
    return _invalid("missing_datetime",
                    f"No day or time chosen yet. Ask the caller what day and time works best — do "
                    f"not read a list.{fallback}")


def _spoken(slots):
    return "; ".join(f"{s.strftime('%A %b %d')} at {_fmt_time(s)}" for s in slots) if slots \
        else "no open slots soon"


def _weekday_from_name(name: str) -> int | None:
    names = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    name = (name or "").strip().lower()
    return names.index(name) if name in names else None


def _update_scheduling_preferences(session, exclude_weekday="", exclude_date="",
                                   prefer_weekday="", preferred_period="", earliest_time="",
                                   latest_time="", caller_timezone="", **_):
    """Record a caller-stated scheduling constraint on the session (Part P1.2) — every
    subsequent check_availability/hold_appointment_slot call respects it until cleared."""
    noted = []
    if exclude_weekday:
        wd = _weekday_from_name(exclude_weekday)
        if wd is not None and wd not in session.excluded_weekdays:
            session.excluded_weekdays.append(wd)
            noted.append(f"no {exclude_weekday}")
    if exclude_date:
        if exclude_date not in session.excluded_dates:
            session.excluded_dates.append(exclude_date)
            noted.append(f"not {exclude_date}")
    if prefer_weekday:
        wd = _weekday_from_name(prefer_weekday)
        if wd is not None and wd not in session.preferred_weekdays:
            session.preferred_weekdays.append(wd)
            noted.append(f"prefer {prefer_weekday}")
    if preferred_period:
        session.preferred_period = preferred_period.strip().lower()
        noted.append(f"{session.preferred_period}s only")
    if earliest_time:
        session.earliest_time = _norm_time(earliest_time) or earliest_time
        noted.append(f"not before {session.earliest_time}")
    if latest_time:
        session.latest_time = _norm_time(latest_time) or latest_time
        noted.append(f"not after {session.latest_time}")
    if caller_timezone:
        from crm.services.datetime_resolver import is_valid_zone

        if is_valid_zone(caller_timezone):
            session.caller_timezone = caller_timezone
            session.caller_timezone_source = "stated"
            noted.append(f"caller timezone {caller_timezone}")
    if not noted:
        return _invalid("no_preference",
                        "No recognizable preference in that — ask the caller to clarify.")
    return _success("preferences_updated",
                    f"Noted: {', '.join(noted)}. Every availability check will now respect this.",
                    noted=noted)


def _clear_scheduling_preference(session, field="", **_):
    """Undo a previously recorded preference (Part P1.2) — e.g. the caller says 'actually
    Monday works now'. `field='all'` resets every preference on the session."""
    resettable = {
        "excluded_weekdays": [], "excluded_dates": [], "preferred_weekdays": [],
        "preferred_period": "", "earliest_time": "", "latest_time": "",
    }
    field = (field or "").strip().lower()
    if field == "all":
        for attr, default in resettable.items():
            setattr(session, attr, default)
        session.hesitation_count = 0  # topic reset — the nudge cap starts fresh too
        return _success("preferences_cleared", "Cleared all scheduling preferences.")
    if field not in resettable:
        return _invalid("unknown_field", f"Unknown preference '{field}' — nothing changed.")
    setattr(session, field, resettable[field])
    return _success("preference_cleared", f"Cleared: {field}.", field=field)


_NUDGE_CAP = 2  # "one gentle nudge, then grace" — the 2nd hesitation trips the hard stop


def _note_hesitation(session, **_):
    """Coded nudge cap (Part P2.2 minimal slice): the prompt already says one nudge then
    grace, but nothing stops a drifting model from nudging twice. This makes the second
    hesitation return an explicit stop-nudging directive instead of a suggestion."""
    session.hesitation_count = getattr(session, "hesitation_count", 0) + 1
    if session.hesitation_count >= _NUDGE_CAP:
        return _success(
            "nudge_cap_reached",
            "STOP proposing times or nudging further — you've already used your one gentle "
            "nudge. Back off gracefully: offer a callback at a better time, or "
            "create_human_followup, and let them go without pressure.",
            hesitation_count=session.hesitation_count,
        )
    return _success("hesitation_noted",
                    "Noted. You may give ONE soft, benefit-based nudge — if they hesitate "
                    "again, back off completely.",
                    hesitation_count=session.hesitation_count)


def _hold_appointment_slot(session, date="", time="", **_):
    """Soft-hold the caller's chosen slot — does NOT book it. The agent must read the full
    date/time back and get an explicit yes before calling finalize_appointment (Part P1.3);
    this tool's own return text says so, so the model can't skip straight to booking."""
    lead = get_lead(session)
    if not lead:
        return _invalid("no_lead", "I need the customer's phone number before holding a time.")
    tenant = _session_tenant(session)
    if date:
        from crm.services.datetime_resolver import validate_date_string

        date = _coerce_spoken_date(date, tenant)
        ok, reason = validate_date_string(date, tenant=tenant)
        if not ok:
            return _invalid("invalid_date",
                            f"That date doesn't look right ({reason}). Use the dated calendar above "
                            f"and confirm the exact date with the caller before holding it.")
    start = _compose_start_iso({"date": date, "time": time})
    if not start:
        return _invalid("missing_datetime", "I need both a date and a time to hold.")

    tz, event_type = _tz_event(lead)
    try:
        hold = booking.hold_appointment_slot(lead=lead, start=start, event_type=event_type, tz=tz)
    except scheduling.BookingError as exc:
        return _conflict(exc.code,
                         f"That time isn't available ({exc}). Offer another slot from "
                         f"check_availability.")
    except Exception as exc:
        logger.exception("voice hold failed")
        return _temporary("hold_failed", "Couldn't hold that slot. Try check_availability again.",
                          internal=str(exc))

    session.slot_hold_id = hold.id
    when = _speak_when(hold.start_time, tz, lead, session=session)
    return _success("slot_held",
                    f"HELD (not booked yet) for {when}. Repeat the FULL date and time back to the "
                    f"caller word for word and ask them to confirm — only call finalize_appointment "
                    f"after they explicitly say yes.",
                    hold_id=hold.id, start=hold.start_time.isoformat(), timezone=tz)


def _finalize_appointment(session, name="", email="", summary="", **_):
    """Convert the active hold into a real, confirmed Appointment (Part P1.3) — the ONLY
    way an Appointment is ever created from a live call. Fails cleanly (structured
    BookingError) if the hold expired, was already used, or lost the slot to a competing
    finalize — see crm.services.booking.finalize_appointment for the transactional guard."""
    lead = get_lead(session)
    hold_id = getattr(session, "slot_hold_id", None)
    if not lead or not hold_id:
        return _invalid("no_active_hold",
                        "There's no held time to finalize — call hold_appointment_slot first.")

    from crm.models import SlotHold, SlotHoldStatus

    hold = SlotHold.objects.filter(id=hold_id, lead=lead, status=SlotHoldStatus.ACTIVE).first()
    if not hold:
        return _invalid("no_active_hold",
                        "That hold isn't active anymore — call hold_appointment_slot again with "
                        "the time.")

    first = last = None
    if name:
        first, last = _split_name(name)
    is_test = getattr(session, "is_test", False)

    # Required-question policy (P4-20). Checked BEFORE booking, and only on real calls —
    # a sandbox test booking should not be gated on the tenant's qualification rules.
    #
    # `override=False` deliberately: there is no supervisor on a live call to authorise one.
    # The override exists for the dashboard.
    missing: list[dict] = []
    policy = "allow_missing"
    if not is_test:
        may_book, missing, policy = booking.check_required_questions(lead)
        if not may_book:
            # The hold is left ACTIVE on purpose — the caller keeps their slot while the
            # agent collects what's outstanding, so retrying is a normal continuation
            # rather than starting the booking over.
            names = ", ".join(m["title"] for m in missing[:3]) or "a few details"
            return _invalid(
                "required_questions_missing",
                f"Before I can confirm this, I still need: {names}. Ask for those now — "
                f"naturally, one at a time — save each with record_question_answer, then "
                f"call finalize_appointment again. Their time is still held.",
                missing=[m["key"] for m in missing],
            )

    try:
        appt = booking.finalize_appointment(
            hold, first_name=first, last_name=last,
            email=(normalize_email(email) if email else None),
            summary=(summary or None), is_test=is_test,
            # P4-18: links the booking back to the call it came out of, which is what lets
            # the rep's preparation brief cite the conversation.
            call_log=_session_call_log(session),
        )
    except scheduling.BookingError as exc:
        return _conflict(exc.code,
                         f"I couldn't finalize that ({exc}). Offer to check availability again.")
    except Exception as exc:
        logger.exception("voice finalize failed")
        return _temporary("booking_failed",
                          "The booking didn't go through. Offer to try another time.",
                          internal=str(exc))

    session.appointment_id = appt.id
    session.slot_hold_id = None
    session.hesitation_count = 0  # they committed — the nudge cap no longer applies
    from tenants import audit

    audit.log(
        "appointment.book", tenant=getattr(lead, "tenant", None),
        target_type="appointment", target_id=appt.id, lead_id=lead.id,
        is_test=is_test, via="voice_tool",
    )
    when = _speak_when(appt.start_time, hold.timezone, lead, session=session)
    if is_test:
        return _success("booked",
                        f"BOOKED for {when} (test appointment saved; no real text/email is sent in "
                        f"test mode).",
                        appointment_id=appt.id)
    from crm.tasks import notify_booking

    notify_booking(appt, kind="confirmation")
    message = (f"BOOKED for {when}. Tell the customer it's confirmed and they'll get a text "
               f"and email.")
    if missing and policy != "allow_missing":
        # book_and_notify / schedule_followup / assign_to_human all BOOK — they differ only
        # in what happens afterwards, which the prep brief and the rep notification carry.
        # The agent should not read the gap out to the customer; it just shouldn't claim
        # everything was captured.
        message += (" Some details are still outstanding — do NOT list them to the customer; "
                    "the team will pick them up.")
    return _success("booked", message, appointment_id=appt.id,
                    missing_required=[m["key"] for m in missing])


def _reschedule_appointment(session, date="", time="", **_):
    """Move the caller's next upcoming booked appointment (returning-caller flow)."""
    lead = get_lead(session)
    if not lead:
        return _invalid("no_lead",
                        "I couldn't find the caller's record. Ask for the phone number they "
                        "booked with.")
    appt = (lead.appointments.filter(status="booked", start_time__gte=djtz.now())
            .order_by("start_time").first())
    if not appt:
        return _invalid("no_upcoming_appointment",
                        "No upcoming appointment found for this caller. Offer to book a NEW one "
                        "instead (use check_availability + hold_appointment_slot + "
                        "finalize_appointment).")

    start = _compose_start_iso({"date": date, "time": time})
    if not start:
        return _invalid("missing_datetime", "I need the new date and time to reschedule.")

    tz = scheduling.business_timezone(getattr(appt, "tenant", None))
    try:
        scheduling.reschedule_booking(appt, start, tz)
    except scheduling.BookingError as exc:
        # Offer only the two closest alternatives (same policy as check_availability).
        now = djtz.now()
        alts = scheduling.get_slots(appt.event_type, tz, now, now + timedelta(days=10),
                                    limit=2, tenant=_session_tenant(session),
                                    **_preference_kwargs(session))
        if alts:
            offer = " or ".join(_speak_when(s, tz, lead, session=session) for s in alts)
            return _conflict(exc.code,
                             f"That new time isn't available. Apologize briefly and offer ONLY "
                             f"these two: {offer}.",
                             alternatives=[s.isoformat() for s in alts])
        return _conflict(exc.code,
                         "That time isn't available and nothing is open soon. Offer a team "
                         "follow-up.")

    session.appointment_id = appt.id
    from tenants import audit

    audit.log(
        "appointment.reschedule", tenant=getattr(appt, "tenant", None),
        target_type="appointment", target_id=appt.id, lead_id=lead.id, via="voice_tool",
    )
    if not getattr(session, "is_test", False):
        from crm.tasks import notify_booking

        notify_booking(appt, kind="confirmation", email_kind="reschedule_confirm")
    when = _speak_when(appt.start_time, tz, lead, session=session)
    return _success("rescheduled",
                    f"RESCHEDULED to {when}. Confirm it in one short sentence — they'll get an "
                    f"updated text and email.",
                    appointment_id=appt.id)


def _send_notification(session, summary="", **_):
    # Stash the agent's end-of-call recap on the session; postcall.save_call folds it into the
    # single CallLog for this call. (Previously each call created a NEW "notification" CallLog —
    # the agent calls this repeatedly per call, which spammed duplicate rows on the lead.)
    if summary:
        session.summary = str(summary)[:5000]
    return _success("noted", "Noted.")


def _lookup_info(session, query="", **_):
    from voice import rag

    ctx = rag.context_for(query or "", tenant=_session_tenant(session))
    if not ctx:
        return _success("not_found",
                        "No approved info found. Say you'll have Jahid or the team confirm the "
                        "details; do not guess.")
    return _success("found",
                    "Answer ONLY from the approved info below; do not add anything. If it doesn't "
                    "cover the question, offer to have the team confirm.\n\n" + ctx)


def _lookup_current_info(session, query="", **_):
    """Search-router stub (Part P2.1 minimal slice): for questions about the outside
    world, not the tenant's own business (lookup_info covers that). No provider is wired
    up yet — web_search.search() returns None until one is, and the honest answer below
    is what the agent gives instead of ever inventing a current fact."""
    from crm.services import web_search

    result = web_search.search(query or "")
    if result is None:
        return _success("no_live_access",
                        "You don't have live access to that information right now. Say so "
                        "honestly and offer to have Jahid's team follow up with an answer — "
                        "never guess at current facts.")
    return _success("found", "Answer ONLY from the result below; do not add anything "
                             "unverified.\n\n" + result)


# ─────────────────────────── operational tools (Part P1.9) ───────────────────────────

def _mark_dnc(session, reason="", **_):
    """The caller asked not to be contacted: revoke everything NOW (crm.utils.consent
    .revoke_all — flips is_dnc + all consents + writes Consent audit rows), then arm a
    graceful hangup after the agent's next (goodbye) reply."""
    lead = get_lead(session)
    if not lead:
        return _invalid("no_lead", "No caller record — acknowledge and end the call politely.")
    from crm.utils.consent import revoke_all
    from tenants import audit

    revoke_all(lead, source="voice-call", note=(reason or "asked during call")[:500])
    audit.log("lead.dnc", tenant=getattr(lead, "tenant", None),
              target_type="lead", target_id=lead.id, via="voice_tool", reason=reason[:200])
    session.pending_end = {"reason": "hangup"}
    return _success("dnc_recorded",
                    "Do-not-contact is recorded — they will not be contacted again. Acknowledge "
                    "briefly and politely; the call will end after your reply. Do not try to "
                    "continue the sales conversation.")


def _end_call(session, reason="", **_):
    """Arm a graceful hangup: the relay sends ConversationRelay's `end` message right after
    the agent's next reply is spoken (voice/relay_server.py), so the goodbye is still heard.

    P4-12 — "complete required questions before closing when reasonably possible": if the
    call plan still has REQUIRED questions outstanding, the first end_call is deferred and
    the agent is told to ask them. "Reasonably possible" is doing real work here:

      * it defers AT MOST ONCE — a second end_call always hangs up;
      * it never defers for an impatient caller (`hesitation_count`), or for optional
        questions.

    Trapping someone on the phone to complete a form is a worse outcome than the missing
    field, and P4-20 says so explicitly.
    """
    outstanding = _outstanding_required(session)
    impatient = getattr(session, "hesitation_count", 0) >= 1
    if outstanding and not impatient and not getattr(session, "end_call_deferred", False):
        session.end_call_deferred = True
        names = ", ".join(q.get("text") or q.get("key") for q in outstanding[:2])
        return _success(
            "end_deferred",
            f"Before you wrap up — we still need: {names}. Ask now, briefly and naturally. "
            f"If they'd rather not, or sound in a hurry, let it go and end the call.",
            outstanding=[q.get("key") for q in outstanding],
        )

    session.pending_end = {"reason": "hangup"}
    return _success("ending",
                    "The call will end after your next reply — say a brief, warm goodbye now.")


def _outstanding_required(session) -> list[dict]:
    """Required questions from this call's plan that have no answer yet. Never raises —
    a plan-shape problem must not stop a call ending."""
    try:
        from intelligence.services.selection import outstanding_required

        plan = (getattr(session, "script", None) or {}).get("question_plan") or {}
        return outstanding_required(
            plan, asked_keys=getattr(session, "asked_question_keys", None) or [])
    except Exception:
        logger.exception("outstanding-required check failed for session %s",
                         getattr(session, "call_sid", "?"))
        return []


def _transfer_call(session, **_):
    """Arm a live transfer to the tenant's human number. The actual bridging happens via
    <Connect action> + <Dial> TwiML after the relay ends the session — see /voice/action.
    If no number is configured the agent must NOT claim a transfer happened (spec P1.9:
    'never claims it transferred unless the backend confirms')."""
    from django.conf import settings as dj_settings

    from voice import tenancy

    tenant = _session_tenant(session)
    cfg = tenancy.config_for(tenant)
    number = ((cfg.transfer_number if cfg and cfg.transfer_number else "")
              or getattr(dj_settings, "TRANSFER_NUMBER_DEFAULT", ""))
    if not number:
        return _temporary("no_transfer_number",
                          "No one is available to transfer to right now — do NOT say you are "
                          "transferring them. Offer a callback or an appointment instead.")
    session.pending_end = {"reason": "transfer", "to": number}
    # Realtime bridges over the carrier REST API (tools.perform_transfer) instead of the
    # ConversationRelay <Connect action>; flag it so voice/realtime.py defers the redirect
    # until the handoff line has played. No-op for text mode (the relay reads pending_end).
    session.pending_transfer = True
    return _success("transfer_armed",
                    "Tell the caller you're connecting them to a team member now, briefly — the "
                    "transfer starts right after your reply.",
                    to=number)


def perform_transfer(session) -> bool:
    """Execute a REALTIME live-agent transfer by redirecting the in-progress carrier leg to the
    human number that `_transfer_call` armed on the session. Text mode bridges via
    ConversationRelay's <Connect action>/<Dial>; realtime has no such callback, so we push new
    Dial markup over the carrier REST API. Returns True on a successful redirect; fail-safe
    (logs + returns False) so a botched transfer never crashes the call teardown."""
    from xml.sax.saxutils import escape

    from django.conf import settings as dj_settings

    from voice import tenancy

    pend = getattr(session, "pending_end", None) or {}
    number = pend.get("to", "")
    call_sid = getattr(session, "call_sid", "")
    if not number or not call_sid:
        return False

    tenant = _session_tenant(session)
    provider = (getattr(session, "provider", "") or "").lower()
    dial_twiml = ('<?xml version="1.0" encoding="UTF-8"?>'
                  f'<Response><Dial>{escape(number)}</Dial></Response>')
    try:
        if provider == "telnyx":
            import requests

            api_key = tenancy.telnyx_creds(tenant)[0]
            account_sid = dj_settings.TELNYX.get("ACCOUNT_SID", "")
            if not (api_key and account_sid):
                logger.warning("perform_transfer: Telnyx creds missing for %s", call_sid)
                return False
            url = (f"https://api.telnyx.com/v2/texml/Accounts/{account_sid}"
                   f"/Calls/{call_sid}/Update.json")
            resp = requests.post(url, headers={"Authorization": f"Bearer {api_key}"},
                                 json={"Texml": dial_twiml}, timeout=10)
            return 200 <= resp.status_code < 300

        # default: Twilio — redirect the live leg with fresh <Dial> TwiML.
        account_sid, auth_token, _from = tenancy.twilio_creds(tenant)
        if not (account_sid and auth_token):
            logger.warning("perform_transfer: Twilio creds missing for %s", call_sid)
            return False
        from twilio.rest import Client

        Client(account_sid, auth_token).calls(call_sid).update(twiml=dial_twiml)
        return True
    except Exception:
        logger.exception("perform_transfer failed for %s", call_sid)
        return False


def _schedule_callback(session, date="", time="", **_):
    """Record a caller-requested callback time on the lead (Lead.callback_datetime already
    exists for exactly this). Interpreted in the business timezone; validated the same way
    as any other tool-provided date."""
    lead = get_lead(session)
    if not lead:
        return _invalid("no_lead", "I need the caller's phone number to schedule a callback.")
    tenant = _session_tenant(session)
    if date:
        from crm.services.datetime_resolver import validate_date_string

        date = _coerce_spoken_date(date, tenant)
        ok, reason = validate_date_string(date, tenant=tenant)
        if not ok:
            return _invalid("invalid_date",
                            f"That date doesn't look right ({reason}). Confirm the exact day with "
                            f"the caller using the dated calendar above.")
    start = _compose_start_iso({"date": date, "time": time})
    if not start:
        return _invalid("missing_datetime", "I need both a date and a time for the callback.")

    tz = scheduling.business_timezone(tenant)
    when_dt = datetime.fromisoformat(start).replace(tzinfo=ZoneInfo(tz))
    lead.callback_datetime = when_dt
    lead.status = "callback"
    lead.next_action = f"callback requested for {when_dt:%Y-%m-%d %H:%M} {tz}"
    lead.save(update_fields=["callback_datetime", "status", "next_action", "updated_at"])

    from tenants import audit

    audit.log("lead.callback", tenant=tenant, target_type="lead", target_id=lead.id,
              via="voice_tool", callback_at=when_dt.isoformat())
    when = _speak_when(when_dt, tz, lead, session=session)
    return _success("callback_scheduled",
                    f"Callback recorded for {when}. Confirm it back in one short sentence.",
                    callback_at=when_dt.isoformat())


def _cancel_appointment(session, reason="", **_):
    """Cancel the caller's next upcoming booked appointment (frees the slot for others)."""
    lead = get_lead(session)
    if not lead:
        return _invalid("no_lead",
                        "I couldn't find the caller's record. Ask for the phone number they "
                        "booked with.")
    appt = (lead.appointments.filter(status="booked", start_time__gte=djtz.now())
            .order_by("start_time").first())
    if not appt:
        return _invalid("no_upcoming_appointment",
                        "No upcoming appointment found to cancel. Ask what they'd like to do "
                        "instead.")

    tz = scheduling.business_timezone(getattr(appt, "tenant", None))
    when = _speak_when(appt.start_time, tz, lead, session=session)
    scheduling.cancel_booking(appt)
    if getattr(session, "appointment_id", None) == appt.id:
        session.appointment_id = None

    from tenants import audit

    audit.log("appointment.cancel", tenant=getattr(appt, "tenant", None),
              target_type="appointment", target_id=appt.id, lead_id=lead.id,
              via="voice_tool", reason=(reason or "")[:200])
    return _success("cancelled",
                    f"CANCELLED the appointment that was set for {when}. Confirm the cancellation "
                    f"in one short sentence, and offer to rebook whenever they're ready.",
                    appointment_id=appt.id)


def _create_human_followup(session, summary="", urgency="normal", **_):
    """File the salesperson brief as a tenant-scoped Task so a human actually follows up and
    the caller never has to repeat the conversation (spec P1.9 / feeds P2.3 handoff)."""
    lead = get_lead(session)
    if not lead:
        return _invalid("no_lead", "No caller record to attach the follow-up to.")
    if not (summary or "").strip():
        return _invalid("missing_summary",
                        "Include the brief: who they are, what they need, and what was promised.")

    from crm.models import Task

    tenant = _session_tenant(session)
    urgency = (urgency or "normal").strip().lower()
    if urgency not in ("high", "normal", "low"):
        urgency = "normal"
    task = Task.objects.create(
        tenant=tenant,
        user=getattr(tenant, "owner", None),
        title=f"[{urgency.upper()}] Follow up: {lead.full_name or lead.phone}",
        notes=(f"Requested during a voice call.\n\nLead: {lead.full_name or '(no name)'} "
               f"({lead.phone})\n\n{summary}")[:4000],
    )
    lead.next_action = "human follow-up requested"
    lead.save(update_fields=["next_action", "updated_at"])

    from tenants import audit

    audit.log("lead.human_followup", tenant=tenant, target_type="task", target_id=task.id,
              lead_id=lead.id, via="voice_tool", urgency=urgency)
    return _success("followup_created",
                    "A team member will follow up — tell the caller that plainly (who and roughly "
                    "when, if you know) and thank them.",
                    task_id=task.id)


# ─────────────────── Phase 4 (P4-07): evidence-backed memory tools ───────────────────
# All nine share one shape: resolve the lead, hand off to intelligence.services.facts, and
# translate the outcome into something the model can say. None of them writes a Lead column
# directly — facts.record_fact owns that, and owns the supersede/audit/timeline side effects.
#
# `outcome == "review"` is the interesting branch: the caller has contradicted something
# already confirmed, so NOTHING was written and a human has been queued. The agent must not
# argue and must not claim it saved the value.

_REVIEW_MESSAGE = ("Thanks — I've noted that. It differs from what we had on file, so someone "
                   "on the team will double-check it. Don't argue the point; move on.")


def _fact_lead(session):
    """Lead + tenant for a memory write, or None when the caller is unidentified."""
    lead = get_lead(session)
    return (lead, getattr(lead, "tenant", None)) if lead is not None else (None, None)


def _no_lead(code: str):
    return _invalid(code, "I don't have their record yet — get their name and number first.")


def _record(session, *, fact_key, value, category, evidence, confirmed=False,
            confidence=None, code="fact_recorded", ok_message="Noted."):
    """Shared body for the record-style tools."""
    from intelligence.services import facts

    lead, tenant = _fact_lead(session)
    if lead is None:
        return _no_lead("no_lead")
    if not (evidence or "").strip():
        # Not a hard failure: storing the fact unconfirmed beats losing it. facts.record_fact
        # independently refuses to confirm a critical value without evidence.
        logger.info("%s called without evidence for lead %s", code, lead.pk)
        confirmed = False
    try:
        _, outcome = facts.record_fact(
            lead=lead, tenant=tenant, fact_key=fact_key, value=value, category=category,
            source_call=_session_call_log(session), evidence_text=evidence,
            confidence=confidence if confidence is not None else (0.95 if confirmed else 0.7),
            explicitly_confirmed=bool(confirmed),
        )
    except facts.FactWriteError as exc:
        logger.warning("%s rejected for lead %s: %s", code, lead.pk, exc)
        return _invalid("fact_rejected", "I couldn't save that — just carry on with the call.")
    if outcome == "review":
        return _success(code, _REVIEW_MESSAGE, saved=False, needs_review=True)
    return _success(code, ok_message, saved=True, outcome=outcome)


_IDENTITY_FIELDS = {"first_name", "last_name", "full_name", "email", "phone", "address"}


def _update_lead_identity(session, field="", value="", evidence="", confirmed=False, **_):
    """Save or correct an identity detail (P4-07).

    Email and phone are normalised before storage so "BOB at Example dot com" and
    "bob@example.com" are one value rather than a manufactured conflict.
    """
    from intelligence.models import FactCategory, make_fact_key

    key = (field or "").strip().lower()
    if key not in _IDENTITY_FIELDS:
        return _invalid("unknown_identity_field",
                        "I can only update their name, email, phone or address.")
    value = (value or "").strip()
    if not value:
        return _invalid("missing_value", "I didn't catch the value — ask them to repeat it.")

    if key == "email":
        value = normalize_email(value)
    elif key == "phone":
        value = normalize_phone(value) or value

    return _record(
        session, fact_key=make_fact_key(FactCategory.IDENTITY, key), value=value,
        category=FactCategory.IDENTITY, evidence=evidence, confirmed=confirmed,
        code="identity_updated",
        ok_message=("Saved. If you haven't already read it back to them, do that now."
                    if not confirmed else "Saved and confirmed."),
    )


def _record_lead_fact(session, category="other", key="", value="", evidence="",
                      confirmed=False, **_):
    """Record a fact with no more specific tool (P4-07)."""
    from intelligence.models import FactCategory, make_fact_key

    valid = {c[0] for c in FactCategory.choices}
    category = (category or "").strip().lower()
    category = category if category in valid else FactCategory.OTHER
    key = (key or "").strip().lower()
    if not key or not (value or "").strip():
        return _invalid("missing_fact", "I need both what it is and what they said.")
    try:
        fact_key = make_fact_key(category, key)
    except ValueError:
        fact_key = make_fact_key(FactCategory.OTHER, key)
    return _record(session, fact_key=fact_key, value=value, category=category,
                   evidence=evidence, confirmed=confirmed, code="fact_recorded")


def _confirm_lead_fact(session, key="", evidence="", **_):
    """Mark an existing fact confirmed after a read-back (P4-07)."""
    from intelligence.models import FactStatus, LeadFact
    from intelligence.services import facts

    lead, _tenant = _fact_lead(session)
    if lead is None:
        return _no_lead("no_lead")
    key = (key or "").strip().lower()
    fact = LeadFact.objects.filter(lead=lead, fact_key=key, status=FactStatus.ACTIVE).first()
    if fact is None:
        return _invalid("fact_not_found",
                        "We don't have that on file yet — record it instead of confirming it.")
    try:
        facts.confirm_fact(fact=fact, evidence_text=evidence,
                           source_call=_session_call_log(session))
    except facts.FactWriteError as exc:
        logger.info("confirm_lead_fact refused for lead %s: %s", lead.pk, exc)
        return _invalid("fact_not_confirmable",
                        "I can't confirm that one — record what they just said instead.")
    return _success("fact_confirmed", "Confirmed.", saved=True)


def _correct_lead_fact(session, key="", value="", evidence="", **_):
    """An explicit caller correction (P4-07).

    Routed through `facts.correct_fact`, which treats a correction as authoritative — it
    supersedes even a previously confirmed value rather than going to the review queue,
    because the caller is the authority on their own details.
    """
    from intelligence.services import facts

    lead, tenant = _fact_lead(session)
    if lead is None:
        return _no_lead("no_lead")
    key = (key or "").strip().lower()
    value = (value or "").strip()
    if not key or not value:
        return _invalid("missing_correction", "I need to know which detail and the new value.")
    if key.endswith(".email"):
        value = normalize_email(value)
    elif key.endswith(".phone"):
        value = normalize_phone(value) or value
    try:
        facts.correct_fact(lead=lead, tenant=tenant, fact_key=key, value=value,
                           evidence_text=evidence, source_call=_session_call_log(session))
    except facts.FactWriteError as exc:
        logger.warning("correct_lead_fact failed for lead %s: %s", lead.pk, exc)
        return _invalid("fact_rejected", "I couldn't update that — carry on with the call.")
    return _success("fact_corrected",
                    "Updated. Read the corrected value back so they know it's right.",
                    saved=True)


def _record_preference(session, name="", value="", evidence="", confirmed=False, **_):
    from intelligence.models import FactCategory, make_fact_key

    name = (name or "").strip().lower()
    if not name or not (value or "").strip():
        return _invalid("missing_preference", "I need to know which preference and what they said.")
    return _record(session, fact_key=make_fact_key(FactCategory.PREFERENCE, name),
                   value=value, category=FactCategory.PREFERENCE, evidence=evidence,
                   confirmed=confirmed, code="preference_recorded")


def _record_objection(session, kind="", detail="", evidence="", **_):
    from intelligence.models import FactCategory, make_fact_key

    kind = (kind or "").strip().lower() or "general"
    if not (detail or "").strip():
        return _invalid("missing_objection", "I need to know what they actually objected to.")
    return _record(
        session, fact_key=make_fact_key(FactCategory.OBJECTION, kind), value=detail,
        category=FactCategory.OBJECTION, evidence=evidence,
        # An objection is a report of what was said, not a claim about the world, so it is
        # recorded confirmed — the caller definitionally said it.
        confirmed=True, code="objection_recorded",
        ok_message="Noted. Acknowledge it directly before moving on — don't brush past it.",
    )


def _record_commitment(session, who="lead", what="", due="", evidence="", **_):
    from intelligence.models import FactCategory, make_fact_key

    who = "business" if str(who).strip().lower().startswith("bus") else "lead"
    if not (what or "").strip():
        return _invalid("missing_commitment", "I need to know what was promised.")
    value = f"{what.strip()}{f' (by {due.strip()})' if (due or '').strip() else ''}"
    return _record(
        session, fact_key=make_fact_key(FactCategory.COMMITMENT, f"{who}_{_slugify(what)}"),
        value=value, category=FactCategory.COMMITMENT, evidence=evidence, confirmed=True,
        code="commitment_recorded",
        ok_message=("Noted as OUR promise — say plainly when we'll do it."
                    if who == "business" else "Noted as their commitment."),
    )


def _record_followup_request(session, request="", evidence="", **_):
    from intelligence.models import FactCategory, make_fact_key

    if not (request or "").strip():
        return _invalid("missing_request", "I need to know what they asked for.")
    return _record(
        session, fact_key=make_fact_key(FactCategory.FOLLOW_UP, _slugify(request)),
        value=request, category=FactCategory.FOLLOW_UP, evidence=evidence, confirmed=True,
        code="followup_recorded",
        ok_message="Noted. Tell them someone will come back to them on it.",
    )


def _set_next_best_action(session, action="", reason="", **_):
    """Record the recommended next step on the lead's latest-interaction snapshot (P4-07).

    Writes only the snapshot, never `Lead.next_action` — that column belongs to the
    rule-based scorer in crm.services.lead_score, and two writers disagreeing about the next
    step is worse than one imperfect writer.
    """
    from intelligence.models import LeadLatestInteraction

    lead, tenant = _fact_lead(session)
    if lead is None:
        return _no_lead("no_lead")
    action = (action or "").strip()
    if not action:
        return _invalid("missing_action", "I need to know what the team should do next.")
    try:
        snap, _ = LeadLatestInteraction.objects.get_or_create(
            lead=lead, defaults={"tenant": tenant})
        snap.next_best_action = action[:120]
        snap.next_best_action_reason = (reason or "")[:2000]
        snap.next_best_action_confidence = 0.8
        snap.save(update_fields=["next_best_action", "next_best_action_reason",
                                 "next_best_action_confidence", "updated_at"])
    except Exception:
        logger.exception("set_next_best_action failed for lead %s", lead.pk)
        return _temporary("nba_failed", "Noted.", internal="snapshot write failed")
    return _success("next_action_set", "Noted for the team.", saved=True)


def _slugify(text: str) -> str:
    """A stable snake_case discriminator so repeated distinct items don't supersede each other."""
    return "_".join(str(text or "").lower().split())[:40] or "item"


# ─────────────── Phase 4 (P4-13): custom-question answer capture ───────────────

#: Stop rephrasing after this many rejected attempts at one question and move on. Three
#: failures means the wording or the speech pipeline is the problem, and P4-20's "never trap
#: a caller" outranks completing an optional field.
_MAX_ANSWER_ATTEMPTS = 3

#: Validation codes that mean "they gave PART of it" rather than "that was unusable".
#: Only these earn a follow-up that acknowledges what was said; the rest get a plain re-ask.
_INCOMPLETE_CODES = frozenset({"too_short", "address_too_short"})


def _record_question_answer(session, key="", answer="", evidence="", confirmed=False,
                            status="", spoken_question="", **_):
    """Save the caller's answer to a planned question (P4-13).

    Resolution is by `internal_key` against the plan snapshotted on this call, not by primary
    key: the model sees keys in its prompt, and an id it invented must not reach the database.
    A key that isn't in the plan is refused rather than guessed at.
    """
    from intelligence.questions import AIQuestion, AnswerStatus, QuestionSet
    from intelligence.services import answers as answer_service

    lead, tenant = _fact_lead(session)
    if lead is None:
        return _no_lead("no_lead")

    key = (key or "").strip().lower()
    if not key:
        return _invalid("missing_question_key",
                        "Ask the question from your plan and use its key when you save it.")

    # `script["questions"]` is the legacy free-text list from voice/script.py; the structured
    # Phase 4 plan lives under its own key so the two can coexist.
    plan = (getattr(session, "script", None) or {}).get("question_plan") or {}
    planned = {q.get("key"): q for q in (plan.get("to_ask") or [])}
    if key not in planned:
        return _invalid("unknown_question",
                        "That isn't one of the questions in your plan — stick to the plan.")

    question = (AIQuestion.objects.filter(tenant=tenant, internal_key=key).first()
                if tenant is not None else None)
    if question is None:
        logger.warning("record_question_answer: no question %r for tenant %s", key, tenant)
        return _invalid("unknown_question", "I couldn't find that question — carry on.")

    call_log = _session_call_log(session)
    if call_log is None:
        # Without a CallLog there is nothing to attach the answer to. Fold it into the summary
        # so the content survives even though the structured row cannot be written.
        session.summary = (f"{getattr(session, 'summary', '')} "
                           f"{key}: {answer}").strip()[:5000]
        return _success("answer_noted", "Noted.", saved=False)

    question_set = None
    set_id = plan.get("question_set_id")
    if set_id:
        question_set = QuestionSet.objects.filter(id=set_id, tenant=tenant).first()

    status = (status or "").strip().lower()
    if status and status not in AnswerStatus.values:
        status = ""

    try:
        result = answer_service.record_answer(
            question=question, call_log=call_log, lead=lead, tenant=tenant,
            raw_answer=answer, status=status, evidence_text=evidence,
            confidence=0.95 if confirmed else 0.75,
            explicitly_confirmed=bool(confirmed),
            spoken_question=spoken_question, question_set=question_set,
        )
    except Exception:
        logger.exception("record_question_answer failed for %s on lead %s", key, lead.pk)
        return _temporary("answer_failed", "Noted — carry on.", internal="answer write failed")

    if not result.ok:
        # A validation failure is a conversational turn, not an error: hand the model the
        # exact sentence to say. After the attempt cap, tell it to stop and move on.
        if result.attempt >= _MAX_ANSWER_ATTEMPTS:
            return _success(
                "answer_abandoned",
                "Don't ask again — say something like \"no problem, we can sort that out "
                "later\" and move on to the next thing.",
                saved=False, key=key, attempts=result.attempt,
            )

        message = result.message
        if result.code in _INCOMPLETE_CODES and (answer or "").strip():
            # P4-12 "ask follow-ups for incomplete answers" — a half-answer is not a failed
            # answer. Acknowledge what they DID give and ask only for the missing part;
            # re-asking the whole question makes the caller feel unheard.
            #
            # Distinguished by validation CODE, not status: a too-short answer means they
            # gave part of it, while "not a number" means the answer was unusable. Only the
            # first deserves a follow-up rather than a re-ask.
            message = (f"They partly answered — you have \"{answer.strip()}\". Acknowledge "
                       f"that, then ask ONLY for the missing part. {message}")

        # P4-12 "rephrase when the caller does not understand": on a repeat attempt, hand
        # over a genuinely different wording from the question's spoken variations.
        variation = _variation_for(planned[key], result.attempt)
        if variation:
            message += f" Try asking it a different way: \"{variation}\""
        return _invalid("answer_invalid", message, key=key, attempts=result.attempt)

    _mark_asked(session, key)
    return _success("answer_recorded", result.message or "Got it.",
                    saved=True, key=key, status=result.status,
                    needs_readback=result.needs_readback)


def _variation_for(planned_question: dict, attempt: int) -> str:
    """The alternative wording to offer on a repeat attempt (P4-12).

    `attempt` is 1-based (the first rejection is attempt 1), so attempt 1 gets the first
    variation. Returns "" when the question has none — the agent then just rephrases in its
    own words, which is the pre-Phase-4 behaviour.
    """
    variations = (planned_question or {}).get("variations") or []
    if not variations or attempt < 1:
        return ""
    return str(variations[(attempt - 1) % len(variations)])


def _mark_asked(session, key: str) -> None:
    """Track which planned questions are done, so the agent doesn't re-ask within a call."""
    asked = list(getattr(session, "asked_question_keys", None) or [])
    if key not in asked:
        asked.append(key)
        session.asked_question_keys = asked


_HANDLERS = {
    "check_availability": _check_availability,
    "update_scheduling_preferences": _update_scheduling_preferences,
    "update_lead_details": _update_lead_details,
    "switch_language": _switch_language,
    "clear_scheduling_preference": _clear_scheduling_preference,
    "hold_appointment_slot": _hold_appointment_slot,
    "finalize_appointment": _finalize_appointment,
    "reschedule_appointment": _reschedule_appointment,
    "send_notification": _send_notification,
    "lookup_info": _lookup_info,
    "lookup_current_info": _lookup_current_info,
    "mark_dnc": _mark_dnc,
    "end_call": _end_call,
    "transfer_call": _transfer_call,
    "schedule_callback": _schedule_callback,
    "cancel_appointment": _cancel_appointment,
    "note_hesitation": _note_hesitation,
    "create_human_followup": _create_human_followup,
    # Phase 4 (P4-07)
    "update_lead_identity": _update_lead_identity,
    "record_lead_fact": _record_lead_fact,
    "confirm_lead_fact": _confirm_lead_fact,
    "correct_lead_fact": _correct_lead_fact,
    "record_preference": _record_preference,
    "record_objection": _record_objection,
    "record_commitment": _record_commitment,
    "record_followup_request": _record_followup_request,
    "set_next_best_action": _set_next_best_action,
    # Phase 4 (P4-13)
    "record_question_answer": _record_question_answer,
}


# ─────────────────────────── tool profiles (P4-07 / pre-builds P5-02) ───────────────────────────
# Phase 4 takes the advertised tool count from 18 to 27, and a long tool list measurably
# degrades a model's tool SELECTION accuracy — it starts reaching for plausible-looking
# neighbours. Profiles let a call advertise only the subset it actually needs.
#
# "full" is the default and contains everything, so nothing changes for existing callers
# today. The machinery is what matters: P5-02 requires the prompt to mention only tools that
# are actually registered for the active provider and mode, and this is where that gate
# lives once conversation stages (P5-04) can say which profile a stage is in.

_MEMORY_TOOLS = frozenset({
    "update_lead_identity", "record_lead_fact", "confirm_lead_fact", "correct_lead_fact",
    "record_preference", "record_objection", "record_commitment",
    "record_followup_request", "set_next_best_action", "record_question_answer",
})

_SCHEDULING_TOOLS = frozenset({
    "check_availability", "update_scheduling_preferences", "clear_scheduling_preference",
    "hold_appointment_slot", "finalize_appointment", "reschedule_appointment",
    "cancel_appointment", "schedule_callback",
})

#: Always available, whatever the profile — safety, compliance and call control are never
#: something a stage gets to opt out of.
_CORE_TOOLS = frozenset({
    "lookup_info", "lookup_current_info", "send_notification", "mark_dnc", "end_call",
    "transfer_call", "note_hesitation", "create_human_followup", "switch_language",
    "update_lead_details",
})

TOOL_PROFILES = {
    "full": None,  # None = every registered tool
    "discovery": _CORE_TOOLS | _MEMORY_TOOLS,
    "scheduling": _CORE_TOOLS | _SCHEDULING_TOOLS,
}


def tools_for(profile: str = "full") -> list:
    """The OpenAI tool list for a profile. Unknown profiles fall back to the full set —
    a typo must never silently strip the agent's ability to book or hang up."""
    allowed = TOOL_PROFILES.get(profile, None) if profile in TOOL_PROFILES else None
    if allowed is None:
        return OPENAI_TOOLS
    return [t for t in OPENAI_TOOLS if t["function"]["name"] in allowed]


def run_tool(session, name: str, args: dict, tool_call_id: str = "") -> str:
    """Dispatch a tool call. Returns the structured JSON contract ({status, code,
    user_message, data}) as a string for the LLM's tool message; internal_details is
    logged, never sent to the model.

    Idempotent per tool_call_id: a duplicate tool event (model retry, replayed message)
    replays the exact result already returned for that id instead of re-executing the
    handler — so a repeated finalize/mark_dnc/send can never double its side effect."""
    executed = getattr(session, "executed_tool_calls", None)
    if tool_call_id and executed is not None and tool_call_id in executed:
        logger.info("tool %s duplicate call_id %s — replaying cached result", name, tool_call_id)
        return executed[tool_call_id]

    def _remember(payload: str) -> str:
        if tool_call_id and executed is not None:
            executed[tool_call_id] = payload
        return payload

    handler = _HANDLERS.get(name)
    if not handler:
        return _remember(_invalid("unknown_tool", f"Unknown tool {name}.").to_llm_json())

    schema = _ARG_SCHEMAS.get(name)
    validated_args = {}
    if schema is not None:
        try:
            validated_args = schema.model_validate(args or {}).model_dump()
        except ValidationError as exc:
            logger.warning("tool %s received malformed arguments (raw=%r): %s", name, args, exc)
            return _remember(_invalid(
                "malformed_arguments",
                "I didn't quite catch that — could you repeat the day and time?",
            ).to_llm_json())

    started = time_mod.monotonic()
    try:
        result = handler(session, **validated_args)
        if isinstance(result, str):  # safety net for any not-yet-converted handler
            result = _success(f"{name}_result", result)
    except scheduling.BookingError as exc:
        logger.info("tool %s booking error: %s", name, exc)
        result = _conflict(exc.code, f"That time isn't available ({exc}). Offer another time.")
    except (ConnectionError, TimeoutError) as exc:
        logger.warning("tool %s network error: %s", name, exc)
        result = _temporary("network_error",
                            "I'm having trouble reaching our system right now — let me try that "
                            "again in a moment.", internal=str(exc))
    except Exception as exc:
        logger.exception("tool %s failed", name)
        result = _temporary("internal_error",
                            "Something went wrong with that step; let me try again.",
                            internal=str(exc))

    latency_ms = int((time_mod.monotonic() - started) * 1000)
    logger.info("tool %s -> %s/%s in %dms (call_id=%s)%s",
                name, result.status, result.code, latency_ms, tool_call_id or "-",
                f" internal: {result.internal_details}" if result.internal_details else "")
    # Decision trace (Part P2.4): persisted onto CallLog.trace by postcall.save_call.
    events = getattr(session, "tool_events", None)
    if events is not None:
        events.append({"tool": name, "status": result.status, "code": result.code,
                       "latency_ms": latency_ms, "ts": time_mod.time()})
    return _remember(result.to_llm_json())
