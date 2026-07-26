"""
Conditional question logic (roadmap P4-10).

Pure functions over a JSON rule tree — no database access, no LLM, no side effects. That is
deliberate: this decides what a caller is asked, so it has to be exhaustively testable and
identical on every run. A model deciding "does this condition hold?" would be neither.

RULE SCHEMA
-----------
A group:      {"match": "all" | "any", "rules": [ <rule|group>, ... ]}
A leaf rule:  {"source": "answer" | "lead" | "call" | "campaign" | "service" |
                         "appointment_type" | "stage",
               "key": "<internal_key when source == answer>",
               "operator": "equals" | ... ,
               "value": <comparand>}

Groups nest arbitrarily. An empty group, an empty rule set, or `{}` means "no condition" and
evaluates TRUE — a question with no rules must always be asked, so the safe default when
configuration is absent is to ask, not to skip.

An unrecognised operator or a malformed rule also evaluates TRUE, for the same reason: a
typo in a condition should never silently stop the agent asking a required question. Every
such case is logged so it surfaces rather than hiding.
"""
import logging
from datetime import date, datetime

logger = logging.getLogger(__name__)

MATCH_ALL = "all"
MATCH_ANY = "any"


# ─────────────────────────── operators ───────────────────────────

def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple, set)):
        return ",".join(str(v).strip().lower() for v in value)
    return " ".join(str(value).strip().lower().split())


def _number(value):
    """Best-effort numeric coercion. Returns None when the value simply isn't numeric —
    a `greater_than` against "next spring" is a configuration error, not a match."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    cleaned = str(value).strip().replace(",", "").replace("$", "")
    try:
        return float(cleaned)
    except (TypeError, ValueError):
        return None


def _as_date(value):
    """Coerce to a date for before/after. Accepts date/datetime and ISO-ish strings."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()[:10]
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _op_equals(actual, expected) -> bool:
    return _text(actual) == _text(expected)


def _op_not_equals(actual, expected) -> bool:
    return not _op_equals(actual, expected)


def _op_contains(actual, expected) -> bool:
    needle = _text(expected)
    return bool(needle) and needle in _text(actual)


def _op_not_contains(actual, expected) -> bool:
    return not _op_contains(actual, expected)


def _op_empty(actual, _expected) -> bool:
    return _text(actual) == ""


def _op_not_empty(actual, _expected) -> bool:
    return _text(actual) != ""


def _op_greater_than(actual, expected) -> bool:
    left, right = _number(actual), _number(expected)
    return left is not None and right is not None and left > right


def _op_less_than(actual, expected) -> bool:
    left, right = _number(actual), _number(expected)
    return left is not None and right is not None and left < right


def _op_before(actual, expected) -> bool:
    left, right = _as_date(actual), _as_date(expected)
    return left is not None and right is not None and left < right


def _op_after(actual, expected) -> bool:
    left, right = _as_date(actual), _as_date(expected)
    return left is not None and right is not None and left > right


#: The ten operators P4-10 names.
OPERATORS = {
    "equals": _op_equals,
    "not_equals": _op_not_equals,
    "contains": _op_contains,
    "not_contains": _op_not_contains,
    "empty": _op_empty,
    "not_empty": _op_not_empty,
    "greater_than": _op_greater_than,
    "less_than": _op_less_than,
    "before": _op_before,
    "after": _op_after,
}

#: The condition sources P4-10 names. `stage` is accepted now and supplied by the caller;
#: the conversation-stage engine that will populate it properly is P5-04.
SOURCES = ("answer", "lead", "call", "campaign", "service", "appointment_type", "stage")


# ─────────────────────────── evaluation ───────────────────────────

def evaluate(rules, context: dict) -> bool:
    """Evaluate a rule tree against a context. Missing/empty rules → True (ask the question).

    `context` shape:
        {"answers": {internal_key: normalised_value},
         "lead": {...}, "call": {...},
         "campaign": str, "service": str, "appointment_type": str, "stage": str}
    """
    if not rules:
        return True
    try:
        return _eval_node(rules, context or {})
    except Exception:
        logger.exception("condition evaluation failed — defaulting to ASK (%r)", rules)
        return True


def _eval_node(node, context: dict) -> bool:
    if not isinstance(node, dict):
        logger.warning("condition node is not an object — defaulting to ASK (%r)", node)
        return True

    # A group?
    if "rules" in node or "match" in node:
        children = node.get("rules") or []
        if not children:
            return True
        match = str(node.get("match") or MATCH_ALL).lower()
        results = (_eval_node(child, context) for child in children)
        return any(results) if match == MATCH_ANY else all(results)

    return _eval_rule(node, context)


