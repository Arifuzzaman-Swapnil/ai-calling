"""
Operator health overview (Phase 3, P3-04).

Separate module and separate route from the four existing health endpoints, which are left
byte-compatible: their response shapes are a stable probe contract (see their docstrings in
api/views.py), and this one performs a real storage write that must never run on a path a
load balancer might poll.

Routed at /api/health/overview rather than /api/admin/health: both api/urls.py and
tenants/urls.py mount at /api/, and the /api/admin/* namespace is owned entirely by
tenants/urls.py. This sits with its four siblings.
"""
import logging

from django.conf import settings
from django.core.cache import caches
from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response

from api import health_probes

logger = logging.getLogger(__name__)

CACHE_KEY = "health:overview"
# Floor on ?fresh=1 so a held-down refresh button can't hammer the storage round-trip (and,
# with HEALTH_LIVE_PROBES on, third-party APIs) once per click.
FRESH_MIN_INTERVAL_SECONDS = 10
_FRESH_GUARD_KEY = "health:overview:last_fresh"


@api_view(["GET"])
@permission_classes([IsAdminUser])
def health_overview(request):
    """Aggregate four-state dependency view for the operator dashboard.

    ALWAYS returns 200, even when `overall` is "unavailable". A 503 here would collapse the
    four-state model into "couldn't load" in the client and lose exactly the information the
    page exists to show — the HTTP status is about fetching the report, not about its verdict.
    Liveness/readiness signalling stays with /api/health/ready, which is unchanged.
    """
    cache = caches["shared"]
    want_fresh = request.query_params.get("fresh") in ("1", "true", "yes")

    if want_fresh:
        # Rate-limit the bypass rather than refusing it: an operator mid-incident should
        # always get *a* recent answer, just not one probe storm per click.
        if cache.get(_FRESH_GUARD_KEY):
            want_fresh = False
        else:
            cache.set(_FRESH_GUARD_KEY, "1", FRESH_MIN_INTERVAL_SECONDS)

    if not want_fresh:
        cached = cache.get(CACHE_KEY)
        if cached:
            return Response({**cached, "cached": True})

    results = health_probes.run_all()
    api_probe = next((r for r in results if r.component == "django_api"), None)
    relay_probe = next((r for r in results if r.component == "relay"), None)

    payload = {
        "overall": health_probes.rollup(results),
        "generated_at": timezone.now().isoformat(),
        "cached": False,
        "release": {
            **(api_probe.meta if api_probe else {}),
            "relay_git_sha": (relay_probe.meta or {}).get("relay_git_sha", "") if relay_probe else "",
        },
        "components": [r.as_dict() for r in results],
    }

    try:
        cache.set(CACHE_KEY, payload, getattr(settings, "HEALTH_CACHE_SECONDS", 15))
    except Exception:
        logger.warning("health: could not cache the overview payload")
    return Response(payload)
