"""
Answer validation and normalisation (roadmap P4-14).

One function matters: `validate(question, raw)` → `Validated(ok, value, normalised, code,
message, needs_readback)`. Everything else here is a per-type validator behind it.

Two design rules, both load-bearing:

1. **The `message` is spoken to a caller, not logged.** So it never says "invalid input" — it
   says what to do next, in a sentence the agent can deliver. A validation failure is a
   conversational turn, not an error page.

2. **Normalisation is separate from the raw value.** `raw_answer` keeps what the caller
   actually said ("five hundred k", "next tuesday"); `normalised_answer` is the machine form
   ("500000", "2026-07-28"). Comparing raw text is how "500k" and "$500,000" become a
   fabricated conflict.

Reuses the parsers that already exist rather than growing new ones:
`crm.utils.validate.normalize_phone/normalize_email`, `voice.tools._parse_money`, and
`crm.services.datetime_resolver` for spoken dates.
"""
import logging
import re
from dataclasses import dataclass

from crm.utils.validate import normalize_email, normalize_phone
from intelligence.questions import READBACK_TYPES, AnswerType

logger = logging.getLogger(__name__)


@dataclass
class Validated:
    ok: bool
    #: The cleaned value as the caller meant it (kept for `raw_answer` display).
    value: str = ""
    #: Machine-comparable form (kept for `normalised_answer`).
    normalised: str = ""
    code: str = ""
    #: Spoken directly to the caller on failure — phrase it as a next step, never as an error.
    message: str = ""
    needs_readback: bool = False


_YES = {"yes", "y", "yeah", "yep", "yup", "sure", "correct", "right", "true", "ok", "okay",
        "affirmative", "of course", "definitely", "please", "please do", "i do", "i am"}
_NO = {"no", "n", "nope", "nah", "negative", "false", "not really", "i don't", "i do not",
       "no thanks", "no thank you"}

#: Multi-word confirmations people actually say on the phone. Matched as whole phrases
#: rather than by suffix, because suffix matching on "right" turns "that's NOT right" into a
#: yes — the single worst error this function can make, since it is used to confirm emails,
#: phone numbers and appointment times.
_YES_PHRASES = ("that's right", "thats right", "that is right", "that's correct",
                "thats correct", "that is correct", "that's it", "thats it",
                "you got it", "sounds good", "go ahead", "yes please", "spot on",
                "exactly right", "perfect")
_NO_PHRASES = ("that's not right", "thats not right", "that is not right",
               "that's wrong", "thats wrong", "not correct", "not right",
               "that's not it", "thats not it")

#: Phrases that mean "I don't know" rather than an answer. Recognising these is what lets
#: UNKNOWN be stored distinctly from a blank — see AnswerStatus.
#: Matched as SUBSTRINGS, so they are written without a leading pronoun: "I honestly don't
#: know" and "we don't know yet" must both land, and pinning "i don't know" would miss both.
_DONT_KNOW = {"don't know", "dont know", "not sure", "no idea", "unsure", "dunno",
              "hard to say", "haven't decided", "havent decided", "no clue",
              "couldn't say", "couldnt say"}

#: Phrases that mean "I'd rather not say" — REFUSED, which must stop us re-asking.
_REFUSAL = {"prefer not to say", "rather not say", "i'd rather not", "id rather not",
            "none of your business", "not telling", "skip that", "next question",
            "pass", "no comment", "i'd rather not say", "id rather not say"}


def classify_non_answer(raw: str) -> str:
    """"unknown" | "refused" | "" — detected before validation, because "I'd rather not say"
    is a legitimate outcome to record, not a value that failed to parse."""
    text = " ".join((raw or "").strip().lower().split())
    if not text:
        return ""
    if text in _DONT_KNOW or any(p in text for p in _DONT_KNOW):
        return "unknown"
    if text in _REFUSAL or any(p in text for p in _REFUSAL):
        return "refused"
    return ""


