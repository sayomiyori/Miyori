"""Security helpers shared by the agent and the hub.

Two concerns live here so both services behave the same way.

CSRF
    Browser-facing, state-changing requests must carry an explicit
    ``X-Miyori-Request`` header, and when the browser sends ``Origin`` it must
    belong to this host or to ``MIYORI_ALLOWED_ORIGINS``. Basic auth is ambient
    credentials: the browser replays them on a cross-site form post, so auth
    alone is not CSRF protection.

Outbound destinations
    A fetch is only allowed to public addresses. Loopback, private, link-local,
    reserved, multicast and unspecified addresses are refused, including
    IPv4-mapped IPv6. The check runs on every redirect hop, on every resolved
    address, and the connection is pinned to the validated address so that a
    second DNS answer (rebinding) cannot move it after the check.

A host allowlist (``MIYORI_FETCH_ALLOW``) is the only way to reach a blocked
destination, and it must be set explicitly by the operator.
"""
from __future__ import annotations

import ipaddress
import os
import socket
from typing import Any
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx
from fastapi import HTTPException, Request

CSRF_HEADER = "x-miyori-request"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
MAX_REDIRECTS = 5


# ---------------------------------------------------------------- CSRF

def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def allowed_origins() -> set[str]:
    raw = os.environ.get("MIYORI_ALLOWED_ORIGINS", "")
    return {item.strip().rstrip("/") for item in raw.split(",") if item.strip()}


def _same_host(origin: str, host_header: str | None) -> bool:
    """Compare the Origin's host:port with the Host header of this request."""
    if not host_header:
        return False
    try:
        origin_netloc = urlsplit(origin).netloc.lower()
    except ValueError:
        return False
    return origin_netloc == host_header.strip().lower()


def check_csrf(request: Request) -> None:
    """Reject a state-changing browser request that is not explicitly marked."""
    if request.method.upper() in SAFE_METHODS:
        return
    if not _truthy(request.headers.get(CSRF_HEADER)):
        raise HTTPException(403, "missing X-Miyori-Request header")
    origin = request.headers.get("origin")
    if origin and origin.rstrip("/") not in allowed_origins() \
            and not _same_host(origin, request.headers.get("host")):
        raise HTTPException(403, "origin not allowed")


# ---------------------------------------------------------------- destinations

class DestinationBlocked(RuntimeError):
    """The destination is not a public address, or its identity is uncertain."""


def ip_is_public(value: str) -> bool:
    """False for anything that is not a routable public unicast address."""
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return not (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
    )


def _allowlist() -> set[str]:
    raw = os.environ.get("MIYORI_FETCH_ALLOW", "")
    return {item.strip().lower() for item in raw.split(",") if item.strip()}


def host_is_allowlisted(host: str) -> bool:
    """Exact host match only: allowing a name does not allow its subdomains."""
    host = (host or "").lower().strip(".")
    return bool(host) and host in _allowlist()


def _resolve_any(host: str, port: int) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise DestinationBlocked(f"cannot resolve {host}: {exc}") from exc
    addresses = [info[4][0] for info in infos]
    if not addresses:
        raise DestinationBlocked(f"no addresses for {host}")
    return addresses


def resolve_public(host: str, port: int) -> str:
    """Resolve a host and return one public address, or refuse.

    Every answer is checked: one blocked address rejects the whole name, so a
    dual-answer DNS trick cannot smuggle a private address through.
    """
    addresses = _resolve_any(host, port)
    for address in addresses:
        if not ip_is_public(address):
            raise DestinationBlocked(f"{host} resolves to a non-public address")
    return addresses[0]


def _destination(host: str, port: int) -> tuple[str, bool]:
    """Pick the concrete address to connect to. Returns (address, allowlisted).

    An allowlisted hostname may resolve to private, loopback or link-local space;
    anything else must resolve to public addresses only. The address is always a
    literal, so the HTTP client has nothing left to resolve later.
    """
    allow = host_is_allowlisted(host)
    if _is_literal_ip(host):
        if not allow and not ip_is_public(host):
            raise DestinationBlocked(f"{host} is not a public address")
        return host, allow
    if allow:
        return _resolve_any(host, port)[0], True
    return resolve_public(host, port), False


def _host_header(host: str, port: int, scheme: str) -> str:
    default = (scheme == "https" and port == 443) or (scheme == "http" and port == 80)
    return host if default else f"{host}:{port}"


def _pinned_url(parts: Any, address: str, port: int) -> str:
    host = f"[{address}]" if ":" in address else address
    netloc = f"{host}:{port}"
    return urlunsplit((parts.scheme, netloc, parts.path or "/", parts.query, ""))


def guarded_get(url: str, max_bytes: int = 512_000, timeout: float = 30.0,
                user_agent: str = "Mozilla/5.0 miyori-agent") -> dict[str, Any]:
    """GET a URL with destination pinning, redirect re-validation and a byte cap.

    Returns {"ok", "status", "url", "text"} or {"ok": False, "error"}.
    """
    current = url
    headers = {"User-Agent": user_agent, "Accept": "*/*"}
    with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False) as client:
        for hop in range(MAX_REDIRECTS + 1):
            parts = urlsplit(current)
            if parts.scheme not in ("http", "https"):
                return {"ok": False, "error": f"scheme not allowed: {parts.scheme or '(none)'}"}
            host = parts.hostname
            if not host:
                return {"ok": False, "error": "no host in URL"}
            port = parts.port or (443 if parts.scheme == "https" else 80)
            try:
                address, _allow = _destination(host, port)
            except DestinationBlocked as exc:
                return {"ok": False, "error": f"destination blocked: {exc}"}

            target = _pinned_url(parts, address, port)
            hop_headers = dict(headers)
            hop_headers["Host"] = _host_header(host, port, parts.scheme)
            extensions = {"sni_hostname": host} if parts.scheme == "https" else {}
            try:
                response = client.get(target, headers=hop_headers, extensions=extensions)
            except httpx.HTTPError as exc:
                return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

            if response.is_redirect and response.headers.get("location"):
                current = urljoin(current, response.headers["location"])
                continue
            body = response.content[:max_bytes]
            encoding = response.encoding or "utf-8"
            return {"ok": response.status_code < 400, "status": response.status_code,
                    "url": str(response.url), "text": body.decode(encoding, "replace"),
                    "final_url": current,
                    "content_type": response.headers.get("content-type", "")}
        return {"ok": False, "error": f"more than {MAX_REDIRECTS} redirects"}


def _is_literal_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False
