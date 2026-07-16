"""
Read a screenshot of a business's website with OpenAI vision and return clean, factual
business text for the knowledge base. Deliberately conservative: temperature 0, copy details
verbatim, and emit the exact sentinel "UNREADABLE" for a blank/non-business/unreadable image
(the caller turns that into an ExtractError) so a misread screenshot never becomes a "fact" the
phone agent states to callers.
"""
import base64
import logging

from django.conf import settings

logger = logging.getLogger(__name__)

# gpt-4.1 accepts image input and (unlike the gpt-5.x reasoning models) still takes temperature +
# the plain image_url content part. Configurable so it can be pinned/upgraded without code changes.
def _model() -> str:
    return settings.KB.get("VISION_MODEL", "gpt-4.1")


_PROMPT = (
    "You are reading a screenshot of a business's website to build a knowledge base that an AI "
    "phone receptionist will use to answer callers. Transcribe ONLY the factual business details "
    "that are visibly present in the image, as clean plain text under these headings (OMIT any "
    "heading you cannot find — never invent one): Business name; Services / what they offer; "
    "Service area / locations; Hours; Contact (phone, email, address); Pricing (only if shown); "
    "FAQ / other useful facts. Rules: copy phone numbers, emails, addresses, prices and hours "
    "EXACTLY as written; do NOT guess, infer, summarize marketing fluff, or add anything not "
    "shown. If the image is blank, unreadable, or is not a business website, reply with exactly: "
    "UNREADABLE. Return only the extracted facts (markdown headings allowed), nothing else."
)


def extract_business_info(images: list[tuple[bytes, str]], tenant=None) -> str:
    """images: list of (raw_bytes, mime). Returns extracted business text, or raises on unreadable.

    Multiple screenshots are sent in ONE request so the model returns a single consolidated doc.
    """
    import httpx
    from openai import OpenAI

    from voice import tenancy

    key = tenancy.openai_key()
    if not key:
        raise RuntimeError("OPENAI_API_KEY is not configured")

    content = [{"type": "text", "text": _PROMPT}]
    for raw, mime in images:
        b64 = base64.b64encode(raw).decode()
        content.append({
            "type": "image_url",
            "image_url": {"url": f"data:{mime};base64,{b64}", "detail": "high"},
        })

    # Bounded timeout so a slow vision call can't hang the synchronous rebuild request forever;
    # extra retries ride out the intermittent OpenAI connection blips seen on this network.
    client = OpenAI(api_key=key, timeout=httpx.Timeout(90.0, connect=15.0), max_retries=5)
    resp = client.chat.completions.create(
        model=_model(),
        temperature=0,          # minimize hallucination — we want a faithful transcription
        max_tokens=1500,
        messages=[{"role": "user", "content": content}],
    )
    _meter(tenant, resp)
    text = (resp.choices[0].message.content or "").strip()
    if not text or text.upper().strip(" .") == "UNREADABLE":
        from voice.extract import ExtractError
        raise ExtractError("no readable business info found in the image")
    return text


def _meter(tenant, resp) -> None:
    """Bill vision tokens to the tenant so screenshots aren't an unmetered cost vector."""
    if tenant is None:
        return
    try:
        total = getattr(getattr(resp, "usage", None), "total_tokens", 0) or 0
        if total:
            from tenants import usage
            usage.record(tenant, "llm_tokens", total)
    except Exception:
        pass