def validate(question, raw: str, *, tenant=None) -> Validated:
    """Validate one spoken answer against its question's configured type."""
    text = (raw or "").strip()
    rules = question.validation_rules or {}

    if not text:
        return Validated(False, code="empty",
                         message="I didn't catch that — could you say it once more?")

    handler = _HANDLERS.get(question.answer_type, _short_text)
    result = handler(question, text, rules, tenant)

    if result.ok:
        result.needs_readback = question.answer_type in READBACK_TYPES
        # Length bounds apply to whatever the type produced, so they are checked once here
        # rather than repeated inside every text-ish validator.
        bound = _check_length(result.value, rules)
        if bound is not None:
            return bound
    return result


def _check_length(value: str, rules: dict) -> Validated | None:
    min_len, max_len = rules.get("min_length"), rules.get("max_length")
    if isinstance(min_len, int) and len(value) < min_len:
        return Validated(False, code="too_short",
                         message="Could you give me a little more detail on that?")
    if isinstance(max_len, int) and len(value) > max_len:
        # Truncating silently would store something the caller did not say.
        return Validated(False, code="too_long",
                         message="Could you give me the short version of that?")
    return None


# ─────────────────────────── per-type validators ───────────────────────────

def _short_text(_q, text, _rules, _tenant) -> Validated:
    return Validated(True, value=text, normalised=" ".join(text.lower().split()))


def _long_text(_q, text, _rules, _tenant) -> Validated:
    return Validated(True, value=text, normalised=" ".join(text.lower().split())[:500])


def _yes_no(_q, text, _rules, _tenant) -> Validated:
    """Resolve a spoken confirmation.

    Order matters: NEGATIVE phrases are checked before positive ones so "that's not right"
    cannot be swallowed by the "right" in it. Anything still ambiguous returns a failure and
    the agent asks again — recording the opposite of what someone said is far worse than
    spending one more turn.
    """
    norm = " ".join(text.lower().split()).rstrip(".!?")

    if any(phrase in norm for phrase in _NO_PHRASES):
        return Validated(True, value=text, normalised="no")
    if any(phrase in norm for phrase in _YES_PHRASES):
        return Validated(True, value=text, normalised="yes")

    if norm in _NO or any(norm.startswith(n + " ") for n in _NO):
        return Validated(True, value=text, normalised="no")
    if norm in _YES or any(norm.startswith(y + " ") for y in _YES):
        return Validated(True, value=text, normalised="yes")

    return Validated(False, code="not_yes_no",
                     message="Sorry — is that a yes or a no?")


def _options(question) -> list[dict]:
    out = []
    for opt in question.answer_options or []:
        if isinstance(opt, dict):
            value = str(opt.get("value") or opt.get("label") or "").strip()
            label = str(opt.get("label") or value).strip()
        else:
            value = label = str(opt).strip()
        if value:
            out.append({"value": value, "label": label})
    return out


def _match_option(text: str, options: list[dict]) -> dict | None:
    """Match a spoken answer to an option. Exact first, then containment both ways —
    a caller answering "the two bedroom one" should match the "2 bedroom" option."""
    norm = " ".join(text.lower().split()).strip(".!?")
    for opt in options:
        if norm in (opt["value"].lower(), opt["label"].lower()):
            return opt
    for opt in options:
        label = opt["label"].lower()
        if label and (label in norm or norm in label):
            return opt
    return None


def _single_choice(question, text, _rules, _tenant) -> Validated:
    options = _options(question)
    if not options:
        return _short_text(question, text, _rules, _tenant)
    match = _match_option(text, options)
    if match is None:
        spoken = ", ".join(o["label"] for o in options[:6])
        return Validated(False, code="no_option_match",
                         message=f"Let me give you the options — {spoken}. Which of those fits best?")
    return Validated(True, value=match["label"], normalised=match["value"])


