"""
Per-tenant knowledge-base management endpoints (Part P3-3).

  GET    /api/settings/knowledge          list sources + chunk count + last ingested
  POST   /api/settings/knowledge          add a source (website URL or PDF/DOCX/MD upload)
  DELETE /api/settings/knowledge/<id>     remove a source
  POST   /api/settings/knowledge/rebuild  re-chunk+embed all of this tenant's sources
"""
import logging

from rest_framework import serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from crm.models import KnowledgeChunk
from tenants.models import KnowledgeSource, TenantConfig
from tenants.utils import require_tenant
from voice import extract
from voice.url_guard import is_safe_public_url

logger = logging.getLogger(__name__)


class KnowledgeSourceSerializer(serializers.ModelSerializer):
    class Meta:
        model = KnowledgeSource
        fields = ["id", "kind", "url", "title", "status", "chunks", "created_at"]


def _kb_payload(tenant):
    sources = KnowledgeSource.objects.filter(tenant=tenant).order_by("created_at")
    cfg = TenantConfig.objects.filter(tenant=tenant).first()
    return {
        "sources": KnowledgeSourceSerializer(sources, many=True).data,
        "chunk_count": KnowledgeChunk.objects.filter(tenant=tenant).count(),
        "last_ingested": cfg.kb_last_ingested if cfg else None,
    }


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def knowledge(request):
    tenant = require_tenant(request)

    if request.method == "POST":
        from tenants import flags

        if not flags.is_enabled("kb_ingestion", tenant=tenant):
            return Response({"error": "knowledge ingestion is temporarily disabled"},
                            status=status.HTTP_403_FORBIDDEN)
        upload = request.FILES.get("file")
        url = (request.data.get("url") or "").strip()
        text = (request.data.get("text") or "").strip()

        if text:
            src = KnowledgeSource.objects.create(
                tenant=tenant, kind="text", content=text,
                title=(request.data.get("title") or "Pasted text").strip()[:255], status="pending",
            )
        elif upload:
            kind = extract.kind_for_filename(upload.name)
            if not kind:
                return Response({"error": "Unsupported file type. Use PDF, DOCX, MD, or TXT."},
                                status=status.HTTP_400_BAD_REQUEST)
            if upload.size > extract.MAX_FILE_BYTES:
                return Response({"error": "File too large (max 10 MB)."},
                                status=status.HTTP_400_BAD_REQUEST)
            try:
                extract.validate_file_magic(upload, kind)
            except extract.ExtractError as exc:
                return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
            # Integrity checksum at upload time (Phase 2, 2D) — mirrors recording_sha256.
            import hashlib as _hashlib

            digest = _hashlib.sha256()
            for chunk in upload.chunks():
                digest.update(chunk)
            upload.seek(0)
            src = KnowledgeSource.objects.create(
                tenant=tenant, kind=kind, file=upload, title=upload.name, status="pending",
                file_sha256=digest.hexdigest(), file_size=upload.size,
            )
        elif url:
            ok, reason = is_safe_public_url(url)
            if not ok:
                return Response({"error": f"URL not allowed: {reason}"},
                                status=status.HTTP_400_BAD_REQUEST)
            src = KnowledgeSource.objects.create(
                tenant=tenant, kind="website", url=url, title=url, status="pending",
            )
        else:
            return Response({"error": "Provide a website URL or a file."},
                            status=status.HTTP_400_BAD_REQUEST)
        return Response(KnowledgeSourceSerializer(src).data, status=status.HTTP_201_CREATED)

    return Response(_kb_payload(tenant))


@api_view(["DELETE"])
@permission_classes([IsAuthenticated])
def knowledge_delete(request, pk):
    tenant = require_tenant(request)
    src = KnowledgeSource.objects.filter(id=pk, tenant=tenant).first()
    if not src:
        return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)
    src.delete()
    return Response({"ok": True})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def knowledge_rebuild(request):
    tenant = require_tenant(request)
    from voice.ingest import rebuild_knowledge

    try:
        result = rebuild_knowledge(tenant)
    except RuntimeError as exc:  # OpenAI key missing
        return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    except Exception:
        # Redacted (Phase 2, 2F): provider/internal error text stays in server logs.
        from utils.correlation import get_correlation_id

        cid = get_correlation_id()
        logger.exception("KB rebuild failed for tenant %s (correlation_id=%s)", tenant.id, cid)
        return Response({"error": "rebuild failed — see logs", "correlation_id": cid},
                        status=status.HTTP_400_BAD_REQUEST)
    from tenants import audit

    audit.log("kb.rebuilt", request=request, tenant=tenant, **result)
    return Response({**result, **_kb_payload(tenant)})


# Per-surface upload throttle (Phase 2, 2J): KB ingest is expensive (parse + embeddings).
from rest_framework.throttling import ScopedRateThrottle  # noqa: E402

knowledge.cls.throttle_classes = [ScopedRateThrottle]
knowledge.cls.throttle_scope = "kb_upload"
