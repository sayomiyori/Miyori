"""MCP client supporting stdio and Streamable-HTTP (JSON-RPC 2025-06-18).

Sync on purpose; the agent calls it through asyncio.to_thread.
"""
from __future__ import annotations

import base64
import json
import os
import queue
import re
import socket
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

WORKSPACE = Path(os.environ.get("MIYORI_WORKSPACE", Path.home() / "miyori" / "workspace"))


def _cwd(explicit: str | None) -> str:
    """MCP servers run in the workspace unless a config names another directory."""
    return str(explicit) if explicit else str(WORKSPACE)


PROTOCOL_VERSION = "2025-06-18"
_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _expand_vars(value: str, extra_env: dict[str, str]) -> str:
    return _VAR_RE.sub(
        lambda m: str(extra_env.get(m.group(1)) if m.group(1) in extra_env
                      else os.environ.get(m.group(1), "")),
        value,
    )


class McpError(RuntimeError):
    pass


class McpServer:
    def __init__(self, name: str, command: str = "", args: list[str] | None = None,
                 env: dict[str, str] | None = None, cwd: str | None = None,
                 url: str | None = None, headers: dict[str, str] | None = None,
                 auth: str | None = None, timeout: float = 60.0) -> None:
        self.name = name
        self.command = command
        self.args = args or []
        self.env = {str(k): str(v) for k, v in (env or {}).items()}
        self.cwd = cwd
        self.url = url.strip() if isinstance(url, str) and url.strip() else None
        self.timeout = float(timeout)
        self.headers: dict[str, str] = {}
        for k, v in (headers or {}).items():
            self.headers[str(k)] = _expand_vars(str(v), self.env)
        if auth:
            expanded_auth = _expand_vars(str(auth), self.env)
            if expanded_auth and not any(k.lower() == "authorization" for k in self.headers):
                self.headers["Authorization"] = expanded_auth
        self.proc: subprocess.Popen[str] | None = None
        self._http: httpx.Client | None = None
        self._session_id: str = ""
        self._q: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._id = 0
        self._tools: list[dict[str, Any]] = []
        self._err: str = ""

    # ---------- transport ----------
    def start(self) -> None:
        if self.url:
            try:
                transport = httpx.HTTPTransport(
                    socket_options=[(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)]
                )
            except TypeError:
                transport = httpx.HTTPTransport()
            self._http = httpx.Client(
                transport=transport,
                trust_env=False,
                timeout=httpx.Timeout(min(10.0, self.timeout), read=self.timeout),
            )
            return
        if not self.command:
            raise McpError(f"{self.name}: neither command nor url is configured")
        environ = dict(os.environ)
        environ.update(self.env)
        try:
            self.proc = subprocess.Popen(
                [self.command, *self.args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, bufsize=1, env=environ,
                cwd=_cwd(self.cwd),
            )
        except OSError as exc:
            raise McpError(f"{self.name}: {exc}") from exc
        threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()
        threading.Thread(target=self._stderr, args=(self.proc,), daemon=True).start()

    def _reader(self, proc: subprocess.Popen[str]) -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                self._q.put(json.loads(line))
            except ValueError:
                continue
        self._q.put(None)

    def _stderr(self, proc: subprocess.Popen[str]) -> None:
        assert proc.stderr is not None
        for line in proc.stderr:
            self._err = (self._err + line)[-2000:]

    def stop(self) -> None:
        if self._http is not None:
            if self._session_id and self.url:
                try:
                    self._http.delete(self.url, headers=self._http_headers(), timeout=5.0)
                except httpx.HTTPError:
                    pass
            try:
                self._http.close()
            finally:
                self._http = None
                self._session_id = ""
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    # ---------- rpc ----------
    def _http_headers(self) -> dict[str, str]:
        hdrs = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "MCP-Protocol-Version": PROTOCOL_VERSION,
            **self.headers,
        }
        if self._session_id:
            hdrs["Mcp-Session-Id"] = self._session_id
        return hdrs

    def _parse_sse_result(self, text: str, rid: int) -> dict[str, Any]:
        buf: list[str] = []
        last_msg: dict[str, Any] | None = None
        for raw_line in text.splitlines():
            line = raw_line.rstrip("\r")
            if not line:
                if buf:
                    payload = "\n".join(buf)
                    buf.clear()
                    try:
                        msg = json.loads(payload)
                    except ValueError:
                        continue
                    if isinstance(msg, dict):
                        last_msg = msg
                        if msg.get("id") == rid:
                            if "error" in msg:
                                raise McpError(f"{self.name}: {msg['error'].get('message', 'rpc error')}")
                            return msg.get("result") or {}
                continue
            if line.startswith("data:"):
                buf.append(line[5:].lstrip())
        if buf:
            try:
                msg = json.loads("\n".join(buf))
                if isinstance(msg, dict):
                    last_msg = msg
                    if msg.get("id") == rid:
                        if "error" in msg:
                            raise McpError(f"{self.name}: {msg['error'].get('message', 'rpc error')}")
                        return msg.get("result") or {}
            except ValueError:
                pass
        if last_msg and "error" in last_msg:
            raise McpError(f"{self.name}: {last_msg['error'].get('message', 'rpc error')}")
        raise McpError(f"{self.name}: missing SSE result for id {rid}")

    def _http_request(self, method: str, params: dict[str, Any] | None,
                      timeout: float) -> dict[str, Any]:
        if self._http is None:
            self.start()
        assert self._http is not None and self.url is not None
        self._id += 1
        rid = self._id
        payload = {"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}
        try:
            resp = self._http.post(
                self.url, json=payload, headers=self._http_headers(), timeout=timeout
            )
        except httpx.HTTPError as exc:
            raise McpError(f"{self.name}: {type(exc).__name__}: {exc}") from exc
        sid = resp.headers.get("mcp-session-id")
        if sid:
            self._session_id = sid
        if resp.status_code >= 400:
            raise McpError(f"{self.name}: HTTP {resp.status_code}: {resp.text[:300]}")
        ctype = (resp.headers.get("content-type") or "").lower()
        if "text/event-stream" in ctype:
            return self._parse_sse_result(resp.text, rid)
        try:
            msg = resp.json()
        except ValueError as exc:
            raise McpError(f"{self.name}: invalid JSON response: {exc}") from exc
        if isinstance(msg, dict) and "error" in msg:
            raise McpError(f"{self.name}: {msg['error'].get('message', 'rpc error')}")
        return (msg.get("result") or {}) if isinstance(msg, dict) else {}

    def _http_notify(self, method: str, params: dict[str, Any] | None) -> None:
        if self._http is None:
            self.start()
        assert self._http is not None and self.url is not None
        payload = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        try:
            resp = self._http.post(
                self.url, json=payload, headers=self._http_headers(), timeout=15.0
            )
        except httpx.HTTPError as exc:
            raise McpError(f"{self.name}: {type(exc).__name__}: {exc}") from exc
        sid = resp.headers.get("mcp-session-id")
        if sid:
            self._session_id = sid
        if resp.status_code not in (200, 202, 204):
            raise McpError(f"{self.name}: notify HTTP {resp.status_code}: {resp.text[:300]}")

    def _send(self, payload: dict[str, Any]) -> None:
        if not self.proc or self.proc.poll() is not None or self.proc.stdin is None:
            raise McpError(f"{self.name}: process is not running {self._err[-300:]}")
        self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    def _await(self, rid: int, timeout: float) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise McpError(f"{self.name}: response timeout")
            try:
                msg = self._q.get(timeout=left)
            except queue.Empty:
                raise McpError(f"{self.name}: response timeout") from None
            if msg is None:
                raise McpError(f"{self.name}: process closed stdout {self._err[-300:]}")
            if msg.get("id") == rid:
                if "error" in msg:
                    raise McpError(f"{self.name}: {msg['error'].get('message', 'rpc error')}")
                return msg.get("result") or {}

    def request(self, method: str, params: dict[str, Any] | None = None,
                timeout: float = 60) -> dict[str, Any]:
        if self.url:
            return self._http_request(method, params, timeout)
        self._id += 1
        rid = self._id
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
        return self._await(rid, timeout)

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        if self.url:
            self._http_notify(method, params)
            return
        self._send({"jsonrpc": "2.0", "method": method, "params": params or {}})

    # ---------- lifecycle ----------
    def initialize(self) -> list[dict[str, Any]]:
        if not self.proc and not self._http:
            self.start()
        self.request("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}, "roots": {"listChanged": False}},
            "clientInfo": {"name": "miyori-agent", "version": "0.1"},
        }, timeout=30)
        self.notify("notifications/initialized")
        listed = self.request("tools/list", {}, timeout=30)
        self._tools = listed.get("tools", []) or []
        return self._tools

    def call(self, tool: str, arguments: dict[str, Any], timeout: float | None = None) -> dict[str, Any]:
        eff_timeout = max(self.timeout, 120.0) if timeout is None else float(timeout)
        res = self.request("tools/call", {"name": tool, "arguments": arguments}, timeout=eff_timeout)
        parts: list[str] = []
        for item in res.get("content", []) or []:
            if not isinstance(item, dict):
                continue
            itype = item.get("type")
            if itype == "text":
                parts.append(item.get("text", ""))
            elif itype == "image":
                raw_b64 = item.get("data") or ""
                mime = str(item.get("mimeType") or "image/png")
                ext = {
                    "image/png": "png", "image/jpeg": "jpg", "image/webp": "webp",
                    "image/gif": "gif", "image/bmp": "bmp",
                }.get(mime.lower(), "png")
                try:
                    blob = base64.b64decode(raw_b64, validate=True)
                    media_dir = WORKSPACE / "media"
                    media_dir.mkdir(parents=True, exist_ok=True)
                    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", self.name) or "mcp"
                    fname = f"mcp_{slug}_{int(time.time())}_{uuid.uuid4().hex[:8]}.{ext}"
                    (media_dir / fname).write_bytes(blob)
                    parts.append(f"[image saved: media/{fname} ({len(blob)} bytes, {mime})]")
                except (ValueError, OSError) as exc:
                    parts.append(f"[image decode error: {exc}]")
            elif itype == "resource":
                parts.append(json.dumps(item.get("resource", {}), ensure_ascii=False)[:4000])
        text = "\n".join(p for p in parts if p).strip()
        return {"ok": not res.get("isError"), "content": text[:20000] or "(empty)"}


def load_servers(path: Path) -> list[McpServer]:
    if not path.is_file():
        return []
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return []
    servers: list[McpServer] = []
    for name, spec in (cfg.get("servers") or {}).items():
        if not isinstance(spec, dict) or spec.get("disabled"):
            continue
        command = spec.get("command") or ""
        url = spec.get("url")
        if not command and not url:
            continue
        timeout_s = float(spec["timeout_ms"]) / 1000.0 if spec.get("timeout_ms") else 60.0
        servers.append(McpServer(
            name=name,
            command=str(command),
            args=list(spec.get("args") or []),
            env=dict(spec.get("env") or {}),
            cwd=spec.get("cwd"),
            url=url,
            headers=dict(spec.get("headers") or {}),
            auth=spec.get("auth"),
            timeout=timeout_s,
        ))
    return servers
