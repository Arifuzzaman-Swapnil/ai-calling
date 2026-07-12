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

MIN_CHUNK_CHARS = 40  # junk filter: drop nav crumbs / empty fragments

# Signals that a "page" is a bot-check / JS-gate interstitial (e.g. Cloudflare "verify you're
# human") or otherwise not real business content. Ingesting it teaches the agent nothing and
# pollutes answers, so we skip such text at ingestion time AND keep it out of the inlined facts.
_BOTWALL_PAT = re.compile(
    r"verify(?:ing)?\s+you'?re\s+human|checking\s+your\s+browser|protected\s+against\s+bots|"
    r"verification\s+provided\s+by|\bray\s*id\b|just\s+a\s+moment\.{0,3}$|attention\s+required|"
    r"enable\s+javascript|please\s+enable\s+cookies|human\s+verification|connection\s+verification|"
    r"digital\s+sentinel|access\s+denied",
    re.I,
)


def is_low_value_text(text: str) -> bool:
    """True if text looks like a bot-check/JS-gate interstitial or is too short to be useful.
    Shared by ingestion (skip + warn) and prompt fact-inlining (never surface junk)."""
    t = (text or "").strip()
    if len(t) < MIN_CHUNK_CHARS:
        return True
    return bool(_BOTWALL_PAT.search(t))


def chunk_text(text: str, max_chars: int = 600, overlap: int = 80) -> list[str]:
    """Split prose into ~max_chars chunks on paragraph/sentence boundaries, with small
    overlap. Tiny fragments (< MIN_CHUNK_CHARS) and exact duplicates are dropped so a
    noisy page doesn't pollute retrieval."""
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

    # Junk filter + dedupe (preserve order).
    seen: set[str] = set()
    out: list[str] = []
    for ch in chunks:
        key = re.sub(r"\s+", " ", ch).strip().lower()
        if len(key) < MIN_CHUNK_CHARS or key in seen:
            continue
        seen.add(key)
        out.append(ch)
    return out


def html_to_text(html: str) -> str:
    """Strip an HTML page to readable, structure-preserving text: drops chrome
    (script/style/nav), keeps headings as markdown ('## …') so chunks retain context,
    and pulls <title>, meta/og descriptions, and JSON-LD text — which is often the ONLY
    real content a JS-rendered (SPA) page ships in its raw HTML."""
    import json as _json

    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")

    # Head metadata first — survives even on SPA shells.
    head_bits: list[str] = []
    if soup.title and soup.title.get_text(strip=True):
        head_bits.append(f"# {soup.title.get_text(strip=True)}")
    for sel, attr in ((("meta", {"name": "description"}), "content"),
                      (("meta", {"property": "og:description"}), "content"),
                      (("meta", {"property": "og:title"}), "content")):
        tag = soup.find(*sel)
        val = (tag.get(attr) or "").strip() if tag else ""
        if val and val not in head_bits:
            head_bits.append(val)

    # JSON-LD structured data (business name/address/services often live here).
    for ld in soup.find_all("script", type="application/ld+json"):
        try:
            data = _json.loads(ld.string or "")
        except Exception:
            continue
        for node in (data if isinstance(data, list) else [data]):
            if isinstance(node, dict):
                bits = [str(node.get(k, "")) for k in ("name", "description", "address",
                                                       "telephone", "areaServed")]
                line = " · ".join(b for b in bits if b and b not in ("None", "{}"))
                if line:
                    head_bits.append(line)

    for tag in soup(["script", "style", "noscript", "header", "footer", "nav", "svg"]):
        tag.decompose()

    # Mark headings so chunk boundaries keep their section context.
    for level in ("h1", "h2", "h3"):
        for h in soup.find_all(level):
            txt = h.get_text(" ", strip=True)
            h.replace_with(f"\n\n## {txt}\n" if txt else "")

    body = re.sub(r"\n{3,}", "\n\n", soup.get_text("\n")).strip()
    return ("\n\n".join(head_bits) + ("\n\n" + body if body else "")).strip() if head_bits else body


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
