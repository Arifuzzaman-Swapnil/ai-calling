"""
In-browser "Test your agent" (Part P3-4). Runs the real voice agent brain
(voice.agent + tools + RAG) over plain text — no telephony, sandboxed so it never
writes real Appointments/CallLogs/leads. The frontend adds browser STT/TTS on top.
"""
import logging
import uuid

from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from tenants.utils import require_tenant
from voice import agent, state, tenancy

logger = logging.getLogger(__name__)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def test_start(request):
    tenant = require_tenant(request)

    # Build a real but TEST-tagged lead so the agent has concrete caller context
    # ({{name}}, service interest) and can complete a booking during the test.
    from crm.models import Lead, ServiceInterest
    from crm.utils.validate import normalize_email, normalize_phone

    name = (request.data.get("name") or "").strip()
    first, _, last = name.partition(" ")
    si = (request.data.get("service_interest") or "").strip()
    lead = Lead.objects.create(
        tenant=tenant,
        first_name=first,
        last_name=last,
        phone=normalize_phone(request.data.get("phone") or "") or "",
        email=normalize_email(request.data.get("email") or ""),
        service_interest=si if si in ServiceInterest.values else ServiceInterest.GENERAL,
        lead_source="test",
        voice_consent=True,
    )

    session_id = f"webtest:{uuid.uuid4().hex}"
    session = state.get_or_create(
        session_id, tenant_id=tenant.id, lead_id=lead.id, phone=lead.phone, is_test=True,
    )
    agent.init_session(session)  # seeds system prompt with this lead's context (no OpenAI call)
    greeting = tenancy.greeting(tenant, lead)
    session.transcript.append(("assistant", greeting))
    state.save(session)
    return Response({"session_id": session_id, "greeting": greeting})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def test_turn(request):
    tenant = require_tenant(request)
    session_id = request.data.get("session_id") or ""
    text = (request.data.get("text") or "").strip()
    if not session_id.startswith("webtest:") or not text:
        return Response({"error": "session_id and text required"}, status=status.HTTP_400_BAD_REQUEST)

    session = state.get_or_create(session_id)
    if session.tenant_id != tenant.id:
        return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)
    try:
        reply = agent.respond(session, text)
    except RuntimeError as exc:  # OpenAI key not configured
        return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    except Exception:
        logger.exception("test turn failed")
        return Response({"error": "agent error"}, status=status.HTTP_400_BAD_REQUEST)
    state.save(session)
    return Response({"reply": reply})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def test_end(request):
    session_id = request.data.get("session_id") or ""
    if session_id.startswith("webtest:"):
        state.pop(session_id)  # sandbox: discard, no post-call save
    return Response({"ok": True})


# Per-surface throttle for the in-browser test agent (Phase 2, 2J): each turn spends OpenAI
# tokens; the generic user rate is too loose for an abuse loop.
from rest_framework.throttling import ScopedRateThrottle  # noqa: E402

test_start.cls.throttle_classes = [ScopedRateThrottle]
test_start.cls.throttle_scope = "test_agent"
