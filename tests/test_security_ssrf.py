"""SSRF protection for the outbound fetch tool."""
import os

import pytest


def test_public_addresses_pass():
    from agent.security import ip_is_public

    assert ip_is_public("8.8.8.8") is True
    assert ip_is_public("1.1.1.1") is True
    assert ip_is_public("2606:4700:4700::1111") is True


@pytest.mark.parametrize("address", [
    "127.0.0.1", "127.1.2.3", "10.0.0.5", "172.16.4.4", "192.168.1.10",
    "169.254.169.254", "0.0.0.0", "224.0.0.1", "240.0.0.1",
])
def test_blocked_ipv4(address):
    from agent.security import ip_is_public

    assert ip_is_public(address) is False


@pytest.mark.parametrize("address", [
    "::1", "fe80::1", "fc00::1", "ff02::1", "::ffff:127.0.0.1", "::ffff:10.0.0.1",
])
def test_blocked_ipv6_and_mapped(address):
    from agent.security import ip_is_public

    assert ip_is_public(address) is False


def test_resolve_rejects_when_any_answer_is_private(monkeypatch):
    from agent import security

    def fake_getaddrinfo(host, port, **kwargs):
        return [(2, 1, 6, "", ("93.184.216.34", port)),
                (2, 1, 6, "", ("127.0.0.1", port))]

    monkeypatch.setattr(security.socket, "getaddrinfo", fake_getaddrinfo)
    with pytest.raises(security.DestinationBlocked):
        security.resolve_public("example.com", 80)


def test_resolve_rejects_unresolvable(monkeypatch):
    from agent import security

    def fail(host, port, **kwargs):
        raise security.socket.gaierror("no such host")

    monkeypatch.setattr(security.socket, "getaddrinfo", fail)
    with pytest.raises(security.DestinationBlocked):
        security.resolve_public("nothing.invalid", 80)


def test_resolve_returns_public_address(monkeypatch):
    from agent import security

    monkeypatch.setattr(security.socket, "getaddrinfo",
                        lambda host, port, **kw: [(2, 1, 6, "", ("93.184.216.34", port))])
    assert security.resolve_public("example.com", 80) == "93.184.216.34"


def test_allowlist_is_an_exact_host_match(monkeypatch):
    from agent import security

    monkeypatch.setenv("MIYORI_FETCH_ALLOW", "internal.example, 10.0.0.5")
    assert security.host_is_allowlisted("internal.example") is True
    assert security.host_is_allowlisted("api.internal.example") is False
    assert security.host_is_allowlisted("example") is False


def test_fetch_refuses_private_destination(monkeypatch):
    from agent import security, tools

    monkeypatch.delenv("MIYORI_FETCH_ALLOW", raising=False)
    def blocked(host, port):
        raise security.DestinationBlocked(f"{host} resolves to a non-public address")

    monkeypatch.setattr(security, "resolve_public", blocked)
    result = tools.http_fetch("http://127.0.0.1:8003/v1/models")
    assert result["ok"] is False
    assert "destination blocked" in result["error"]


def test_fetch_refuses_non_http_scheme():
    from agent import tools

    result = tools.http_fetch("file:///etc/passwd")
    assert result["ok"] is False
    assert "scheme not allowed" in result["error"]


class _FakeResponse:
    def __init__(self, status, headers=None, content=b"", url=""):
        self.status_code = status
        self.headers = headers or {}
        self.content = content
        self.encoding = "utf-8"
        self.url = url

    @property
    def is_redirect(self):
        return 300 <= self.status_code < 400

    def __getitem__(self, key):
        return self.headers[key]

    def get(self, key, default=None):
        return self.headers.get(key, default)


class _FakeClient:
    calls = []

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, url, headers=None, extensions=None):
        _FakeClient.calls.append({"url": url, "headers": dict(headers or {}),
                                  "extensions": dict(extensions or {})})
        if len(_FakeClient.calls) == 1:
            return _FakeResponse(302, {"location": "http://example.com/final"}, url=url)
        return _FakeResponse(200, {"content-type": "text/plain"}, b"ok", url=url)


def test_redirects_are_revalidated_and_pinned(monkeypatch):
    from agent import security

    calls = []
    monkeypatch.setattr(security.httpx, "Client", _FakeClient)
    _FakeClient.calls = []
    monkeypatch.setattr(security, "resolve_public",
                        lambda host, port: calls.append(host) or "93.184.216.34")

    result = security.guarded_get("http://example.com/start")

    assert result["ok"] is True
    assert result["text"] == "ok"
    assert calls == ["example.com", "example.com"], "each redirect hop must be resolved again"
    assert all(c["url"].startswith("http://93.184.216.34") for c in _FakeClient.calls)
    assert _FakeClient.calls[0]["headers"]["Host"] == "example.com"
    assert _FakeClient.calls[0]["extensions"] == {}
    assert result["final_url"] == "http://example.com/final"


def test_https_pins_sni_to_the_hostname(monkeypatch):
    from agent import security

    monkeypatch.setattr(security.httpx, "Client", _FakeClient)
    _FakeClient.calls = []
    monkeypatch.setattr(security, "resolve_public", lambda host, port: "93.184.216.34")

    result = security.guarded_get("https://example.com/")

    assert result["status"] == 200
    assert _FakeClient.calls[0]["extensions"]["sni_hostname"] == "example.com"
    assert _FakeClient.calls[0]["url"].startswith("https://93.184.216.34:443")


