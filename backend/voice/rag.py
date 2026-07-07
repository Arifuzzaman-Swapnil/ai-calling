"""
Lightweight RAG for the voice agent (Part N). OpenAI embeddings + pure-Python cosine
similarity over KnowledgeChunk rows. No external vector DB — fine for a small, curated KB.
"""
import logging
import math
import re

from django.conf import settings

logger = logging.getLogger(__name__)


def _client():
    from openai import OpenAI

    from voice import tenancy

    key = tenancy.openai_key()
    if not key:
        raise RuntimeError("OPENAI_API_KEY is not configured")
    return OpenAI(api_key=key)


def embed(texts: list[str]) -> list[list[float]]:
    """Embed a batch of texts with the platform embedding model."""
    if not texts:
        return []
    from voice import tenancy

    resp = _client().embeddings.create(model=tenancy.embed_model(), input=texts)
    return [d.embedding for d in resp.data]


def embed_one(text: str) -> list[float]:
    return embed([text])[0]


# ─────────────────────────── chunking ───────────────────────────

def chunk_text(text: str, max_chars: int = 600, overlap: int = 80) -> list[str]:
    """Split prose into ~max_chars chunks on paragraph/sentence boundaries, with small overlap."""
    text = re.sub(r"\n{3,}", "\n\n", text or "").strip()
    if not text:
        return []
    paras = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks, cur = [], ""
    for p in paras:
        if len(cur) + len(p) + 2 <= max_chars:
            cur = f"{cur}\n\n{p}" if cur else p
        else:
            if cur:
                chunks.append(cur)
            # carry a little overlap for context continuity
            tail = cur[-overlap:] if cur else ""
            cur = (tail + "\n\n" + p) if tail else p
            while len(cur) > max_chars:           # very long single paragraph
                chunks.append(cur[:max_chars])
                cur = cur[max_chars - overlap:]
    if cur:
        chunks.append(cur)
    return chunks


def html_to_text(html: str) -> str:
    """Strip an HTML page to readable text (drops script/style/nav)."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "header", "footer", "nav", "svg"]):
        tag.decompose()
    return re.sub(r"\n{3,}", "\n\n", soup.get_text("\n")).strip()


# ─────────────────────────── search ───────────────────────────

def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def search(query: str, k: int | None = None, min_score: float | None = None, tenant=None):
    """Return top-k (score, KnowledgeChunk) above a similarity threshold, tenant-scoped."""
    from crm.models import KnowledgeChunk

    k = k or settings.KB["TOP_K"]
    min_score = settings.KB["MIN_SCORE"] if min_score is None else min_score

    qs = KnowledgeChunk.objects.all()
    if tenant is not None:
        qs = qs.filter(tenant=tenant)
    rows = list(qs)
    if not rows:
        return []
    try:
        qv = embed_one(query)
    except Exception:
        logger.exception("query embedding failed")
        return []

    scored = [(_cosine(qv, r.embedding), r) for r in rows]
    scored.sort(key=lambda x: x[0], reverse=True)
    return [(s, r) for s, r in scored[:k] if s >= min_score]


def context_for(query: str, tenant=None) -> str:
    """Retrieved snippets joined for the agent (empty string if nothing relevant)."""
    hits = search(query, tenant=tenant)
    if not hits:
        return ""
    return "\n\n---\n".join(f"[{r.source}] {r.text}" for _, r in hits)
