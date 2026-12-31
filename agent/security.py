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
import http.cookiejar
import ipaddress
import math
import os
import socket
import threading
import time
from typing import Any
from urllib.parse import urljoin, urlsplit, urlunsplit
import zlib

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


def _header_values(headers: Any, name: str) -> list[str]:
    """Return all non-empty values for a header name (supports Starlette Headers and plain dicts)."""
    if headers is None:
        return []
    getlist = getattr(headers, "getlist", None)
    if callable(getlist):
        return [str(v) for v in getlist(name) if v]
    if hasattr(headers, "get"):
        single = headers.get(name)
        if single:
            return [str(single)]
        if isinstance(headers, dict):
            lname = name.lower()
            return [str(v) for k, v in headers.items() if str(k).lower() == lname and v]
    return []


def _normalize_ip_str(raw: str) -> str:
    try:
        addr = ipaddress.ip_address(raw)
    except ValueError:
        return raw
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return str(addr).lower()


def _is_loopback_host(host: str | None) -> bool:
    clean = (host or "").strip().lower()
    if not clean:
        return False
    if clean == "localhost":
        return True
    try:
        addr = ipaddress.ip_address(clean)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return bool(addr.is_loopback)


def _client_ip(request: Request) -> str:
    client = getattr(request, "client", None)
    host = (getattr(client, "host", None) or "").strip().lower()
    # Trust X-Forwarded-For only when the direct peer is loopback (gateway / reverse proxy).
    # Read rightmost valid IP across all header lines by default so client-prepended entries cannot spoof the limiter.
    if _is_loopback_host(host):
        raw_vals = _header_values(getattr(request, "headers", None), "x-forwarded-for")
        parts = ",".join(raw_vals).split(",") if raw_vals else []
        ordered = parts if _truthy(os.environ.get("MIYORI_XFF_FIRST")) else reversed(parts)
        for part in ordered:
            cand = part.strip()
            if not cand:
                continue
            try:
                addr = ipaddress.ip_address(cand)
                if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
                    addr = addr.ipv4_mapped
                return str(addr).lower()
            except ValueError:
                continue
    return _normalize_ip_str(host) if host else "local"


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
        # while giving the shared loopback IP bucket consistent headroom matching _bucket_cap.
        _ = uname
        if _is_loopback_host(ip) or ip in _LOOPBACK_HOSTS:
            return max_fail * 8
        return max_fail * 2

    def _bucket_cap(self, key: str, max_fail: int) -> int:
        if key.startswith("ug:"):
            return max_fail * 4
        if key.startswith("ip:"):
            ip_part = key[3:]
            if _is_loopback_host(ip_part) or ip_part in _LOOPBACK_HOSTS:
                return max_fail * 8
            return max_fail * 2
        return max_fail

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

    def _prune_all(self, cutoff: float) -> None:
        for k in list(self._buckets.keys()):
            self._prune_key(k, cutoff)

    def _evict_lowest_unlocked(self, max_fail: int) -> bool:
        victim_key: str | None = None
        victim_rank: tuple[int, float] | None = None
        for k, q in self._buckets.items():
            if len(q) >= self._bucket_cap(k, max_fail):
                continue
            rank = (len(q), q[-1] if q else 0.0)
            if victim_rank is None or rank < victim_rank:
                victim_rank = rank
                victim_key = k
        if victim_key is None:
            return False
        self._buckets.pop(victim_key, None)
        return True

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
            if len(self._buckets) >= self.MAX_BUCKETS:
                self._prune_all(cutoff)
                if len(self._buckets) >= self.MAX_BUCKETS and all(
                    len(q) >= self._bucket_cap(k, max_fail) for k, q in self._buckets.items()
                ):
                    earliest = min((q[0] for q in self._buckets.values() if q), default=now)
                    retry = max(1, int(math.ceil(window_s - (now - earliest))))
                    raise HTTPException(
                        429,
                        f"too many failed authentication attempts; retry in {retry}s",
                        headers={"Retry-After": str(retry)},
                    )

    def record_failure(self, request: Request, username: str = "") -> None:
        max_fail, window_s = self._limits()
        now = time.monotonic()
        cutoff = now - window_s
        ip = _client_ip(request)
        uname = (username or "").strip().lower()[:48]
        keys = [f"u:{ip}:{uname}", f"ip:{ip}"]
        if uname and not uname.startswith("tok:"):
            keys.append(f"ug:{uname}")
        with self._lock:
            if len(self._buckets) >= min(2048, self.MAX_BUCKETS):
                self._prune_all(cutoff)
            for key in keys:
                q = self._buckets.get(key)
                if q is None:
                    if len(self._buckets) >= self.MAX_BUCKETS:
                        self._prune_all(cutoff)
                    if len(self._buckets) >= self.MAX_BUCKETS and not self._evict_lowest_unlocked(max_fail):
                        # All slots are occupied by active locked buckets; fail closed without dropping locks.
                        continue
                    q = deque()
                    self._buckets[key] = q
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


