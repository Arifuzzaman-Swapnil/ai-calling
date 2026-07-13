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
from dataclasses import asdict, dataclass, field, fields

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
    appointment_id: int | None = None
    script: dict = field(default_factory=dict)  # pre-call Q&A script injected into the agent
    summary: str = ""   # agent's end-of-call recap (from send_notification) → folded into CallLog
    ended: bool = False
    is_test: bool = False   # browser "Test your agent" — sandbox (no real Appointment/CallLog writes)
    pending_transfer: bool = False  # transfer_to_agent armed; transport redirects after the handoff line
    transferred: bool = False       # a live-agent handoff actually fired → disposition TRANSFERRED
    # ── Phase 1B: in-call scheduling / timezone state (JSON-safe; defaults keep old blobs loadable) ──
    tz_confirmed: bool = False       # caller's timezone confirmed out loud → the booking gate is satisfied
    confirmed_tz: str = ""           # caller's IANA zone (for reading the time back in their local time)
    excluded_weekdays: list = field(default_factory=list)  # Mon=0..Sun=6 the caller has ruled out
    earliest_date: str = ""          # ISO floor, e.g. "not until next week"
    time_of_day: str = ""            # 'morning' | 'afternoon' | 'evening' | ''
    prompt_id: int | None = None     # which AgentPrompt version drove this call (A/B outcome reporting)
    first_name: str = ""             # caller first name, for the deterministic name-on-reaction scrubber

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, raw: str) -> "Session":
        data = json.loads(raw)
        # JSON turns transcript tuples into lists — normalize back to tuples.
        data["transcript"] = [tuple(t) for t in data.get("transcript", [])]
        # Forward/backward-compat: ignore any unknown keys (e.g. a blob written by a different
        # deploy) so a rolling deploy can't crash session-load mid-call with an unexpected kwarg.
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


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
        _SESSIONS[call_sid] = s
    return s


def save(session: Session) -> None:
    """Persist a session. No-op for in-memory (object is shared); write-back for Redis."""
    if _USE_REDIS:
        _redis.set(_KEY.format(session.call_sid), session.to_json(), ex=settings.VOICE_SESSION_TTL)


def pop(call_sid: str) -> Session | None:
    if _USE_REDIS:
        key = _KEY.format(call_sid)
        raw = _redis.get(key)
        _redis.delete(key)
        return Session.from_json(raw) if raw else None
    return _SESSIONS.pop(call_sid, None)
