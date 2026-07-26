"""
Per-call conversation state for the voice agent.

Two interchangeable backends (Part P2):
- **Redis** (when settings.REDIS_URL is set & reachable): sessions are serialized to
  `voice:session:{call_sid}` with a TTL, so the relay is stateless and can run with
  multiple uvicorn workers / replicas behind a load balancer.
- **In-memory** dict (dev fallback, no Redis): single-process only.

Callers must `save(session)` after mutating it (no-op for the in-memory backend, a
write-back for Redis). `pop()` finalizes and removes it.
"""
import json
import logging
import time
from dataclasses import asdict, dataclass, field

from django.conf import settings

logger = logging.getLogger(__name__)


@dataclass
class Session:
    call_sid: str
    lead_id: int | None = None
    tenant_id: int | None = None
    phone: str = ""
    provider: str = ""   # twilio / telnyx / retell — set at setup; used to match the CallLog row
    messages: list = field(default_factory=list)   # OpenAI chat messages (system + turns)
    transcript: list = field(default_factory=list)  # [(role, text)] for CallLog
    transcript_ts: list = field(default_factory=list)  # seconds-since-start per transcript turn (aligned)
    started_at: float = 0.0  # epoch seconds at call setup — the base for per-turn timestamps
    appointment_id: int | None = None
    script: dict = field(default_factory=dict)  # pre-call Q&A script injected into the agent
    direction: str = "outbound"  # outbound (we dialed) / inbound (they called us) — drives the flow
    summary: str = ""   # agent's end-of-call recap (from send_notification) → folded into CallLog
    ended: bool = False
    is_test: bool = False   # browser "Test your agent" — sandbox (no real Appointment/CallLog writes)
    last_activity: float = 0.0  # epoch seconds — refreshed on every relay message, not just setup/final

    # ── scheduling preferences + confirmation gate (Part P1.2/P1.3) ──
    caller_timezone: str = ""            # IANA zone the caller explicitly stated this call
    caller_timezone_source: str = ""     # "stated" | "inferred" | "default" | "" (unresolved)
    excluded_weekdays: list = field(default_factory=list)   # ints 0-6 (Mon=0), e.g. "not Monday"
    excluded_dates: list = field(default_factory=list)      # ["YYYY-MM-DD", ...]
    preferred_weekdays: list = field(default_factory=list)  # ints 0-6
    preferred_period: str = ""           # "morning" | "afternoon" | "evening" | ""
    earliest_time: str = ""              # "HH:MM" 24h, business-tz local
    latest_time: str = ""                # "HH:MM" 24h, business-tz local
    candidate_slots: list = field(default_factory=list)     # ISO datetimes last offered
    slot_hold_id: int | None = None      # active SlotHold awaiting finalize_appointment

    # ── call-control + tool idempotency (Part P1.8/P1.9) ──
    # Set by end_call/transfer_call/mark_dnc; after the agent's next reply is spoken, the
    # relay sends ConversationRelay's {"type": "end", "handoffData": ...} and the carrier
    # hits <Connect action>'s URL, which turns this into <Hangup/> or <Dial> TwiML.
    # {"reason": "hangup"} or {"reason": "transfer", "to": "+1..."}.
    pending_end: dict = field(default_factory=dict)
    # Realtime (speech-to-speech) transfer flag. Text mode bridges via ConversationRelay's
    # <Connect action>/<Dial>; realtime has no such callback, so transfer_call also sets this
    # and voice/realtime.py defers the carrier redirect (tools.perform_transfer) until the
    # handoff line finishes playing. Harmless in text mode (the relay reads pending_end).
    pending_transfer: bool = False
    # tool_call_id -> serialized result already returned for it. A duplicate tool event
    # (model retry, replayed webhook) replays the cached result instead of re-executing,
    # so it can never double-book / double-text / double-DNC.
    executed_tool_calls: dict = field(default_factory=dict)

    # ── decision trace (Part P2.4) ──
    # Every tool execution: {"tool", "status", "code", "latency_ms", "ts"}. Appended by
    # run_tool, persisted onto CallLog.trace by save_call — support can see per-call what
    # ran, what failed, and how slow it was without reading raw server logs.
    tool_events: list = field(default_factory=list)
    # LLM-side metadata: {"model", "prompt_version", "turns", "llm_latency_ms_total",
    # "interruptions"} — prompt_version is a sha256 prefix of the rendered system prompt,
    # so a bad call can be tied to the exact prompt text that was live.
    llm_meta: dict = field(default_factory=dict)

    # Custom AI questions (Phase 4, P4-12/P4-13): the `internal_key`s already answered on
    # this call. Drives "ask one at a time, don't repeat" — the plan itself lives on
    # `script["questions"]`, snapshotted at dial time, so it survives a relay restart the
    # same way the rest of the script does.
    asked_question_keys: list = field(default_factory=list)
    # Closing check (P4-12): set once `end_call` has already been deferred to collect
    # outstanding REQUIRED questions. The second end_call always proceeds — an unbounded
    # "ask them first" loop would trap the caller, which P4-12 and P4-20 both forbid and
    # which is a worse failure than the missing answer it was trying to collect.
    end_call_deferred: bool = False

    # Coded nudge cap (Part P2.2 minimal slice): the prompt already says "one gentle
    # nudge, then grace" — this makes that a hard cap the model can't drift past instead
    # of a suggestion. Bumped by the note_hesitation tool; reset when the caller commits
    # to a time (finalize_appointment) or the topic changes (clear_scheduling_preference).
    hesitation_count: int = 0

    # Adaptive-delivery signal: bumped by note_confusion when the CALLER says they didn't
    # understand / to repeat / to slow down. Telnyx TTS speed is fixed, so once this crosses
    # the threshold the agent shifts to very short, simple, spelled-out replies (the real
    # "slow down"). Persists across turns so a second signal is remembered.
    confusion_count: int = 0
    delivery_simplified: bool = False   # guard so the [DELIVERY] directive is injected once

    # Multilingual: `language` is the ACTIVE spoken language (starts English); `likely_language` is
    # the guess from the caller's phone country (what the agent may proactively offer);
    # `pending_language` is set by the switch_language tool and drained by the relay, which then
    # sends ConversationRelay a {"type":"language",...} message to switch STT+TTS.
    language: str = "en"
    likely_language: str = "en"
    pending_language: str = ""
    lang_directive_for: str = "en"   # the language the [LANGUAGE] directive was last injected for

    # Multi-brain runtime (Phase 1.5) — which reasoning brain drives THIS call. Defaults to openai so
    # every existing/unspecified call runs exactly as before; only an explicit gemini selection routes
    # to the new brains layer. brain_model="" means the provider's configured default.
    brain_provider: str = "openai"
    brain_model: str = ""

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, raw: str) -> "Session":
        data = json.loads(raw)
        # JSON turns transcript tuples into lists — normalize back to tuples.
        data["transcript"] = [tuple(t) for t in data.get("transcript", [])]
        return cls(**data)


