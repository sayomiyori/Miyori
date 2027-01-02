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
import ipaddress
import os
import signal
import sys
import weakref
from pathlib import Path

try:
    from models.net_utils import is_loopback_ip as _is_loopback_ip
except ImportError:  # running directly as `python gateway/gateway.py` under systemd
    _REPO_ROOT = str(Path(__file__).resolve().parents[1])
    if _REPO_ROOT not in sys.path:
        sys.path.insert(0, _REPO_ROOT)
    from models.net_utils import is_loopback_ip as _is_loopback_ip

LISTEN_HOST = os.environ.get("MIYORI_GW_HOST", "127.0.0.1")
LISTEN_PORT = int(os.environ.get("MIYORI_GW_PORT", "8775"))
HUB = ("127.0.0.1", int(os.environ.get("MIYORI_GW_HUB_PORT", "9443")))
AGENT = ("127.0.0.1", int(os.environ.get("MIYORI_GW_AGENT_PORT", "9444")))
FRONTEND = ("127.0.0.1", int(os.environ.get("MIYORI_GW_FRONTEND_PORT", "8080")))
GRAFANA = ("127.0.0.1", int(os.environ.get("MIYORI_GW_GRAFANA_PORT", "3001")))
HEADER_TIMEOUT = float(os.environ.get("MIYORI_GW_HEADER_TIMEOUT", "30"))
IDLE_TIMEOUT = float(os.environ.get("MIYORI_GW_IDLE_TIMEOUT", "600"))
WRITE_TIMEOUT = max(0.05, float(os.environ.get("MIYORI_GW_WRITE_TIMEOUT", "30")))
ERROR_WRITE_TIMEOUT = min(5.0, WRITE_TIMEOUT)
MAX_CONNS = max(1, int(os.environ.get("MIYORI_GW_MAX_CONNS", "256")))
WS_CLOSE_DRAIN_S = float(os.environ.get("MIYORI_GW_WS_CLOSE_DRAIN", "2.0"))
TRUST_PROXY = os.environ.get("MIYORI_GW_TRUST_PROXY", "0").strip().lower() in {"1", "true", "yes", "on"}
ROUTES = (("/hub", HUB), ("/agent", AGENT))
_CONN_SEMS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = weakref.WeakKeyDictionary()


def _conn_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    sem = _CONN_SEMS.get(loop)
    if sem is None:
        sem = asyncio.Semaphore(MAX_CONNS)
        _CONN_SEMS[loop] = sem
    return sem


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


def _is_websocket_upgrade(raw_headers: bytes, method: str = "GET") -> bool:
    if method.upper() != "GET":
        return False
    has_ws_upgrade = False
    saw_connection = False
    has_conn_upgrade = False
    for line in raw_headers.split(b"\r\n"):
        if b":" not in line:
            continue
        name, _, val = line.partition(b":")
        lname = name.strip().lower()
        if lname == b"upgrade":
            tokens = {t.strip().lower() for t in val.split(b",")}
            if b"websocket" in tokens:
                has_ws_upgrade = True
        elif lname == b"connection":
            saw_connection = True
            tokens = {t.strip().lower() for t in val.split(b",")}
            if b"upgrade" in tokens:
                has_conn_upgrade = True
    if not has_ws_upgrade:
        return False
    if saw_connection and not has_conn_upgrade:
        return False
    return True


def _parse_valid_ip(raw: str) -> str:
    try:
        addr = ipaddress.ip_address(raw.strip())
    except ValueError:
        return ""
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return str(addr)