def _multi_choice(question, text, _rules, _tenant) -> Validated:
    options = _options(question)
    if not options:
        return _short_text(question, text, _rules, _tenant)
    parts = [p.strip() for p in re.split(r",| and | plus |/", text) if p.strip()]
    matched, seen = [], set()
    for part in parts:
        opt = _match_option(part, options)
        if opt and opt["value"] not in seen:
            seen.add(opt["value"])
            matched.append(opt)
    if not matched:
        spoken = ", ".join(o["label"] for o in options[:6])
        return Validated(False, code="no_option_match",
                         message=f"The options are {spoken}. Which ones apply?")
    return Validated(True, value=", ".join(o["label"] for o in matched),
                     normalised=",".join(o["value"] for o in matched))


def _number(_q, text, rules, _tenant) -> Validated:
    cleaned = text.lower().replace(",", "")
    match = re.search(r"-?\d+(?:\.\d+)?", cleaned)
    if match is None:
        spoken = _spoken_number(cleaned)
        if spoken is None:
            return Validated(False, code="not_a_number",
                             message="Sorry — could you give me that as a number?")
        number = float(spoken)
    else:
        number = float(match.group())
    bound = _check_range(number, rules)
    if bound is not None:
        return bound
    normalised = str(int(number)) if number == int(number) else str(number)
    return Validated(True, value=text, normalised=normalised)


_SPOKEN_NUMBERS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "a couple": 2, "a few": 3, "several": 3, "a dozen": 12,
}


def _spoken_number(text: str):
    for word, value in _SPOKEN_NUMBERS.items():
        if word in text:
            return value
    return None


def _check_range(number: float, rules: dict) -> Validated | None:
    low, high = rules.get("min"), rules.get("max")
    if isinstance(low, (int, float)) and number < low:
        return Validated(False, code="below_min",
                         message=f"That's a little low — it should be at least {low}. What would you say?")
    if isinstance(high, (int, float)) and number > high:
        return Validated(False, code="above_max",
                         message=f"That's above the maximum of {high}. Could you check that figure?")
    return None


def _currency(_q, text, rules, _tenant) -> Validated:
    from voice.tools import _parse_money  # the same spoken-money parser the agent uses

    parsed = _parse_money(text)
    if parsed is None:
        # Callers hedge — "about 500k", "around $750,000 or so", "maybe 1.2M". `_parse_money`
        # wants a bare amount, so pull the money-shaped token out of the sentence first
        # rather than rejecting an answer that plainly contains a figure.
        match = re.search(r"\$?\s*\d[\d,.]*\s*[kKmM]?\b", text)
        if match:
            parsed = _parse_money(match.group().strip())
    if parsed is None:
        return Validated(False, code="not_currency",
                         message="Sorry — roughly what figure did you have in mind?")
    bound = _check_range(parsed, rules)
    if bound is not None:
        return bound
    return Validated(True, value=text, normalised=str(parsed))


def _date(_q, text, _rules, tenant) -> Validated:
    resolved = _resolve_datetime(text, tenant)
    if not resolved or not resolved.get("date"):
        return Validated(False, code="not_a_date",
                         message="I didn't catch the date — what day works?")
    return Validated(True, value=text, normalised=resolved["date"])


def _time(_q, text, _rules, tenant) -> Validated:
    from api.views import _norm_time

    try:
        normalised = _norm_time(text)
    except Exception:
        normalised = ""
    if not normalised:
        resolved = _resolve_datetime(text, tenant)
        normalised = (resolved or {}).get("time") or ""
    if not normalised:
        return Validated(False, code="not_a_time",
                         message="What time would suit — morning or afternoon?")
    return Validated(True, value=text, normalised=normalised)


