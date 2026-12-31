"""Stdlib-only loopback and local-network helpers shared across gateway, agent, and models.

Kept free of FastAPI/httpx imports so `models.registry` and CLI scripts stay lightweight.
"""
from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit


def is_loopback_ip(raw: str) -> bool:
    """True when `raw` parses as an IPv4/IPv6 loopback address (including IPv4-mapped IPv6)."""
    clean = (raw or "").strip()
    if not clean:
        return False
    try:
        addr = ipaddress.ip_address(clean)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return bool(addr.is_loopback)


def is_loopback_host(host: str | None) -> bool:
    """True when `host` is `localhost` or a loopback IP address."""
    clean = (host or "").strip().lower().rstrip(".")
    if not clean:
        return False
    if clean == "localhost":
        return True
    return is_loopback_ip(clean)


def is_local_url(url: str) -> bool:
    """True when URL points to localhost, loopback, or RFC1918 private LAN space."""
    try:
        parts = urlsplit((url or "").strip())
    except ValueError:
        return False
    if parts.scheme.lower() not in ("http", "https"):
        return False
    host = (parts.hostname or "").strip().lower().rstrip(".")
    if not host:
        return False
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return bool(addr.is_loopback or (addr.is_private and not addr.is_link_local))