def rewrite(header: bytes, client_ip: str = "") -> tuple[bytes, tuple[str, int]] | None:
    body_hdr = header[:-4] if header.endswith(b"\r\n\r\n") else header
    raw_lines = body_hdr.split(b"\r\n")
    if not raw_lines or any(b"\r" in ln or b"\n" in ln for ln in raw_lines):
        return None
    while raw_lines and not raw_lines[-1]:
        raw_lines.pop()
    if not raw_lines:
        return None
    req_parts = raw_lines[0].decode("latin-1").split(" ")
    if len(req_parts) != 3 or not all(req_parts):
        return None
    method, target, version = req_parts
    if version.upper() not in ("HTTP/1.1", "HTTP/1.0"):
        return None

    hdr_lines: list[tuple[bytes, bytes, bytes]] = []
    seen_te = False
    cl_value: int | None = None
    trusted_xff = ""
    trusted_proto = ""
    clean_ip = _parse_valid_ip(client_ip) or (client_ip or "").strip()
    is_loopback_peer = _is_loopback_ip(clean_ip)
    trust_forwarded = is_loopback_peer and TRUST_PROXY

    for line in raw_lines[1:]:
        if not line:
            return None
        raw_name, sep, raw_val = line.partition(b":")
        if not sep or not raw_name or raw_name != raw_name.strip() or b" " in raw_name or b"\t" in raw_name:
            return None
        lname = raw_name.lower()
        if lname == b"transfer-encoding":
            seen_te = True
        elif lname == b"content-length":
            val_str = raw_val.strip().decode("latin-1")
            if not (val_str.isascii() and val_str.isdigit()):
                return None
            parsed_cl = int(val_str)
            if cl_value is not None and cl_value != parsed_cl:
                return None
            cl_value = parsed_cl
        if trust_forwarded:
            if lname == b"x-forwarded-proto":
                for part in reversed(raw_val.decode("latin-1").split(",")):
                    proto_val = part.strip().lower()
                    if proto_val in ("https", "http"):
                        trusted_proto = proto_val
                        break
            elif lname == b"x-forwarded-for":
                for part in reversed(raw_val.decode("latin-1").split(",")):
                    cand = _parse_valid_ip(part)
                    if cand:
                        trusted_xff = cand
                        break
            elif lname == b"x-real-ip" and not trusted_xff:
                cand = _parse_valid_ip(raw_val.decode("latin-1"))
                if cand:
                    trusted_xff = cand
        hdr_lines.append((lname, raw_name, line))

    if seen_te and cl_value is not None:
        return None

    if not target.startswith("/"):
        target = "/" + target.split("://", 1)[-1].partition("/")[2]
    path, sep_q, query = target.partition("?")
    backend, new_path = route(path or "/")
    if sep_q:
        new_path += "?" + query
    lines = [f"{method} {new_path} {version}".encode("latin-1")]
    rest = b"\r\n".join(orig for _, _, orig in hdr_lines)
    eff_ip = trusted_xff or clean_ip

    # A WebSocket handshake must keep its Connection/Upgrade pair: uvicorn
    # answers 400 if the pair is broken.
    if _is_websocket_upgrade(rest, method=method):
        if seen_te or cl_value is not None:
            return None
        for lname, _, line in hdr_lines:
            if eff_ip and lname in (b"x-forwarded-for", b"x-real-ip"):
                continue
            if lname == b"x-forwarded-proto":
                continue
            if lname == b"x-forwarded-host" and not trust_forwarded:
                continue
            lines.append(line)
        if eff_ip:
            lines.append(f"X-Forwarded-For: {eff_ip}".encode("latin-1"))
        if trusted_proto:
            lines.append(f"X-Forwarded-Proto: {trusted_proto}".encode("latin-1"))
        return b"\r\n".join(lines) + b"\r\n\r\n", backend

    for lname, _, line in hdr_lines:
        if lname in (b"connection", b"keep-alive", b"proxy-connection", b"x-forwarded-proto"):
            continue
        if lname == b"x-forwarded-host" and not trust_forwarded:
            continue
        if eff_ip and lname in (b"x-forwarded-for", b"x-real-ip"):
            continue
        lines.append(line)
    if eff_ip:
        lines.append(f"X-Forwarded-For: {eff_ip}".encode("latin-1"))
    if trusted_proto:
        lines.append(f"X-Forwarded-Proto: {trusted_proto}".encode("latin-1"))
    lines.append(b"Connection: close")
    return b"\r\n".join(lines) + b"\r\n\r\n", backend


async def _close_writer(w: asyncio.StreamWriter) -> None:
    with contextlib.suppress(OSError, RuntimeError):
        w.close()
    try:
        await asyncio.wait_for(w.wait_closed(), timeout=1.0)
    except asyncio.TimeoutError:
        transport = getattr(w, "transport", None)
        if transport is not None:
            with contextlib.suppress(OSError, RuntimeError):
                transport.abort()
    except (OSError, RuntimeError, ConnectionError):
        pass


async def _drain_with_timeout(writer: asyncio.StreamWriter, timeout: float | None = None) -> None:
    eff = WRITE_TIMEOUT if timeout is None else max(0.05, float(timeout))
    await asyncio.wait_for(writer.drain(), timeout=eff)


async def pump(
    src: asyncio.StreamReader,
    dst: asyncio.StreamWriter,
    *,
    idle_timeout: float | None = None,
    last_active: list[float] | None = None,
) -> None:
    eff_idle = IDLE_TIMEOUT if idle_timeout is None else idle_timeout
    loop = asyncio.get_running_loop()
    try:
        while True:
            if eff_idle > 0 and last_active is not None:
                remaining = eff_idle - (loop.time() - last_active[0])
                if remaining <= 0:
                    break
                quantum = min(remaining, 5.0)
                try:
                    chunk = await asyncio.wait_for(src.read(65536), timeout=quantum)
                except asyncio.TimeoutError:
                    if (loop.time() - last_active[0]) >= eff_idle:
                        break
                    continue
            elif eff_idle > 0:
                chunk = await asyncio.wait_for(src.read(65536), timeout=eff_idle)
            else:
                chunk = await src.read(65536)
            if not chunk:
                if dst.can_write_eof():
                    with contextlib.suppress(OSError, RuntimeError):
                        dst.write_eof()
                break
            if last_active is not None:
                last_active[0] = loop.time()
            dst.write(chunk)
            await _drain_with_timeout(dst)
            if last_active is not None:
                last_active[0] = loop.time()
    except (ConnectionError, asyncio.CancelledError, asyncio.TimeoutError, OSError):
        pass


