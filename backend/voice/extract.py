"""
Knowledge-source text extraction (Part P3). Turns a website URL or an uploaded
PDF/DOCX/Markdown file into plain text, ready for rag.chunk_text → rag.embed.
"""
import logging

from voice import rag
from voice.url_guard import is_safe_public_url

logger = logging.getLogger(__name__)

# Upload limits / allowed kinds.
MAX_FILE_BYTES = 10 * 1024 * 1024  # 10 MB
ALLOWED_EXTENSIONS = {".pdf", ".docx", ".md", ".markdown", ".txt"}


class ExtractError(Exception):
    """Raised when a source can't be turned into usable text."""


# Magic-byte signatures for each accepted file kind.
# DOCX is a ZIP archive (PK header); PDF starts with %PDF; text files have no required header.
_MAGIC = {
    "pdf":      [(0, b"%PDF")],
    "docx":     [(0, b"PK\x03\x04")],
    "markdown": [],  # plain text — no magic bytes required
    "txt":      [],
}


def validate_file_magic(fileobj, kind: str) -> None:
    """Read the file's magic bytes and confirm they match the declared kind.

    Raises ExtractError for mismatches so a renamed .exe cannot be processed.
    Resets the file cursor to 0 before returning.
    """
    sigs = _MAGIC.get(kind, [])
    if sigs:
        header = fileobj.read(8)
        fileobj.seek(0)
        for offset, magic in sigs:
            if header[offset: offset + len(magic)] == magic:
                return
        raise ExtractError(
            f"File content does not match the declared type '{kind}'. "
            "The file may be renamed or corrupt."
        )
    else:
        # Plain-text kinds: ensure there are no obvious binary bytes in the first 512 bytes.
        sample = fileobj.read(512)
        fileobj.seek(0)
        if isinstance(sample, bytes):
            null_count = sample.count(b"\x00")
            if null_count > len(sample) * 0.1:
                raise ExtractError(
                    f"File declared as '{kind}' appears to be binary data."
                )


def extract_pdf(fileobj) -> str:
    from pypdf import PdfReader

    try:
        reader = PdfReader(fileobj)
        pages = [(p.extract_text() or "") for p in reader.pages]
    except Exception as exc:
        raise ExtractError(f"could not read PDF: {exc}") from exc
    # Page markers keep section context in chunks ("## p.3 …") and aid source tracing.
    parts = [f"## p.{i}\n{t.strip()}" for i, t in enumerate(pages, start=1) if t.strip()]
    if not parts:
        raise ExtractError("PDF contains no extractable text (scanned/image-only?)")
    return "\n\n".join(parts)


def extract_docx(fileobj) -> str:
    from docx import Document

    try:
        doc = Document(fileobj)
        paras = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        # Include table cell text too (common in info sheets).
        for table in doc.tables:
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells if c.text.strip()]
                if cells:
                    paras.append(" | ".join(cells))
    except Exception as exc:
        raise ExtractError(f"could not read DOCX: {exc}") from exc
    return "\n\n".join(paras)


def extract_text_file(fileobj) -> str:
    raw = fileobj.read()
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    return raw.strip()


def extract_website(url: str) -> str:
    ok, reason = is_safe_public_url(url)
    if not ok:
        raise ExtractError(f"unsafe URL refused: {reason}")
    import requests

    try:
        html = requests.get(url, timeout=20, headers={"User-Agent": "Mozilla/5.0"}).text
    except Exception as exc:
        raise ExtractError(f"website fetch failed: {exc}") from exc
    return rag.html_to_text(html)


_SKIP_SUFFIXES = (".pdf", ".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".zip",
                  ".mp4", ".mp3", ".css", ".js", ".ico", ".woff", ".woff2", ".xml")


def crawl_website(start_url: str, max_pages: int = 25) -> list[tuple[str, str]]:
    """Crawl up to `max_pages` same-domain HTML pages from start_url.

    Returns [(page_url, text), ...]. Each page is SSRF-guarded and only same-host
    links are followed. Robust: skips assets, dedupes, tolerates per-page failures.
    """
    from collections import deque
    from urllib.parse import urljoin, urlparse

    import requests
    from bs4 import BeautifulSoup

    ok, reason = is_safe_public_url(start_url)
    if not ok:
        raise ExtractError(f"unsafe URL refused: {reason}")

    host = urlparse(start_url).netloc
    seen: set[str] = set()
    queue: deque[str] = deque([start_url])
    pages: list[tuple[str, str]] = []

    while queue and len(pages) < max_pages:
        url = queue.popleft()
        if url in seen:
            continue
        seen.add(url)
        safe, _ = is_safe_public_url(url)
        if not safe:
            continue
        try:
            resp = requests.get(url, timeout=20, headers={"User-Agent": "Mozilla/5.0"})
            if "html" not in resp.headers.get("Content-Type", "").lower():
                continue
            html = resp.text
        except Exception:
            continue

        text = rag.html_to_text(html)
        if text.strip():
            pages.append((url, text))

        try:
            soup = BeautifulSoup(html, "html.parser")
            for a in soup.find_all("a", href=True):
                link = urljoin(url, a["href"]).split("#")[0].rstrip("/")
                p = urlparse(link)
                if (p.scheme in ("http", "https") and p.netloc == host
                        and link not in seen and not link.lower().endswith(_SKIP_SUFFIXES)):
                    queue.append(link)
        except Exception:
            pass

    return pages


def extract_source(*, kind: str, fileobj=None, url: str = "") -> str:
    """Dispatch by KnowledgeSource.kind → plain text."""
    if kind == "website":
        return extract_website(url)
    if fileobj is None:
        raise ExtractError("no file provided")
    if kind == "pdf":
        return extract_pdf(fileobj)
    if kind == "docx":
        return extract_docx(fileobj)
    if kind in ("markdown", "txt"):
        return extract_text_file(fileobj)
    raise ExtractError(f"unsupported source kind: {kind}")


def kind_for_filename(name: str) -> str | None:
    """Map an uploaded filename → KnowledgeSource.kind (or None if unsupported)."""
    lower = (name or "").lower()
    if lower.endswith(".pdf"):
        return "pdf"
    if lower.endswith(".docx"):
        return "docx"
    if lower.endswith((".md", ".markdown")):
        return "markdown"
    if lower.endswith(".txt"):
        return "markdown"
    return None