_NAT64_NETS = (
    ipaddress.ip_network("64:ff9b::/96"),
    ipaddress.ip_network("64:ff9b:1::/48"),
)


def _ip_addr_is_public(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(address, ipaddress.IPv6Address):
        if any(address in net for net in _NAT64_NETS):
            return False
        if address.ipv4_mapped is not None:
            return _ip_addr_is_public(address.ipv4_mapped)
        if address.sixtofour is not None and not _ip_addr_is_public(address.sixtofour):
            return False
        if address.teredo is not None:
            server, client = address.teredo
            if not (_ip_addr_is_public(server) and _ip_addr_is_public(client)):
                return False
    return bool(
        address.is_global
        and not (
            address.is_private
            or address.is_loopback
            or address.is_link_local
            or address.is_multicast
            or address.is_reserved
            or address.is_unspecified
        )
    )


def ip_is_public(value: str) -> bool:
    """False for anything that is not a routable public unicast address."""
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    return _ip_addr_is_public(address)


_CLOUD_METADATA_HOSTS = frozenset({
    "metadata.google.internal",
    "metadata.goog",
    "metadata",
    "instance-data",
})
_BLOCKED_METADATA_IPS = frozenset({"100.100.100.200", "fd00:ec2::254"})


def _parse_noncanonical_ipv4(host: str) -> ipaddress.IPv4Address | None:
    """Parse decimal, hex, octal, or shorthand IPv4 literals rejected by ipaddress.ip_address."""
    if not host or ":" in host:
        return None
    parts = host.split(".")
    if not (1 <= len(parts) <= 4):
        return None
    nums: list[int] = []
    for part in parts:
        if not part or not part.isascii():
            return None
        low = part.lower()
        try:
            if low.startswith("0x"):
                if len(low) <= 2 or not all(c in "0123456789abcdef" for c in low[2:]):
                    return None
                val = int(low, 16)
            elif low.startswith("0") and len(low) > 1:
                if not all(c in "01234567" for c in low):
                    return None
                val = int(low, 8)
            else:
                if not low.isdigit():
                    return None
                val = int(low, 10)
        except ValueError:
            return None
        nums.append(val)
    n = len(nums)
    if n == 1:
        if not (0 <= nums[0] <= 0xFFFFFFFF):
            return None
        packed = nums[0]
    elif n == 2:
        if not (0 <= nums[0] <= 0xFF and 0 <= nums[1] <= 0xFFFFFF):
            return None
        packed = (nums[0] << 24) | nums[1]
    elif n == 3:
        if not (0 <= nums[0] <= 0xFF and 0 <= nums[1] <= 0xFF and 0 <= nums[2] <= 0xFFFF):
            return None
        packed = (nums[0] << 24) | (nums[1] << 16) | nums[2]
    else:
        if any(not (0 <= x <= 0xFF) for x in nums):
            return None
        packed = (nums[0] << 24) | (nums[1] << 16) | (nums[2] << 8) | nums[3]
    return ipaddress.IPv4Address(packed)


def _is_blocked_provider_ip(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(addr, ipaddress.IPv6Address):
        if any(addr in net for net in _NAT64_NETS):
            return True
        if str(addr).lower() in _BLOCKED_METADATA_IPS:
            return True
        if addr.ipv4_mapped is not None:
            return _is_blocked_provider_ip(addr.ipv4_mapped)
        if addr.sixtofour is not None and _is_blocked_provider_ip(addr.sixtofour):
            return True
        if addr.teredo is not None:
            server, client = addr.teredo
            if _is_blocked_provider_ip(server) or _is_blocked_provider_ip(client):
                return True
    if str(addr).lower() in _BLOCKED_METADATA_IPS:
        return True
    return bool(addr.is_link_local or addr.is_multicast or addr.is_unspecified)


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
        port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
    except ValueError as exc:
        raise ValueError("invalid base URL") from exc
    if parts.scheme.lower() not in ("http", "https"):
        raise ValueError("base URL must start with http:// or https://")
    host = (parts.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise ValueError("base URL must include a hostname")
    if host in _CLOUD_METADATA_HOSTS or host in _BLOCKED_METADATA_IPS:
        raise ValueError(f"provider base host is not allowed: {host}")
    if _is_literal_ip(host):
        addr = ipaddress.ip_address(host)
        if _is_blocked_provider_ip(addr):
            raise ValueError(f"provider base host is not allowed: {host}")
        return clean
    noncanon = _parse_noncanonical_ipv4(host)
    if noncanon is not None:
        raise ValueError(f"non-canonical IP literal is not allowed: {host}")
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        infos = []
    for info in infos:
        raw_ip = str(info[4][0])
        try:
            addr = ipaddress.ip_address(raw_ip)
        except ValueError:
            continue
        if _is_blocked_provider_ip(addr):
            raise ValueError(f"provider base host resolves to blocked address: {host}")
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
            try:
                parts = urlsplit(current)
                port = parts.port or (443 if parts.scheme == "https" else 80)
            except ValueError as exc:
                return {"ok": False, "error": f"invalid URL: {exc}"}
            if parts.scheme not in ("http", "https"):
                return {"ok": False, "error": f"scheme not allowed: {parts.scheme or '(none)'}"}
            host = parts.hostname
            if not host:
                return {"ok": False, "error": "no host in URL"}
            try:
                address, _allow = _destination(host, port)
            except DestinationBlocked as exc:
                return {"ok": False, "error": f"destination blocked: {exc}"}

            target = _pinned_url(parts, address, port)
            eff_max_bytes = max(1024, min(int(max_bytes or 65536), 4 * 1024 * 1024))
            hop_headers = dict(headers)
            hop_headers["Host"] = _host_header(host, port, parts.scheme)
            hop_headers.setdefault("Accept-Encoding", "identity")
            extensions = {"sni_hostname": host} if parts.scheme == "https" else {}
            try:
                if hasattr(client, "stream"):
                    with client.stream("GET", target, headers=hop_headers, extensions=extensions) as response:
                        if response.is_redirect and response.headers.get("location"):
                            current = urljoin(current, response.headers["location"])
                            continue
                        cenc = (response.headers.get("content-encoding") or "").strip().lower()
                        chunks: list[bytes] = []
                        collected = 0
                        if cenc in ("gzip", "x-gzip", "deflate") and hasattr(response, "iter_raw"):
                            wbits = (16 + zlib.MAX_WBITS) if "gzip" in cenc else zlib.MAX_WBITS
                            decomp = zlib.decompressobj(wbits)
                            raw_read = 0
                            first_chunk = True
                            try:
                                for raw_chunk in response.iter_raw():
                                    if not raw_chunk:
                                        continue
                                    raw_read += len(raw_chunk)
                                    room = eff_max_bytes - collected
                                    if room <= 0:
                                        break
                                    try:
                                        out_part = decomp.decompress(raw_chunk, room)
                                    except zlib.error:
                                        if first_chunk and cenc == "deflate":
                                            decomp = zlib.decompressobj(-zlib.MAX_WBITS)
                                            out_part = decomp.decompress(raw_chunk, room)
                                        else:
                                            raise
                                    first_chunk = False
                                    if out_part:
                                        take = out_part[:room]
                                        chunks.append(take)
                                        collected += len(take)
                                    if collected >= eff_max_bytes or raw_read >= eff_max_bytes:
                                        break
                                room = eff_max_bytes - collected
                                if room > 0:
                                    tail_part = decomp.flush(room)[:room]
                                    if tail_part:
                                        chunks.append(tail_part)
                                        collected += len(tail_part)
                            except zlib.error as exc:
                                return {"ok": False, "error": f"invalid compressed body: {exc}"}
                        elif cenc and cenc != "identity" and hasattr(response, "iter_raw"):
                            return {"ok": False, "error": f"unsupported content-encoding: {cenc}"}
                        else:
                            for chunk in response.iter_bytes():
                                if not chunk:
                                    continue
                                take = chunk[: max(0, eff_max_bytes - collected)]
                                if take:
                                    chunks.append(take)
                                    collected += len(take)
                                if collected >= eff_max_bytes:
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
                    body = (response.content or b"")[:eff_max_bytes]
                    encoding = response.encoding or "utf-8"
                    status_code = response.status_code
                    resp_url = str(response.url)
                    ctype = response.headers.get("content-type", "")
            except httpx.HTTPError as exc:
                return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

            return {"ok": status_code < 400, "status": status_code,
                    "url": resp_url, "text": _decode_http_body(body, encoding),
                    "final_url": current,
                    "content_type": ctype}
        return {"ok": False, "error": f"more than {MAX_REDIRECTS} redirects"}


_CHARSET_ALIASES = {
    "win-1251": "cp1251",
    "windows-1251": "cp1251",
    "win1251": "cp1251",
    "win-1252": "cp1252",
    "utf8": "utf-8",
}


def _decode_http_body(body: bytes, encoding: str | None) -> str:
    enc = (encoding or "utf-8").strip().strip('"').strip("'").lower()
    enc = _CHARSET_ALIASES.get(enc, enc or "utf-8")
    try:
        return body.decode(enc, "replace")
    except (LookupError, UnicodeDecodeError):
        return body.decode("utf-8", "replace")


def _is_literal_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


class _NoopCookiePolicy(http.cookiejar.DefaultCookiePolicy):
    def set_ok(self, cookie: Any, request: Any) -> bool:
        return False

    def return_ok(self, cookie: Any, request: Any) -> bool:
        return False


def noop_cookie_jar() -> http.cookiejar.CookieJar:
    """Return a CookieJar that never stores or replays cookies across pooled clients."""
    return http.cookiejar.CookieJar(policy=_NoopCookiePolicy())