async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    sem = _conn_semaphore()
    try:
        await asyncio.wait_for(sem.acquire(), timeout=15.0)
    except asyncio.TimeoutError:
        body = b"gateway overloaded"
        with contextlib.suppress(OSError, asyncio.TimeoutError):
            writer.write(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: " +
                         str(len(body)).encode() + b"\r\n\r\n" + body)
            await _drain_with_timeout(writer, ERROR_WRITE_TIMEOUT)
        await _close_writer(writer)
        return
    try:
        await _handle_acquired(reader, writer)
    finally:
        sem.release()


async def _handle_acquired(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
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
        with contextlib.suppress(OSError, asyncio.TimeoutError):
            writer.write(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
            await _drain_with_timeout(writer, ERROR_WRITE_TIMEOUT)
        await _close_writer(writer)
        return
    new_header, backend = prepared
    req_first, _, req_rest = header.partition(b"\r\n")
    req_method = req_first.decode("latin-1", errors="ignore").split(" ", 1)[0]
    is_ws = _is_websocket_upgrade(req_rest, method=req_method)

    try:
        up_reader, up_writer = await asyncio.wait_for(asyncio.open_connection(*backend), timeout=10)
    except (OSError, asyncio.TimeoutError):
        body = b"backend not running"
        with contextlib.suppress(OSError, asyncio.TimeoutError):
            writer.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: " +
                         str(len(body)).encode() + b"\r\n\r\n" + body)
            await _drain_with_timeout(writer, ERROR_WRITE_TIMEOUT)
        await _close_writer(writer)
        return

    t_req: asyncio.Task[None] | None = None
    t_res: asyncio.Task[None] | None = None
    try:
        up_writer.write(new_header)
        await _drain_with_timeout(up_writer)
        if is_ws:
            try:
                resp_header = await asyncio.wait_for(up_reader.readuntil(b"\r\n\r\n"), timeout=HEADER_TIMEOUT)
            except (
                asyncio.IncompleteReadError,
                asyncio.LimitOverrunError,
                asyncio.TimeoutError,
                ConnectionError,
                OSError,
            ):
                return
            resp_first = resp_header.split(b"\r\n", 1)[0]
            if resp_first.startswith((b"HTTP/1.1 101 ", b"HTTP/1.1 101\r", b"HTTP/1.0 101 ")):
                writer.write(resp_header)
                await _drain_with_timeout(writer)
                last_active = [asyncio.get_running_loop().time()]
                t_req = asyncio.create_task(pump(reader, up_writer, last_active=last_active))
                t_res = asyncio.create_task(pump(up_reader, writer, last_active=last_active))
                _, pending = await asyncio.wait({t_req, t_res}, return_when=asyncio.FIRST_COMPLETED)
                if pending and WS_CLOSE_DRAIN_S > 0:
                    _, pending = await asyncio.wait(pending, timeout=WS_CLOSE_DRAIN_S)
                for task in pending:
                    task.cancel()
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)
            else:
                orig_lines = [ln for ln in resp_header[:-4].split(b"\r\n") if ln]
                out_lines = [
                    ln for ln in orig_lines
                    if ln.split(b":", 1)[0].strip().lower() not in (b"connection", b"keep-alive")
                ]
                out_lines.append(b"Connection: close")
                writer.write(b"\r\n".join(out_lines) + b"\r\n\r\n")
                await _drain_with_timeout(writer)
                status_parts = resp_first.split(b" ")
                status_code = status_parts[1] if len(status_parts) >= 2 else b""
                cl_val: int | None = None
                has_te = False
                for ln in out_lines[1:]:
                    k, _, v = ln.partition(b":")
                    lk = k.strip().lower()
                    if lk == b"content-length":
                        v_str = v.strip().decode("latin-1")
                        if v_str.isascii() and v_str.isdigit():
                            cl_val = max(0, int(v_str))
                    elif lk == b"transfer-encoding":
                        has_te = True
                if status_code in (b"204", b"304"):
                    pass
                elif has_te or cl_val is None:
                    with contextlib.suppress(asyncio.TimeoutError):
                        await asyncio.wait_for(pump(up_reader, writer), timeout=10.0)
                else:
                    rem = cl_val
                    while rem > 0:
                        chunk = await asyncio.wait_for(up_reader.read(min(65536, rem)), timeout=10.0)
                        if not chunk:
                            break
                        writer.write(chunk)
                        await _drain_with_timeout(writer)
                        rem -= len(chunk)
        else:
            # A backend may wait for the full upload before sending its first byte.
            last_active = [asyncio.get_running_loop().time()]
            t_req = asyncio.create_task(pump(reader, up_writer, last_active=last_active))
            t_res = asyncio.create_task(pump(up_reader, writer, last_active=last_active))
            # Connection: close ends when upstream finishes the HTTP response;
            # cancel a lingering client upload pump instead of blocking forever.
            await t_res
            if not t_req.done():
                t_req.cancel()
                await asyncio.gather(t_req, return_exceptions=True)
    except (asyncio.TimeoutError, ConnectionError, OSError):
        return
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