def test_redirect_loop_is_bounded(monkeypatch):
    from agent import security

    class Loop(_FakeClient):
        def get(self, url, headers=None, extensions=None):
            return _FakeResponse(302, {"location": "http://example.com/again"}, url=url)

    monkeypatch.setattr(security.httpx, "Client", Loop)
    monkeypatch.setattr(security, "resolve_public", lambda host, port: "93.184.216.34")
    result = security.guarded_get("http://example.com/")
    assert result["ok"] is False
    assert "redirects" in result["error"]

# ---------------------------------------------------------------- allowlist

def _fake_dns(monkeypatch, mapping):
    from agent import security
    import socket as real_socket

    real = real_socket.getaddrinfo

    def fake(*args, **kwargs):
        host = args[0] if args else kwargs.get("host")
        port = args[1] if len(args) > 1 else kwargs.get("port", 0)
        if host in mapping:
            address = mapping[host]
            family = real_socket.AF_INET6 if ":" in address else real_socket.AF_INET
            sockaddr = (address, port, 0, 0) if family == real_socket.AF_INET6 else (address, port)
            return [(family, real_socket.SOCK_STREAM, 6, "", sockaddr)]
        return real(*args, **kwargs)

    monkeypatch.setattr(security.socket, "getaddrinfo", fake)


def test_allowlisted_hostname_resolves_to_private_ipv4(monkeypatch):
    from agent import security

    monkeypatch.setenv("MIYORI_FETCH_ALLOW", "internal.example")
    _fake_dns(monkeypatch, {"internal.example": "10.1.2.3"})
    assert security._destination("internal.example", 80) == ("10.1.2.3", True)


def test_allowlisted_hostname_resolves_to_private_ipv6(monkeypatch):
    from agent import security

    monkeypatch.setenv("MIYORI_FETCH_ALLOW", "internal.example")
    _fake_dns(monkeypatch, {"internal.example": "fd00::5"})
    assert security._destination("internal.example", 80) == ("fd00::5", True)


def test_non_allowlisted_hostname_to_private_ip_is_blocked(monkeypatch):
    from agent import security

    monkeypatch.delenv("MIYORI_FETCH_ALLOW", raising=False)
    _fake_dns(monkeypatch, {"internal.example": "10.1.2.3"})
    with pytest.raises(security.DestinationBlocked):
        security._destination("internal.example", 80)


def test_allowlisted_hostname_redirect_to_unlisted_private_is_blocked(monkeypatch):
    from agent import security

    class RedirectToUnlisted(_FakeClient):
        def get(self, url, headers=None, extensions=None):
            _FakeClient.calls.append({"url": url, "headers": dict(headers or {}),
                                      "extensions": dict(extensions or {})})
            if len(_FakeClient.calls) == 1:
                return _FakeResponse(302, {"location": "http://second.test/next"}, url=url)
            return _FakeResponse(200, {"content-type": "text/plain"}, b"ok", url=url)

    monkeypatch.setenv("MIYORI_FETCH_ALLOW", "first.test")
    _fake_dns(monkeypatch, {"first.test": "10.0.0.1", "second.test": "10.0.0.2"})
    monkeypatch.setattr(security.httpx, "Client", RedirectToUnlisted)
    _FakeClient.calls = []

    result = security.guarded_get("http://first.test/start")

    assert result["ok"] is False
    assert "destination blocked" in result["error"]
    assert len(_FakeClient.calls) == 1, "the redirect must not inherit the allowlist"


class _StaticClient:
    calls = []

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, url, headers=None, extensions=None):
        _StaticClient.calls.append({"url": url, "headers": dict(headers or {}),
                                    "extensions": dict(extensions or {})})
        return _FakeResponse(200, {"content-type": "text/plain"}, b"ok", url=url)


def test_allowlisted_private_host_keeps_sni_and_host(monkeypatch):
    from agent import security

    monkeypatch.setenv("MIYORI_FETCH_ALLOW", "sec.test")
    _fake_dns(monkeypatch, {"sec.test": "10.0.0.7"})
    monkeypatch.setattr(security.httpx, "Client", _StaticClient)
    _StaticClient.calls = []

    result = security.guarded_get("https://sec.test/path")

    assert result["ok"] is True
    call = _StaticClient.calls[0]
    assert call["url"].startswith("https://10.0.0.7:443")
    assert call["headers"]["Host"] == "sec.test"
    assert call["extensions"]["sni_hostname"] == "sec.test"


def test_allowlisted_hostname_reaches_a_real_local_server(monkeypatch):
    """End to end: DNS says 127.0.0.1, the TCP connection must go exactly there."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from agent import security

    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen["host"] = self.headers.get("Host")
            seen["path"] = self.path
            body = b"local-ok"
            self.send_response(200)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setenv("MIYORI_FETCH_ALLOW", "miyori.test")
        _fake_dns(monkeypatch, {"miyori.test": "127.0.0.1"})
        result = security.guarded_get(f"http://miyori.test:{port}/probe")
    finally:
        server.shutdown()
        thread.join(timeout=3)

    assert result["ok"] is True
    assert result["text"] == "local-ok"
    assert seen["host"] == f"miyori.test:{port}"
    assert seen["path"] == "/probe"
