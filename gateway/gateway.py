"""Single entry point: route by path prefix to the services behind it.

  /hub/*    -> model board    (127.0.0.1:9443)
  /agent/*  -> agent daemon   (127.0.0.1:9444)
  anything  -> chat frontend  (127.0.0.1:8080)

Each request gets its own upstream connection and closes the client connection
after the response (Connection: close). Without that a browser can reuse a
keep-alive tunnel that was opened for a different prefix - the classic symptom
is `/hub/` landing in the chat frontend and answering {"detail":"Not Found"}.
WebSocket upgrades are passed through untouched, headers included.
"""
from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import sys

LISTEN_HOST = os.environ.get("MIYORI_GW_HOST", "127.0.0.1")
LISTEN_PORT = int(os.environ.get("MIYORI_GW_PORT", "8775"))
HUB = ("127.0.0.1", int(os.environ.get("MIYORI_GW_HUB_PORT", "9443")))
AGENT = ("127.0.0.1", int(os.environ.get("MIYORI_GW_AGENT_PORT", "9444")))
FRONTEND = ("127.0.0.1", int(os.environ.get("MIYORI_GW_FRONTEND_PORT", "8080")))
GRAFANA = ("127.0.0.1", int(os.environ.get("MIYORI_GW_GRAFANA_PORT", "3001")))
HEADER_TIMEOUT = float(os.environ.get("MIYORI_GW_HEADER_TIMEOUT", "30"))
ROUTES = (("/hub", HUB), ("/agent", AGENT))


def route(path: str) -> tuple[tuple[str, int], str]:
    if path == "/grafana" or path.startswith("/grafana/") or path.startswith("/grafana?"):
        return GRAFANA, path
    for prefix, backend in ROUTES:
        if path == prefix or path.startswith(prefix + "/") or path.startswith(prefix + "?"):
            stripped = path[len(prefix):] or "/"
            if not stripped.startswith("/"):
                stripped = "/" + stripped
            return backend, stripped
    return FRONTEND, path


def _is_websocket_upgrade(raw_headers: bytes) -> bool:
    for line in raw_headers.split(b"\r\n"):
        if b":" not in line:
            continue
        name, _, val = line.partition(b":")
        if name.strip().lower() == b"upgrade":
            tokens = {t.strip().lower() for t in val.split(b",")}
            if b"websocket" in tokens:
                return True
    return False


def rewrite(header: bytes, client_ip: str = "") -> tuple[bytes, tuple[str, int]] | None:
    try:
        first, _, rest = header.partition(b"\r\n")
        method, target, version = first.decode("latin-1").split(" ", 2)
    except ValueError:
        return None
    if not version.upper().startswith("HTTP/"):
        return None
    if not target.startswith("/"):
        target = "/" + target.split("://", 1)[-1].partition("/")[2]
    path, sep, query = target.partition("?")
    backend, new_path = route(path or "/")
    if sep:
        new_path += "?" + query
    lines = [f"{method} {new_path} {version}".encode("latin-1")]
    clean_ip = (client_ip or "").strip()

    # A WebSocket handshake must keep its Connection/Upgrade pair: uvicorn
    # answers 400 if the pair is broken. Pass the request through and let the
    # byte pump do the rest.
    if _is_websocket_upgrade(rest):
        for line in rest.split(b"\r\n"):
            if not line:
                continue
            name = line.split(b":", 1)[0].strip().lower()
            if clean_ip and name in (b"x-forwarded-for", b"x-real-ip"):
                continue
            lines.append(line)
        if clean_ip:
            lines.append(f"X-Forwarded-For: {clean_ip}".encode("latin-1"))
        return b"\r\n".join(lines) + b"\r\n\r\n", backend

    for line in rest.split(b"\r\n"):
        if not line:
            continue
        name = line.split(b":", 1)[0].strip().lower()
        if name in (b"connection", b"keep-alive", b"proxy-connection"):
            continue
        if clean_ip and name in (b"x-forwarded-for", b"x-real-ip"):
            continue
        lines.append(line)
    if clean_ip:
        lines.append(f"X-Forwarded-For: {clean_ip}".encode("latin-1"))
    lines.append(b"Connection: close")
    return b"\r\n".join(lines) + b"\r\n\r\n", backend


async def _close_writer(w: asyncio.StreamWriter) -> None:
    with contextlib.suppress(OSError, RuntimeError):
        w.close()
    with contextlib.suppress(OSError, RuntimeError, ConnectionError):
        await w.wait_closed()


async def pump(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
    try:
        while True:
            chunk = await src.read(65536)
            if not chunk:
                if dst.can_write_eof():
                    with contextlib.suppress(OSError, RuntimeError):
                        dst.write_eof()
                break
            dst.write(chunk)
            await dst.drain()
    except (ConnectionError, asyncio.CancelledError, OSError):
        pass


async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        header = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=HEADER_TIMEOUT)
    except (
        asyncio.IncompleteReadError,
        asyncio.LimitOverrunError,
        asyncio.TimeoutError,
        ConnectionError,
        OSError,
    ):
        await _close_writer(writer)
        return

    peer = writer.get_extra_info("peername")
    peer_ip = peer[0] if isinstance(peer, tuple) and peer else ""
    prepared = rewrite(header, client_ip=peer_ip)
    if prepared is None:
        with contextlib.suppress(OSError):
            writer.write(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
            await writer.drain()
        await _close_writer(writer)
        return
    new_header, backend = prepared
    is_ws = _is_websocket_upgrade(header.partition(b"\r\n")[2])

    try:
        up_reader, up_writer = await asyncio.wait_for(asyncio.open_connection(*backend), timeout=10)
    except (OSError, asyncio.TimeoutError):
        body = b"backend not running"
        with contextlib.suppress(OSError):
            writer.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: " +
                         str(len(body)).encode() + b"\r\n\r\n" + body)
            await writer.drain()
        await _close_writer(writer)
        return

    t_req: asyncio.Task[None] | None = None
    t_res: asyncio.Task[None] | None = None
    try:
        up_writer.write(new_header)
        await up_writer.drain()
        t_req = asyncio.create_task(pump(reader, up_writer))
        t_res = asyncio.create_task(pump(up_reader, writer))
        if is_ws:
            _, pending = await asyncio.wait({t_req, t_res}, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
        else:
            # Connection: close ends when upstream finishes the HTTP response;
            # cancel a lingering client upload pump instead of blocking forever.
            await t_res
            if not t_req.done():
                t_req.cancel()
                await asyncio.gather(t_req, return_exceptions=True)
    finally:
        for task in (t_req, t_res):
            if task and not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        await _close_writer(up_writer)
        await _close_writer(writer)


async def main() -> None:
    server = await asyncio.start_server(handle, LISTEN_HOST, LISTEN_PORT, backlog=512)
    print(f"gateway {LISTEN_HOST}:{LISTEN_PORT} -> hub {HUB[1]}, agent {AGENT[1]}, "
          f"frontend {FRONTEND[1]}", flush=True)
    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            asyncio.get_running_loop().add_signal_handler(sig, stop.set)
        except (NotImplementedError, AttributeError):
            pass
    async with server:
        await stop.wait()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(0)
