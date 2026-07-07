"""
SSRF guard for user-supplied KB website URLs (Part P security fix).

Blocks non-http(s) schemes and any URL whose hostname resolves to a private,
loopback, link-local, or otherwise non-public address (e.g. 127.0.0.1,
169.254.169.254 cloud metadata, 10/172.16/192.168 ranges).
"""
import ipaddress
import socket
from urllib.parse import urlparse


def is_safe_public_url(url: str) -> tuple[bool, str]:
    """Return (ok, reason). ok=False means do NOT fetch this URL."""
    try:
        parsed = urlparse(url)
    except Exception:
        return False, "unparseable URL"

    if parsed.scheme not in ("http", "https"):
        return False, f"scheme not allowed: {parsed.scheme!r}"
    host = parsed.hostname
    if not host:
        return False, "missing host"

    # Resolve every address the host maps to; reject if ANY is non-public.
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    except Exception as exc:
        return False, f"DNS resolution failed: {exc}"

    for info in infos:
        ip_str = info[4][0]
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            return False, f"invalid address {ip_str!r}"
        if (
            ip.is_private or ip.is_loopback or ip.is_link_local
            or ip.is_reserved or ip.is_multicast or ip.is_unspecified
        ):
            return False, f"non-public address {ip_str} for host {host}"
    return True, "ok"
