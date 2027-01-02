import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from gateway import gateway


@pytest.mark.parametrize("interval", [0, 1, 4], ids=["fast", "active", "idle"])
def test_http_upload_idle_timeout_tracks_both_directions(monkeypatch, interval):
    async def exercise():
        loop = asyncio.get_running_loop()
        clock = loop.time
        offset = 0
        monkeypatch.setattr(loop, "time", lambda: clock() + offset)
        monkeypatch.setattr(gateway, "IDLE_TIMEOUT", 3.0)
        reader, upstream = asyncio.StreamReader(), asyncio.StreamReader()
        client, server = Mock(spec=asyncio.StreamWriter), Mock(spec=asyncio.StreamWriter)
        client.get_extra_info.return_value = ("127.0.0.1", 1234)
        monkeypatch.setattr(asyncio, "open_connection", AsyncMock(return_value=(upstream, server)))
        reader.feed_data(b"POST /agent/upload HTTP/1.1\r\nHost: test\r\nContent-Length: 6\r\n\r\n")
        upload = bytearray()
        response = b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n"

        def send_byte():
            nonlocal offset
            # Advance the actual timer queue without sleeping between chunks.
            offset += interval
            loop.call_soon(reader.feed_data, b"x")

        def receive(chunk):
            if chunk == b"x":
                upload.extend(chunk)
            if len(upload) == 6:
                upstream.feed_data(response)
                upstream.feed_eof()
            else:
                loop.call_soon(send_byte)

        server.write.side_effect = receive
        await asyncio.wait_for(gateway._handle_acquired(reader, client), timeout=30)
        client.close.assert_called_once()
        server.close.assert_called_once()
        if interval < gateway.IDLE_TIMEOUT:
            assert upload == b"xxxxxx"
            client.write.assert_called_once_with(response)
        else:
            client.write.assert_not_called()

    asyncio.run(exercise())


def test_known_prefixes_route_to_backends():
    backend, path = gateway.route("/hub/api/state")
    assert backend == gateway.HUB
    assert path == "/api/state"


def test_bare_prefix_becomes_root():
    backend, path = gateway.route("/agent")
    assert backend == gateway.AGENT
    assert path == "/"


def test_query_string_keeps_prefix_match():
    backend, path = gateway.route("/hub?x=1")
    assert backend == gateway.HUB
    assert path == "/?x=1"


def test_everything_else_goes_to_frontend():
    backend, path = gateway.route("/v1/chat/completions")
    assert backend == gateway.FRONTEND
    assert path == "/v1/chat/completions"


def test_lookalike_prefix_is_not_matched():
    backend, path = gateway.route("/hubris")
    assert backend == gateway.FRONTEND
    assert path == "/hubris"


def test_rewrite_get_drops_keepalive_headers():
    raw = (b"GET /hub/api HTTP/1.1\r\nHost: x\r\nConnection: keep-alive\r\n"
           b"Accept: */*\r\n\r\n")
    header, backend = gateway.rewrite(raw)
    assert backend == gateway.HUB
    assert b"GET /api HTTP/1.1" in header
    assert b"Connection: close" in header
    assert b"keep-alive" not in header.lower()


def test_rewrite_passes_websocket_upgrade_through():
    raw = (b"GET /agent/ws HTTP/1.1\r\nHost: x\r\nConnection: Upgrade\r\n"
           b"Upgrade: websocket\r\n\r\n")
    header, backend = gateway.rewrite(raw)
    assert backend == gateway.AGENT
    assert b"Upgrade: websocket" in header
    assert b"Connection: close" not in header


def test_rewrite_rejects_garbage():
    assert gateway.rewrite(b"not-http\r\n\r\n") is None


def test_grafana_subpath_routes_without_stripping_prefix():
    backend, path = gateway.route("/grafana/api/health?orgId=1")
    assert backend == gateway.GRAFANA
    assert path == "/grafana/api/health?orgId=1"
    backend2, path2 = gateway.route("/grafana")
    assert backend2 == gateway.GRAFANA
    assert path2 == "/grafana"
