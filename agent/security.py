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

from collections import deque
import ipaddress
import math
import os
import socket
import threading
import time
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


# ---------------------------------------------------------------- auth rate limit

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost", "local", "testclient"})


def _client_ip(request: Request) -> str:
    client = getattr(request, "client", None)
    host = (getattr(client, "host", "") if client else "" or "local").strip().lower()
    # Trust X-Forwarded-For only when the direct peer is loopback (gateway / reverse proxy).
    # Read rightmost valid IP by default so client-prepended entries cannot spoof the rate limiter.
    if host in ("127.0.0.1", "::1", "localhost"):
        raw_xff = request.headers.get("x-forwarded-for") or ""
        parts = raw_xff.split(",")
        ordered = parts if _truthy(os.environ.get("MIYORI_XFF_FIRST")) else reversed(parts)
        for part in ordered:
            cand = part.strip()
            if not cand:
                continue
            try:
                return str(ipaddress.ip_address(cand)).lower()
            except ValueError:
                continue
    return host or "local"


class AuthRateLimiter:
    """Bounded sliding-window failed-authentication limiter (zero external deps)."""

    MAX_BUCKETS = 4096

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def _limits(self) -> tuple[int, float]:
        max_fail = max(1, int(os.environ.get("MIYORI_AUTH_MAX_FAILURES", "8")))
        window_s = max(1.0, float(os.environ.get("MIYORI_AUTH_WINDOW_S", "60")))
        return max_fail, window_s

    @staticmethod
    def _ip_cap(ip: str, uname: str, max_fail: int) -> int:
        # Shared loopback tunnels multiplex multiple users; keep per-username buckets strict
        # while giving the shared loopback IP bucket headroom when a username is supplied.
        if uname and ip in _LOOPBACK_HOSTS:
            return max_fail * 8
        return max_fail * 2

    def _prune_key(self, key: str, cutoff: float) -> deque[float] | None:
        q = self._buckets.get(key)
        if not q:
            return None
        while q and q[0] <= cutoff:
            q.popleft()
        if not q:
            self._buckets.pop(key, None)
            return None
        return q

    def check(self, request: Request, username: str = "") -> None:
        max_fail, window_s = self._limits()
        now = time.monotonic()
        cutoff = now - window_s
        ip = _client_ip(request)
        uname = (username or "").strip().lower()[:48]
        ip_cap = self._ip_cap(ip, uname, max_fail)
        checks: list[tuple[str, int]] = [(f"u:{ip}:{uname}", max_fail), (f"ip:{ip}", ip_cap)]
        if uname and not uname.startswith("tok:"):
            checks.append((f"ug:{uname}", max_fail * 4))
        with self._lock:
            for key, cap in checks:
                q = self._prune_key(key, cutoff)
                if q and len(q) >= cap:
                    retry = max(1, int(math.ceil(window_s - (now - q[0]))))
                    raise HTTPException(
                        429,
                        f"too many failed authentication attempts; retry in {retry}s",
                        headers={"Retry-After": str(retry)},
                    )

    def record_failure(self, request: Request, username: str = "") -> None:
        _, window_s = self._limits()
        now = time.monotonic()
        cutoff = now - window_s
        ip = _client_ip(request)
        uname = (username or "").strip().lower()[:48]
        keys = [f"u:{ip}:{uname}", f"ip:{ip}"]
        if uname and not uname.startswith("tok:"):
            keys.append(f"ug:{uname}")
        with self._lock:
            if len(self._buckets) >= 2048:
                for k in list(self._buckets.keys()):
                    self._prune_key(k, cutoff)
            while len(self._buckets) >= self.MAX_BUCKETS:
                self._buckets.pop(next(iter(self._buckets)))
            for key in keys:
                q = self._buckets.setdefault(key, deque())
                while q and q[0] <= cutoff:
                    q.popleft()
                q.append(now)

    def record_success(self, request: Request, username: str = "") -> None:
        ip = _client_ip(request)
        uname = (username or "").strip().lower()[:48]
        with self._lock:
            self._buckets.pop(f"u:{ip}:{uname}", None)

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


auth_limiter = AuthRateLimiter()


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
    return address.is_global and not (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
    )


_CLOUD_METADATA_HOSTS = frozenset({
    "metadata.google.internal",
    "metadata.goog",
    "metadata",
    "instance-data",
})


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
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return bool(addr.is_loopback or (addr.is_private and not addr.is_link_local))


def validate_provider_base_url(url: str) -> str:
    """Validate an admin-configured provider base URL (blocks metadata/link-local/non-HTTP)."""
    clean = (url or "").strip().rstrip("/")
    try:
        parts = urlsplit(clean)
    except ValueError as exc:
        raise ValueError("invalid base URL") from exc
    if parts.scheme.lower() not in ("http", "https"):
        raise ValueError("base URL must start with http:// or https://")
    host = (parts.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise ValueError("base URL must include a hostname")
    if host in _CLOUD_METADATA_HOSTS or host == "100.100.100.200":
        raise ValueError(f"provider base host is not allowed: {host}")
    if _is_literal_ip(host):
        addr = ipaddress.ip_address(host)
        if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
            addr = addr.ipv4_mapped
        if (
            addr.is_link_local
            or addr.is_multicast
            or addr.is_unspecified
            or str(addr) == "100.100.100.200"
        ):
            raise ValueError(f"provider base host is not allowed: {host}")
    return clean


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
                if hasattr(client, "stream"):
                    with client.stream("GET", target, headers=hop_headers, extensions=extensions) as response:
                        if response.is_redirect and response.headers.get("location"):
                            current = urljoin(current, response.headers["location"])
                            continue
                        chunks: list[bytes] = []
                        collected = 0
                        for chunk in response.iter_bytes():
                            if not chunk:
                                continue
                            take = chunk[: max(0, max_bytes - collected)]
                            if take:
                                chunks.append(take)
                                collected += len(take)
                            if collected >= max_bytes:
                                break
                        body = b"".join(chunks)
                        encoding = response.encoding or "utf-8"
                        status_code = response.status_code
                        resp_url = str(response.url)
                        ctype = response.headers.get("content-type", "")
                else:
                    response = client.get(target, headers=hop_headers, extensions=extensions)
                    if response.is_redirect and response.headers.get("location"):
                        current = urljoin(current, response.headers["location"])
                        continue
                    body = (response.content or b"")[:max_bytes]
                    encoding = response.encoding or "utf-8"
                    status_code = response.status_code
                    resp_url = str(response.url)
                    ctype = response.headers.get("content-type", "")
            except httpx.HTTPError as exc:
                return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

            return {"ok": status_code < 400, "status": status_code,
                    "url": resp_url, "text": body.decode(encoding, "replace"),
                    "final_url": current,
                    "content_type": ctype}
        return {"ok": False, "error": f"more than {MAX_REDIRECTS} redirects"}


def _is_literal_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False
