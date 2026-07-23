"""
Pluggable web-search backend (Part P2.1 minimal slice).

`lookup_info` answers from the tenant's own knowledge base (voice/rag.py) — it must
never guess at facts outside that KB. But some caller questions are legitimately about
the outside world ("what are mortgage rates today") rather than the business itself.
`search()` is the seam a real provider (Bing, Serper, etc.) plugs into once one is
chosen; today, with no WEB_SEARCH_API_KEY configured, it deliberately returns None so
the tool gives an honest "no live access" answer instead of ever fabricating a result.
"""
import logging

from django.conf import settings

logger = logging.getLogger(__name__)


# Providers whose `_search_impl` is ACTUALLY wired. Empty until one is chosen — so setting the API
# key alone can't arm the unimplemented path (which would log a full traceback on every
# lookup_current_info). To enable, wire `_search_impl`, add the provider here, and set
# WEB_SEARCH_PROVIDER=<name> alongside WEB_SEARCH_API_KEY.
_IMPLEMENTED_PROVIDERS: set[str] = set()  # e.g. {"serper", "bing"}


def is_configured() -> bool:
    key = getattr(settings, "WEB_SEARCH_API_KEY", "") or ""
    provider = (getattr(settings, "WEB_SEARCH_PROVIDER", "") or "").strip().lower()
    # Require BOTH a key and a provider that's actually implemented — a stray key must not arm the
    # not-yet-wired backend (T3.2). Today no provider is implemented, so this stays False.
    return bool(key) and provider in _IMPLEMENTED_PROVIDERS


def search(query: str) -> str | None:
    """Return a short answer snippet, or None if no backend is configured / the search
    failed. Never raises — a broken search backend must degrade to 'no live access',
    not crash the call."""
    if not is_configured():
        return None
    try:
        return _search_impl(query)
    except Exception:
        logger.exception("web_search backend failed for query %r", query)
        return None


def _search_impl(query: str) -> str | None:  # pragma: no cover - no provider wired yet
    """Placeholder for a real provider integration. Intentionally unimplemented: this
    repo has no web-search provider selected yet. Wiring one (Bing/Serper/etc.) behind
    this exact signature is a follow-up once a provider is chosen — is_configured()
    keeps that follow-up from ever being silently skipped once a key IS set."""
    raise NotImplementedError(
        "WEB_SEARCH_API_KEY is set but no search provider is wired up yet — "
        "implement crm.services.web_search._search_impl for the chosen provider."
    )