# ─────────────────────── backend selection ───────────────────────

_KEY = "voice:session:{}"
_redis = None
_USE_REDIS = False

if settings.REDIS_URL:
    try:
        import redis  # type: ignore

        _redis = redis.Redis.from_url(settings.REDIS_URL, decode_responses=True)
        _redis.ping()
        _USE_REDIS = True
        logger.info("Voice sessions backed by Redis")
    except Exception:
        logger.warning("REDIS_URL set but unreachable — falling back to in-memory sessions")

_SESSIONS: dict[str, Session] = {}


def get_or_create(call_sid: str, **kw) -> Session:
    if _USE_REDIS:
        raw = _redis.get(_KEY.format(call_sid))
        if raw:
            return Session.from_json(raw)
        s = Session(call_sid=call_sid, **kw)
        save(s)
        return s
    s = _SESSIONS.get(call_sid)
    if s is None:
        s = Session(call_sid=call_sid, **kw)
        s.last_activity = time.time()
        _SESSIONS[call_sid] = s
    return s


def save(session: Session) -> None:
    """Persist a session. No-op for in-memory (object is shared); write-back for Redis.
    Always stamps last_activity, so every save() call site — setup, each prompt (interim
    AND final), interrupt — doubles as the call's heartbeat for the stale-call sweep."""
    session.last_activity = time.time()
    if _USE_REDIS:
        _redis.set(_KEY.format(session.call_sid), session.to_json(), ex=settings.VOICE_SESSION_TTL)


def pop(call_sid: str) -> Session | None:
    if _USE_REDIS:
        key = _KEY.format(call_sid)
        raw = _redis.get(key)
        _redis.delete(key)
        return Session.from_json(raw) if raw else None
    return _SESSIONS.pop(call_sid, None)


def _session_summary(data: dict) -> dict:
    """Reduce a session's raw fields to what the stale-call sweep needs to identify it."""
    lead_id = data.get("lead_id")
    try:
        lead_id = int(lead_id) if lead_id else None
    except (TypeError, ValueError):
        lead_id = None
    provider, call_sid = data.get("provider") or "", data.get("call_sid") or ""
    return {
        # Matches CallLog.retell_call_id's "{provider}:{call_sid}" format exactly — but
        # ONLY when the provider's dial-time id and the relay-websocket id are the same
        # value. Telnyx exposes two different ids for one outbound call (the `v3:…` TeXML
        # CallSid the CallLog row is keyed by, vs. the UUID the websocket `setup` message
        # carries — see voice/recording.py's find_call_log for the same problem solved
        # the same way), so this key legitimately won't match for Telnyx outbound calls;
        # lead_id below is the fallback that works across both id systems.
        "exact_key": f"{provider}:{call_sid}" if provider and call_sid else "",
        "lead_id": lead_id,
        "last_activity": data.get("last_activity") or 0.0,
    }


def active_sessions() -> list[dict]:
    """Live (non-ended) relay sessions, summarized for the stale-call sweep: an exact call
    key (matches CallLog.retell_call_id when the two id systems align), a lead_id fallback
    (the reliable cross-provider join key — see _session_summary), and last_activity (epoch
    seconds, refreshed by every state.save() — i.e. every relay message, not just setup and
    the final transcript) so a call that's genuinely still in progress isn't misclassified
    as no-answer, and a session's protection doesn't outlive its own heartbeat."""
    out: list[dict] = []
    if _USE_REDIS:
        try:
            for key in _redis.scan_iter(match=_KEY.format("*")):
                raw = _redis.get(key)
                if not raw:
                    continue
                data = json.loads(raw)
                if data.get("ended"):
                    continue
                out.append(_session_summary(data))
        except Exception:
            logger.exception("active_sessions: redis scan failed")
        return out
    for s in _SESSIONS.values():
        if not s.ended:
            out.append(_session_summary(asdict(s)))
    return out