def _datetime(_q, text, _rules, tenant) -> Validated:
    resolved = _resolve_datetime(text, tenant)
    date, time = (resolved or {}).get("date"), (resolved or {}).get("time")
    if not date:
        return Validated(False, code="not_a_datetime",
                         message="Which day and roughly what time were you thinking?")
    return Validated(True, value=text, normalised=f"{date}T{time}" if time else date)


def _resolve_datetime(text: str, tenant) -> dict | None:
    """Spoken phrase → {date, time}. Reuses the resolver the booking flow already trusts."""
    try:
        from crm.services import scheduling
        from crm.services.datetime_resolver import resolve_datetime

        return resolve_datetime(text, tz=scheduling.business_timezone(tenant))
    except Exception:
        logger.debug("datetime resolution failed for %r", text, exc_info=True)
        return None


def _phone(_q, text, _rules, _tenant) -> Validated:
    # Spoken digits arrive spaced or hyphenated ("two one two, five five five…").
    candidate = re.sub(r"[^\d+]", "", text.replace("plus", "+"))
    e164 = normalize_phone(candidate or text)
    if not e164:
        return Validated(False, code="not_a_phone",
                         message="Let me make sure I have that right — could you read the number back slowly?")
    return Validated(True, value=text, normalised=e164)


_EMAIL_SPOKEN = ((" at ", "@"), (" dot ", "."), (" underscore ", "_"), (" dash ", "-"),
                 (" hyphen ", "-"), (" plus ", "+"))


def _email(_q, text, _rules, _tenant) -> Validated:
    spoken = f" {text.lower()} "
    for phrase, symbol in _EMAIL_SPOKEN:
        spoken = spoken.replace(phrase, symbol)
    candidate = normalize_email(spoken.replace(" ", ""))
    if "@" not in candidate or "." not in candidate.split("@")[-1]:
        return Validated(False, code="not_an_email",
                         message="I want to get that exactly right — could you spell the email out for me?")
    return Validated(True, value=text, normalised=candidate)


def _address(_q, text, rules, _tenant) -> Validated:
    # No postal validation: addresses are wildly format-dependent and rejecting a real one a
    # caller just spoke is worse than storing it for a human to tidy. Only guard against a
    # fragment so short it is obviously a mis-hear.
    if len(text) < (rules.get("min_length") or 5):
        return Validated(False, code="address_too_short",
                         message="Could you give me the full address, including the street?")
    return Validated(True, value=text, normalised=" ".join(text.lower().split()))


def _rating(_q, text, rules, _tenant) -> Validated:
    scale = rules.get("scale") or rules.get("max") or 5
    result = _number(_q, text, {"min": rules.get("min", 1), "max": scale}, _tenant)
    if not result.ok:
        if result.code in ("below_min", "above_max"):
            return Validated(False, code=result.code,
                             message=f"On a scale of 1 to {scale}, where would you put it?")
        return Validated(False, code="not_a_rating",
                         message=f"On a scale of 1 to {scale}, what would you say?")
    return result


def _structured(_q, text, _rules, _tenant) -> Validated:
    """Free-form structured capture — stored verbatim for a human or a later parser."""
    return Validated(True, value=text, normalised=" ".join(text.lower().split())[:500])


_HANDLERS = {
    AnswerType.SHORT_TEXT: _short_text,
    AnswerType.LONG_TEXT: _long_text,
    AnswerType.YES_NO: _yes_no,
    AnswerType.SINGLE_CHOICE: _single_choice,
    AnswerType.MULTI_CHOICE: _multi_choice,
    AnswerType.NUMBER: _number,
    AnswerType.CURRENCY: _currency,
    AnswerType.DATE: _date,
    AnswerType.TIME: _time,
    AnswerType.DATETIME: _datetime,
    AnswerType.PHONE: _phone,
    AnswerType.EMAIL: _email,
    AnswerType.ADDRESS: _address,
    AnswerType.RATING: _rating,
    AnswerType.STRUCTURED: _structured,
}


__all__ = ["Validated", "validate", "classify_non_answer"]