def _eval_rule(rule: dict, context: dict) -> bool:
    operator = str(rule.get("operator") or "").lower()
    handler = OPERATORS.get(operator)
    if handler is None:
        logger.warning("unknown condition operator %r — defaulting to ASK", operator)
        return True

    actual = resolve_source(rule, context)
    return bool(handler(actual, rule.get("value")))


def resolve_source(rule: dict, context: dict):
    """Pull the comparison value out of the context for one rule."""
    source = str(rule.get("source") or "answer").lower()
    key = str(rule.get("key") or "").strip()

    if source == "answer":
        return (context.get("answers") or {}).get(key)
    if source == "lead":
        # `key` names a Lead attribute the caller put in the context (status, urgency_score,
        # service_interest, timeline…). Nothing is fetched here — the caller owns the read,
        # which keeps this module free of ORM access and trivially testable.
        return (context.get("lead") or {}).get(key)
    if source == "call":
        return (context.get("call") or {}).get(key)
    if source in ("campaign", "service", "appointment_type", "stage"):
        return context.get(source)

    logger.warning("unknown condition source %r — treating as empty", source)
    return None


# ─────────────────────────── authoring helpers ───────────────────────────

def validate_rules(rules) -> list[str]:
    """Check a rule tree for problems, for the builder UI. Returns human-readable errors.

    Separate from `evaluate`, which is deliberately permissive at runtime: the right place to
    tell someone their condition is broken is while they are writing it, not by silently
    changing what a caller gets asked six weeks later.
    """
    errors: list[str] = []
    _validate_node(rules, errors, path="condition")
    return errors


def _validate_node(node, errors: list[str], path: str) -> None:
    if not node:
        return
    if not isinstance(node, dict):
        errors.append(f"{path}: expected an object, got {type(node).__name__}")
        return

    if "rules" in node or "match" in node:
        match = str(node.get("match") or MATCH_ALL).lower()
        if match not in (MATCH_ALL, MATCH_ANY):
            errors.append(f"{path}: match must be 'all' or 'any', got '{match}'")
        children = node.get("rules")
        if children is not None and not isinstance(children, list):
            errors.append(f"{path}: rules must be a list")
            return
        for i, child in enumerate(children or []):
            _validate_node(child, errors, f"{path}.rules[{i}]")
        return

    operator = str(node.get("operator") or "")
    if operator not in OPERATORS:
        errors.append(f"{path}: unknown operator '{operator}'")
    source = str(node.get("source") or "answer")
    if source not in SOURCES:
        errors.append(f"{path}: unknown source '{source}'")
    if source == "answer" and not str(node.get("key") or "").strip():
        errors.append(f"{path}: an 'answer' condition needs the other question's key")
    if operator in ("greater_than", "less_than") and _number(node.get("value")) is None:
        errors.append(f"{path}: '{operator}' needs a numeric value")
    if operator in ("before", "after") and _as_date(node.get("value")) is None:
        errors.append(f"{path}: '{operator}' needs a date value (YYYY-MM-DD)")


def describe(rules) -> str:
    """One-line human summary of a rule tree, for the list view and audit metadata."""
    if not rules:
        return "always"
    try:
        return _describe_node(rules)
    except Exception:
        return "custom condition"


def _describe_node(node) -> str:
    if not isinstance(node, dict):
        return "custom condition"
    if "rules" in node or "match" in node:
        children = node.get("rules") or []
        if not children:
            return "always"
        joiner = " OR " if str(node.get("match") or MATCH_ALL).lower() == MATCH_ANY else " AND "
        parts = [_describe_node(c) for c in children]
        return f"({joiner.join(parts)})" if len(parts) > 1 else parts[0]
    source = node.get("source") or "answer"
    key = node.get("key") or ""
    subject = f"{source}.{key}" if key else str(source)
    operator = str(node.get("operator") or "?").replace("_", " ")
    value = node.get("value")
    if operator in ("empty", "not empty"):
        return f"{subject} is {operator}"
    return f"{subject} {operator} {value!r}"


__all__ = ["OPERATORS", "SOURCES", "MATCH_ALL", "MATCH_ANY",
           "evaluate", "resolve_source", "validate_rules", "describe"]
