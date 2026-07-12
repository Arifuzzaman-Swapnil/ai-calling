"""
Per-tenant knowledge-base ingestion (Part P3). Gathers a tenant's KnowledgeSource rows
(website URLs + uploaded PDF/DOCX/Markdown) plus the TenantConfig.kb_website_url, extracts
text, chunks, embeds, and rebuilds ONLY that tenant's KnowledgeChunk rows.

Used by the `ingest_knowledge` command and the dashboard "Rebuild" button.
"""
import logging
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from crm.models import KnowledgeChunk
from voice import extract, rag

logger = logging.getLogger(__name__)


def _gather_default_files() -> list[tuple[str, str, str]]:
    """Bundled knowledge/*.md (faq, compliance) — opt-in seed for the demo tenant."""
    items: list[tuple[str, str, str]] = []
    kb_dir = Path(settings.BASE_DIR) / "knowledge"
    for fname in settings.KB["FILES"]:
        path = kb_dir / fname
        if path.exists():
            for ch in rag.chunk_text(path.read_text(encoding="utf-8")):
                items.append((fname, fname, ch))
    return items


def _gather_for_tenant(tenant, include_default_files=False) -> tuple[list[tuple[str, str, str]], list]:
    """Collect (source, title, chunk_text) for a tenant + mark each source's status.

    Returns (items, touched_sources) where touched_sources have updated status/chunks
    (caller saves them after embedding succeeds)."""
    from tenants.models import KnowledgeSource, TenantConfig

    items: list[tuple[str, str, str]] = []
    if include_default_files:
        items.extend(_gather_default_files())
    sources = list(KnowledgeSource.objects.filter(tenant=tenant))

    # Read config FRESH from the DB (not tenant.config, which may be a cached instance carrying
    # stale business_facts / kb_website_url when rebuild runs right after a settings/onboarding save).
    cfg = TenantConfig.objects.filter(tenant=tenant).first()
    if cfg and cfg.kb_website_url and not any(
        s.kind == "website" and s.url == cfg.kb_website_url for s in sources
    ):
        sources.append(KnowledgeSource(
            tenant=tenant, kind="website", url=cfg.kb_website_url, title=cfg.kb_website_url,
        ))

    # Onboarding / manually-entered business facts → top-priority approved knowledge. Ingested
    # directly (not via a KnowledgeSource row) so the agent is informed even with no website/docs.
    if cfg and getattr(cfg, "business_facts", "").strip():
        for ch in rag.chunk_text(cfg.business_facts):
            items.append(("business_facts", "Business info", ch))

    max_pages = settings.KB.get("MAX_CRAWL_PAGES", 25)
    for src in sources:
        label = src.url or (src.file.name if src.file else src.title) or src.get_kind_display()
        try:
            if src.kind == "website":
                # Crawl the whole site (same domain), not just the landing page.
                pages = extract.crawl_website(src.url, max_pages=max_pages)
                total, junk = 0, 0
                for page_url, text in pages:
                    for ch in rag.chunk_text(text):
                        if rag.is_low_value_text(ch):   # bot-check / JS-gate interstitial
                            junk += 1
                            continue
                        items.append((page_url, page_url, ch))
                        total += 1
                if total:
                    src.status = f"ingested ({len(pages)} pages)"
                elif junk:
                    src.status = "error: site is bot-protected — couldn't read it. Paste your info instead."
                else:
                    src.status = "error: little text — JS-rendered site? Add a PDF/FAQ instead"
                src.chunks = total
            elif src.kind == "text":
                # Pasted raw text — the content IS the extracted text (no file, no network).
                text = (src.content or "").strip()
                good = [ch for ch in rag.chunk_text(text) if not rag.is_low_value_text(ch)]
                for ch in good:
                    items.append((label, src.title or label, ch))
                src.status = "ingested" if good else "error: not enough text"
                src.chunks = len(good)
            else:
                if src.kind == "screenshot" and (src.content or "").strip():
                    # Cached vision transcription — don't re-run (re-bill) OCR every rebuild.
                    text = src.content
                else:
                    fileobj = src.file.open("rb") if src.file else None
                    text = extract.extract_source(kind=src.kind, fileobj=fileobj, url=src.url, tenant=tenant)
                    if fileobj:
                        fileobj.close()
                    if src.kind == "screenshot":
                        src.content = text  # cache the OCR so future rebuilds skip the vision call
                good = [ch for ch in rag.chunk_text(text) if not rag.is_low_value_text(ch)]
                for ch in good:
                    items.append((label, src.title or label, ch))
                src.status = "ingested" if good else "error: no usable text found in file"
                src.chunks = len(good)
        except extract.ExtractError as exc:
            logger.warning("KB source %s failed: %s", label, exc)
            src.status = f"error: {exc}"[:40]
            src.chunks = 0
        except Exception as exc:
            logger.exception("KB source %s failed", label)
            src.status = f"error: {exc}"[:40]
            src.chunks = 0
    return items, [s for s in sources if s.pk]


def rebuild_knowledge(tenant, include_default_files=False) -> dict:
    """Rebuild a single tenant's KB from its sources. Needs the platform OpenAI key."""
    items, touched = _gather_for_tenant(tenant, include_default_files=include_default_files)

    # Cross-source dedupe: multiple URLs of the same site often serve identical text
    # (e.g. a bot-protection interstitial on every page) — keep one copy only.
    seen: set[str] = set()
    unique: list[tuple[str, str, str]] = []
    import re as _re
    for src, title, txt in items:
        key = _re.sub(r"\s+", " ", txt).strip().lower()
        if key in seen:
            continue
        seen.add(key)
        unique.append((src, title, txt))
    items = unique

    vectors: list[list[float]] = []
    if items:
        texts = [t for _, _, t in items]
        for i in range(0, len(texts), 64):
            vectors.extend(rag.embed(texts[i:i + 64]))

    # Per-tenant replace (NOT global) — fixes the cross-tenant delete leak. The delete +
    # recreate run in one transaction so a failure can't leave the tenant's KB empty.
    # (Embeddings are computed above, BEFORE this block, so an embed failure never deletes.)
    with transaction.atomic():
        KnowledgeChunk.objects.filter(tenant=tenant).delete()
        if items:
            KnowledgeChunk.objects.bulk_create([
                KnowledgeChunk(tenant=tenant, source=src, title=title, text=txt, embedding=vec)
                for (src, title, txt), vec in zip(items, vectors)
            ])

    for s in touched:
        s.save(update_fields=["status", "chunks", "content"])  # content persists cached screenshot OCR

    cfg = getattr(tenant, "config", None)
    if cfg:
        cfg.kb_last_ingested = timezone.now()
        cfg.save(update_fields=["kb_last_ingested", "updated_at"])

    return {"created": len(items), "sources": len({s for s, _, _ in items})}
