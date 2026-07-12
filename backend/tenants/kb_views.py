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
        upload = request.FILES.get("file")
        url = (request.data.get("url") or "").strip()
        paste = (request.data.get("text") or "").strip()

        if paste:
            # Raw text copied from a website — becomes an editable, individually-deletable source.
            if len(paste) < 20:
                return Response({"error": "Please paste a bit more text."},
                                status=status.HTTP_400_BAD_REQUEST)
            paste = paste[:100_000]
            title = (paste[:57] + "…") if len(paste) > 60 else paste
            src = KnowledgeSource.objects.create(
                tenant=tenant, kind="text", content=paste, title=title, status="pending",
            )
        elif upload:
            kind = extract.kind_for_filename(upload.name)
            if not kind:
                return Response({"error": "Unsupported file type. Use PDF, DOCX, MD, TXT, or a "
                                          "website screenshot (PNG, JPG, WebP, GIF)."},
                                status=status.HTTP_400_BAD_REQUEST)
            limit = extract.MAX_IMAGE_BYTES if kind == "screenshot" else extract.MAX_FILE_BYTES
            if upload.size > limit:
                return Response({"error": f"File too large (max {limit // (1024 * 1024)} MB)."},
                                status=status.HTTP_400_BAD_REQUEST)
            try:
                extract.validate_file_magic(upload, kind)
            except extract.ExtractError as exc:
                return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
            src = KnowledgeSource.objects.create(
                tenant=tenant, kind=kind, file=upload, title=upload.name, status="pending",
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
            return Response({"error": "Provide a website URL, a file/screenshot, or pasted text."},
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
    except Exception as exc:
        logger.exception("KB rebuild failed for tenant %s", tenant.id)
        return Response({"error": f"rebuild failed: {exc}"}, status=status.HTTP_400_BAD_REQUEST)
    from tenants import audit

    audit.log("kb.rebuilt", request=request, tenant=tenant, **result)
    return Response({**result, **_kb_payload(tenant)})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def knowledge_test(request):
    """Test the embedding generation and count the KB chunks."""
    tenant = require_tenant(request)
    query = request.data.get("query")
    if not query:
        return Response({"error": "query is required"}, status=400)
        
    try:
        from voice.ingest import embed_text
        from crm.models import KnowledgeChunk
        emb = embed_text(query)
        chunks = KnowledgeChunk.objects.filter(tenant=tenant).count()
        return Response({"message": f"KB has {chunks} chunks. Embedding generation ok."})
    except Exception as e:
        return Response({"error": str(e)}, status=400)
