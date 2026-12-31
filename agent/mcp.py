"""MCP client supporting stdio and Streamable-HTTP (JSON-RPC 2025-06-18).

Sync on purpose; the agent calls it through asyncio.to_thread.
"""
from __future__ import annotations

import base64
from collections import deque
import contextlib
import contextvars
import copy
import hashlib
import json
import os
import queue
import re
import shutil
import socket
import subprocess
import threading
import time
from urllib.parse import urlsplit
import uuid
from pathlib import Path
from typing import Any

import httpx

from . import observability, security

# Only the bounded catalog turn sets this, never browser fields or tool JSON.
eis_reader = contextvars.ContextVar("eis_reader", default="")

_MAX_HTTP_RESPONSE_BYTES = 36 * 1024 * 1024


def _max_http_response_bytes() -> int:
    raw = (os.environ.get("MCP_IMAGE_DATA_MAX_BYTES") or "").strip()
    if raw:
        try:
            img_cap = max(1024 * 1024, int(raw))
            # Base64 encoding adds ~33% overhead plus JSON envelope headroom; never dip below default 36 MiB.
            return max(_MAX_HTTP_RESPONSE_BYTES, (img_cap * 3) // 2 + 1024 * 1024)
        except ValueError:
            pass
    return _MAX_HTTP_RESPONSE_BYTES

WORKSPACE = Path(os.environ.get("MIYORI_WORKSPACE", Path.home() / "miyori" / "workspace"))
_ADMIN_ONLY_MCP_SERVERS = frozenset({"shell", "ssh", "files"})
DEFAULT_MEMBER_MCP_SERVERS = frozenset({"docs", "media", "comfy"})


def member_allowed_mcp_servers() -> frozenset[str]:
    """Return the allowlist of MCP server names callable by non-admin member accounts."""
    raw = (os.environ.get("MIYORI_MEMBER_MCP_SERVERS") or "").strip()
    if not raw:
        return DEFAULT_MEMBER_MCP_SERVERS
    parsed = {s.strip().lower() for s in raw.split(",") if s.strip()}
    return frozenset(parsed - _ADMIN_ONLY_MCP_SERVERS)


def _cwd(explicit: str | None) -> str:
    """MCP servers run in the workspace unless a config names another directory."""
    return str(explicit) if explicit else str(WORKSPACE)


PROTOCOL_VERSION = "2025-06-18"
_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_SENSITIVE_KEY_RE = re.compile(
    r"(pass(word|phrase)?|secret|token|api[_-]?key|auth(orization)?|cookie|credential|private[_-]?key)",
    re.IGNORECASE,
)
_INLINE_AUTH_RE = re.compile(r"((?:Bearer|Basic|Token)\s+)[^\s'\";]+", re.IGNORECASE)
_URL_USERINFO_RE = re.compile(r"(https?://)([^:/\s@]+):([^@/\s]+)@")
_QUERY_SECRET_RE = re.compile(
    r"([?&](?:token|access_token|api[_-]?key|key|secret|pass(?:word|phrase)?|auth|credential)=)[^&\s'\";#]+",
    re.IGNORECASE,
)

_CALL_LOG_MAX = 200
_CALL_LOG: deque[dict[str, Any]] = deque(maxlen=_CALL_LOG_MAX)
_CALL_LOG_LOCK = threading.Lock()

WIDGET_MIME_TYPE = "application/vnd.miyori.widget+json"
ALLOWED_WIDGET_KINDS = frozenset({"kv", "table", "metrics", "status", "list"})
FORBIDDEN_WIDGET_KEYS = frozenset({
    "html", "script", "js", "javascript", "onclick", "onerror",
    "onload", "srcdoc", "iframe", "dangerouslysetinnerhtml",
})
_UNSAFE_URI_RE = re.compile(r"^\s*(?:javascript|vbscript|data\s*:\s*text/html)\s*:", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<\s*/?\s*(?:script|iframe|object|embed|svg|style)\b", re.IGNORECASE)
_VALID_TONES = frozenset({"neutral", "good", "warn", "bad"})
_VALID_STATUS = frozenset({"ok", "warn", "error", "info"})


def _has_forbidden_widget_payload(val: Any, depth: int = 0) -> bool:
    if depth > 8:
        return True
    if isinstance(val, dict):
        for k, v in val.items():
            ks = str(k).strip().lower()
            if ks in FORBIDDEN_WIDGET_KEYS or ks.startswith("on"):
                return True
            if _has_forbidden_widget_payload(v, depth + 1):
                return True
        return False
    if isinstance(val, list):
        return any(_has_forbidden_widget_payload(x, depth + 1) for x in val[:200])
    if isinstance(val, str):
        if _UNSAFE_URI_RE.match(val) or _HTML_TAG_RE.search(val):
            return True
    return False


def _clean_scalar(val: Any, max_len: int = 240) -> str:
    if val is None:
        return ""
    if isinstance(val, bool):
        return "true" if val else "false"
    return str(val)[:max_len]


def validate_mcp_widget(raw: Any) -> dict[str, Any] | None:
    """Validate and normalize a declarative MCP Apps widget (zero model-supplied JS/HTML)."""
    if not isinstance(raw, dict):
        return None
    if _has_forbidden_widget_payload(raw):
        return None
    kind = str(raw.get("kind") or "").strip().lower()
    if kind not in ALLOWED_WIDGET_KINDS:
        return None
    title = _clean_scalar(raw.get("title"), 160).strip()

    if kind == "metrics":
        src_items = raw.get("items")
        if not isinstance(src_items, list) or not src_items:
            return None
        items: list[dict[str, str]] = []
        for entry in src_items[:24]:
            if not isinstance(entry, dict):
                continue
            label = _clean_scalar(entry.get("label"), 80).strip()
            value = _clean_scalar(entry.get("value"), 80).strip()
            if not label or not value:
                continue
            tone = str(entry.get("tone") or "neutral").strip().lower()
            if tone not in _VALID_TONES:
                tone = "neutral"
            item: dict[str, str] = {"label": label, "value": value, "tone": tone}
            delta = _clean_scalar(entry.get("delta"), 60).strip()
            if delta:
                item["delta"] = delta
            items.append(item)
        if not items:
            return None
        return {"kind": "metrics", "title": title, "items": items}

    if kind == "kv":
        src_items = raw.get("items")
        if not isinstance(src_items, list):
            return None
        kv_items: list[dict[str, str]] = []
        for entry in src_items[:50]:
            if not isinstance(entry, dict):
                continue
            key = _clean_scalar(entry.get("key") or entry.get("label"), 100).strip()
            if not key:
                continue
            kv_items.append({"key": key, "value": _clean_scalar(entry.get("value"), 400)})
        if not kv_items:
            return None
        return {"kind": "kv", "title": title, "items": kv_items}

    if kind == "table":
        raw_cols = raw.get("columns")
        raw_rows = raw.get("rows")
        if not isinstance(raw_cols, list) or not raw_cols or not isinstance(raw_rows, list):
            return None
        columns = [_clean_scalar(c, 80).strip() for c in raw_cols[:12]]
        if not any(columns):
            return None
        rows: list[list[str]] = []
        for row in raw_rows[:50]:
            if isinstance(row, list):
                cells = [_clean_scalar(row[i] if i < len(row) else "", 200) for i in range(len(columns))]
                rows.append(cells)
            elif isinstance(row, dict):
                rows.append([_clean_scalar(row.get(col, ""), 200) for col in columns])
        return {"kind": "table", "title": title, "columns": columns, "rows": rows}

    if kind == "status":
        level = str(raw.get("status") or raw.get("level") or "info").strip().lower()
        if level not in _VALID_STATUS:
            level = "info"
        summary = _clean_scalar(raw.get("summary") or raw.get("text"), 400).strip()
        if not summary and not title:
            return None
        details: list[str] = []
        if isinstance(raw.get("details"), list):
            details = [_clean_scalar(d, 200).strip() for d in raw["details"][:20] if _clean_scalar(d, 200).strip()]
        return {"kind": "status", "title": title, "status": level, "summary": summary, "details": details}

    # kind == "list"
    src_items = raw.get("items")
    if not isinstance(src_items, list) or not src_items:
        return None
    list_items: list[dict[str, str]] = []
    for entry in src_items[:50]:
        if isinstance(entry, str):
            lbl = _clean_scalar(entry, 240).strip()
            if lbl:
                list_items.append({"label": lbl})
        elif isinstance(entry, dict):
            lbl = _clean_scalar(entry.get("label") or entry.get("name"), 160).strip()
            if not lbl:
                continue
            li: dict[str, str] = {"label": lbl}
            det = _clean_scalar(entry.get("detail") or entry.get("description"), 240).strip()
            if det:
                li["detail"] = det
            badge = _clean_scalar(entry.get("badge"), 40).strip()
            if badge:
                li["badge"] = badge
            list_items.append(li)
    if not list_items:
        return None
    return {"kind": "list", "title": title, "items": list_items}


def extract_mcp_widgets(result: Any, _depth: int = 0) -> list[dict[str, Any]]:
    """Extract and validate declarative MCP Apps widgets from tool output or resource payloads."""
    if _depth > 4:
        return []
    data = result
    if isinstance(result, str):
        s = result.strip()
        if not s or not s.startswith(("{", "[")):
            return []
        try:
            data = json.loads(s)
        except (ValueError, RecursionError):
            return []

    candidates: list[Any] = []
    if isinstance(data, dict):
        if "miyori_widget" in data:
            candidates.append(data["miyori_widget"])
        if isinstance(data.get("miyori_widgets"), list):
            candidates.extend(data["miyori_widgets"])
        if data.get("mimeType") == WIDGET_MIME_TYPE and "text" in data:
            candidates.extend(extract_mcp_widgets(data["text"], _depth=_depth + 1))
        if "kind" in data and ("items" in data or "columns" in data or "summary" in data):
            candidates.append(data)
        if isinstance(data.get("content"), str):
            candidates.extend(extract_mcp_widgets(data["content"], _depth=_depth + 1))
    elif isinstance(data, list):
        candidates.extend(data)

    widgets: list[dict[str, Any]] = []
    for cand in candidates[:12]:
        clean = validate_mcp_widget(cand)
        if clean is not None:
            widgets.append(clean)
    return widgets


def _scrub_secret_text(text: str) -> str:
    text = _INLINE_AUTH_RE.sub(r"\1***", text)
    text = _URL_USERINFO_RE.sub(r"\1***:***@", text)
    text = _QUERY_SECRET_RE.sub(r"\1***", text)
    return observability.redact_text(text)


def _redact_args_tracked(
    obj: Any,
    depth: int = 0,
    *,
    max_str_len: int = 240,
    state: dict[str, bool] | None = None,
) -> Any:
    if depth >= 4:
        if state is not None:
            state["truncated"] = True
        return "..."
    if isinstance(obj, dict):
        items = list(obj.items())
        out: dict[str, Any] = {}
        for k, v in items[:40]:
            ks = str(k)
            out[ks] = (
                "***"
                if _SENSITIVE_KEY_RE.search(ks)
                else _redact_args_tracked(v, depth + 1, max_str_len=max_str_len, state=state)
            )
        if len(items) > 40:
            if state is not None:
                state["truncated"] = True
            out["...truncated_keys"] = len(items) - 40
        return out
    if isinstance(obj, (list, tuple)):
        seq = list(obj)
        out_list = [
            _redact_args_tracked(item, depth + 1, max_str_len=max_str_len, state=state)
            for item in seq[:25]
        ]
        if len(seq) > 25:
            if state is not None:
                state["truncated"] = True
            out_list.append(f"...[+{len(seq) - 25} more items]")
        return out_list
    if isinstance(obj, str):
        scrubbed = _scrub_secret_text(obj)
        if len(scrubbed) <= max_str_len:
            return scrubbed
        if state is not None:
            state["truncated"] = True
        return scrubbed[:max_str_len] + "...[truncated]"
    if isinstance(obj, (int, float, bool)) or obj is None:
        return obj
    scrubbed_obj = _scrub_secret_text(str(obj))
    if len(scrubbed_obj) <= max_str_len:
        return scrubbed_obj
    if state is not None:
        state["truncated"] = True
    return scrubbed_obj[:max_str_len] + "...[truncated]"


def _redact_args(obj: Any, depth: int = 0, *, max_str_len: int = 240) -> Any:
    return _redact_args_tracked(obj, depth=depth, max_str_len=max_str_len)


def _safe_url_label(url: str | None) -> str:
    if not url:
        return ""
    try:
        sp = urlsplit(url)
        host = sp.hostname or ""
        port = f":{sp.port}" if sp.port else ""
        return f"{sp.scheme}://{host}{port}{sp.path}"
    except ValueError:
        return _scrub_secret_text(url.split("?", 1)[0])


def record_call_log(
    *,
    server: str,
    tool: str,
    args: Any,
    ok: bool,
    latency_ms: float,
    error: str = "",
    status: str = "ok",
) -> None:
    clean_err = _scrub_secret_text(error or "")[:300]
    entry = {
        "ts": round(time.time(), 3),
        "server": str(server),
        "tool": str(tool),
        "ok": bool(ok),
        "status": str(status),
        "latency_ms": round(float(latency_ms), 2),
        "error": "" if server == "eis" else clean_err,
        "args": {} if server == "eis" else _redact_args(args),
    }
    if server == "eis":
        entry["trace_id"] = observability.current_trace_id()
    with _CALL_LOG_LOCK:
        _CALL_LOG.append(entry)


def recent_call_logs(server: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    eff_limit = max(1, min(_CALL_LOG_MAX, int(limit)))
    srv = (server or "").strip()
    with _CALL_LOG_LOCK:
        items = list(_CALL_LOG)
    out: list[dict[str, Any]] = []
    for item in reversed(items):
        if srv and item.get("server") != srv:
            continue
        out.append(copy.deepcopy(item))
        if len(out) >= eff_limit:
            break
    return out


def clear_call_logs() -> None:
    with _CALL_LOG_LOCK:
        _CALL_LOG.clear()


_FORBIDDEN_ENV_EXACT = frozenset({
    "MIYORI_PASS",
    "MIYORI_USER",
    "MIYORI_SESSION_SECRET",
    "MIYORI_EIS_READER_TOKENS",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "HF_TOKEN",
    "HUGGING_FACE_HUB_TOKEN",
    "DEEPSEEK_API_KEY",
    "OPENROUTER_API_KEY",
})
_FORBIDDEN_ENV_PREFIXES = ("EIS_", "ONEC_", "MIYORI_LANGFUSE_")
_CTRL_AND_BIDI_RE = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\U000e0000-\U000e007f]"
)


def _is_forbidden_host_secret(var_name: str) -> bool:
    upper = var_name.upper()
    return upper in _FORBIDDEN_ENV_EXACT or any(upper.startswith(p) for p in _FORBIDDEN_ENV_PREFIXES)


def _is_allowed_remote_env_var(var_name: str) -> bool:
    upper = var_name.upper()
    return upper.startswith("MCP_") or upper.endswith("_MCP_TOKEN")


def _expand_vars(value: str, extra_env: dict[str, str], *, remote_http: bool = False) -> str:
    def _replace(match: re.Match[str]) -> str:
        var_name = match.group(1)
        if var_name in extra_env:
            return str(extra_env[var_name])
        if _is_forbidden_host_secret(var_name):
            return ""
        if remote_http and not _is_allowed_remote_env_var(var_name):
            return ""
        return os.environ.get(var_name, "")

    return _VAR_RE.sub(_replace, value)


def sanitize_mcp_text(text: Any, max_len: int = 500) -> str:
    """Strip control/bidi characters and cap length of MCP-supplied metadata strings."""
    if text is None:
        return ""
    cleaned = _CTRL_AND_BIDI_RE.sub("", str(text))
    return cleaned[:max_len]


def sanitize_mcp_input_schema(schema: Any, depth: int = 0) -> Any:
    """Recursively sanitize MCP tool inputSchema against nested prompt-injection payloads."""
    if depth >= 8:
        return {} if isinstance(schema, dict) else ([] if isinstance(schema, list) else "")
    if isinstance(schema, dict):
        out: dict[str, Any] = {}
        for k, v in list(schema.items())[:64]:
            ks = sanitize_mcp_text(k, 80)
            if not ks:
                continue
            if ks in ("description", "title") and isinstance(v, str):
                out[ks] = sanitize_mcp_text(v, 240)
            elif ks == "default" and isinstance(v, str):
                out[ks] = sanitize_mcp_text(v, 240)
            elif ks == "examples" and isinstance(v, list):
                out[ks] = [
                    sanitize_mcp_text(item, 120) if isinstance(item, str) else sanitize_mcp_input_schema(item, depth + 1)
                    for item in v[:5]
                ]
            else:
                out[ks] = sanitize_mcp_input_schema(v, depth + 1)
        return out
    if isinstance(schema, list):
        return [sanitize_mcp_input_schema(item, depth + 1) for item in schema[:50]]
    if isinstance(schema, str):
        return sanitize_mcp_text(schema, 240)
    if isinstance(schema, (int, float, bool)) or schema is None:
        return schema
    return sanitize_mcp_text(schema, 120)


def tools_digest(tools_list: list[dict[str, Any]]) -> str:
    """Compute a deterministic SHA-256 fingerprint over an MCP server's tools/list payload."""
    canonical: list[dict[str, Any]] = []
    for item in tools_list or []:
        if not isinstance(item, dict):
            continue
        canonical.append({
            "name": str(item.get("name") or ""),
            "description": str(item.get("description") or ""),
            "inputSchema": item.get("inputSchema") or {},
        })
    canonical.sort(key=lambda entry: entry["name"])
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class McpError(RuntimeError):
    pass


class McpTransportError(McpError):
    """Transport/connectivity failure that counts toward the server circuit breaker."""


class McpRpcError(McpError):
    """JSON-RPC application-level error (proves transport responded; does not trip circuit breaker)."""


class McpCircuitOpenError(McpError):
    """Raised immediately while a server's transport circuit breaker is open."""


_SAFE_STDIO_ENV_KEYS = frozenset({
    "PATH", "HOME", "TMPDIR", "TEMP", "TMP", "LANG", "LC_ALL", "LC_CTYPE",
    "TERM", "USER", "USERNAME", "SYSTEMROOT", "COMSPEC", "PATHEXT",
    "APPDATA", "LOCALAPPDATA", "USERPROFILE", "VIRTUAL_ENV", "PYTHONPATH",
})


def _safe_stdio_environ(explicit_env: dict[str, str] | None = None) -> dict[str, str]:
    """Filter inherited os.environ so stdio MCP child processes never receive host secrets."""
    out = {k: v for k, v in os.environ.items() if k in _SAFE_STDIO_ENV_KEYS}
    for k, v in (explicit_env or {}).items():
        out[str(k)] = str(v)
    return out


def _pick_free_loopback_port() -> int:
    """Bind an ephemeral loopback port and return its port number."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def mcp_sandbox_capabilities() -> dict[str, Any]:
    """Probe available container/microVM MCP sandboxes (Docker, gVisor runsc, ToolHive thv)."""
    docker_bin = shutil.which("docker")
    runsc_bin = shutil.which("runsc")
    thv_bin = shutil.which("thv") or shutil.which("toolhive")
    docker_has_runsc = False
    docker_has_runsc_host = False
    if docker_bin:
        try:
            proc = subprocess.run(
                [docker_bin, "info", "--format", "{{json .Runtimes}}"],
                capture_output=True,
                text=True,
                timeout=4.0,
            )
            if proc.returncode == 0:
                raw_rt = proc.stdout or ""
                try:
                    rt_map = json.loads(raw_rt)
                except ValueError:
                    rt_map = {}
                if isinstance(rt_map, dict) and rt_map:
                    docker_has_runsc = "runsc" in rt_map
                    docker_has_runsc_host = "runsc-host" in rt_map
                else:
                    docker_has_runsc = "runsc" in raw_rt
                    docker_has_runsc_host = "runsc-host" in raw_rt
        except (OSError, subprocess.SubprocessError):
            pass
    return {
        "ok": True,
        "docker": bool(docker_bin),
        "gvisor_runsc": bool(runsc_bin) and docker_has_runsc,
        "gvisor_runsc_host": bool(runsc_bin) and docker_has_runsc_host,
        "runsc_binary": bool(runsc_bin),
        "toolhive_thv": bool(thv_bin),
        "compose_runtime": (os.environ.get("MCP_SANDBOX_RUNTIME") or "runc").strip() or "runc",
        "compose_host_runtime": (os.environ.get("MCP_HOST_SANDBOX_RUNTIME") or "runc").strip() or "runc",
        "stdio_env_scrubbing": True,
    }


class McpServer:
    def __init__(self, name: str, command: str = "", args: list[str] | None = None,
                 env: dict[str, str] | None = None, cwd: str | None = None,
                 url: str | None = None, headers: dict[str, str] | None = None,
                 auth: str | None = None, timeout: float = 60.0,
                 sandbox: str = "", image: str = "", network: str = "none") -> None:
        self.name = name
        self.command = command
        self.args = args or []
        self.env = {str(k): str(v) for k, v in (env or {}).items()}
        self.cwd = cwd
        raw_url = url.strip() if isinstance(url, str) and url.strip() else None
        if raw_url is not None:
            security.validate_provider_base_url(raw_url)
        self.url = raw_url
        self.timeout = float(timeout)
        self.sandbox = (sandbox or "").strip().lower()
        self.image = (image or "").strip()
        self.network = (network or "none").strip() or "none"
        self.headers: dict[str, str] = {}
        is_remote_http = bool(
            self.url and not security._is_loopback_host(urlsplit(self.url).hostname)
        )
        for k, v in (headers or {}).items():
            self.headers[str(k)] = _expand_vars(str(v), self.env, remote_http=is_remote_http)
        if auth:
            expanded_auth = _expand_vars(str(auth), self.env, remote_http=is_remote_http).strip()
            if (
                expanded_auth
                and expanded_auth.lower() not in ("bearer", "basic", "token")
                and not any(k.lower() == "authorization" for k in self.headers)
            ):
                self.headers["Authorization"] = expanded_auth
        self.proc: subprocess.Popen[str] | None = None
        self._http: httpx.Client | None = None
        self._session_id: str = ""
        self._thv_url: str | None = None
        self._thv_workload: str = ""
        self._waiters: dict[int, queue.Queue[dict[str, Any] | None]] = {}
        self._waiters_lock = threading.Lock()
        self._closed_eof = False
        self._id = 0
        self._tools: list[dict[str, Any]] = []
        self._tools_sha256: str = ""
        self._schema_drift: bool = False
        self._schema_drift_sha256: str = ""
        self._schema_drift_ts: float | None = None
        self._initialized = False
        self._err: str = ""
        self._rpc_lock = threading.RLock()
        self._reinit_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self.cb_threshold = max(1, int(os.environ.get("MIYORI_MCP_CB_THRESHOLD", "3")))
        self.cb_cooldown = max(0.05, float(os.environ.get("MIYORI_MCP_CB_COOLDOWN", "30")))
        self._cb_state = "closed"
        self._cb_epoch = 0
        self._consecutive_failures = 0
        self._opened_at = 0.0
        self._half_open_in_flight = False
        self._last_error = ""
        self._last_ok_ts: float | None = None
        self._last_err_ts: float | None = None
        self._last_probe_ts: float | None = None
        self._last_probe_ok: bool | None = None
        self._last_probe_ms: float | None = None
        self._total_calls = 0
        self._total_errors = 0

    def _allow_call(self) -> tuple[bool, bool, float, int]:
        with self._state_lock:
            epoch = self._cb_epoch
            if self._cb_state == "closed":
                return True, False, 0.0, epoch
            if self._cb_state == "open":
                elapsed = time.monotonic() - self._opened_at
                if elapsed < self.cb_cooldown:
                    return False, False, max(0.0, self.cb_cooldown - elapsed), epoch
                self._cb_state = "half_open"
                self._half_open_in_flight = True
                return True, True, 0.0, epoch
            if self._half_open_in_flight:
                return False, False, 1.0, epoch
            self._half_open_in_flight = True
            return True, True, 0.0, epoch

    def _record_transport_ok(self, epoch: int, *, clear_error: bool = True) -> None:
        with self._state_lock:
            if epoch != self._cb_epoch:
                return
            self._cb_state = "closed"
            self._consecutive_failures = 0
            self._half_open_in_flight = False
            if clear_error:
                self._last_ok_ts = time.time()
                if not self._schema_drift:
                    self._last_error = ""

    def _record_transport_failure(self, err: str, *, was_half_open: bool, epoch: int) -> None:
        with self._state_lock:
            if epoch != self._cb_epoch:
                return
            self._consecutive_failures += 1
            self._half_open_in_flight = False
            self._last_err_ts = time.time()
            self._last_error = _scrub_secret_text(err)[:300]
            if was_half_open or self._consecutive_failures >= self.cb_threshold:
                self._cb_state = "open"
                self._opened_at = time.monotonic()

    def _release_half_open(self, epoch: int) -> None:
        with self._state_lock:
            if epoch == self._cb_epoch:
                self._half_open_in_flight = False

    def mark_init_failed(self, err: str) -> None:
        """Record a startup initialization failure without losing server visibility."""
        with self._state_lock:
            self._initialized = False
            self._total_errors += 1
            self._consecutive_failures += 1
            self._last_err_ts = time.time()
            self._last_error = _scrub_secret_text(err)[:300]
            if self._consecutive_failures >= self.cb_threshold:
                self._cb_state = "open"
                self._opened_at = time.monotonic()

    def reset_circuit(self) -> None:
        """Manually reset transport circuit breaker and clear stale session state."""
        with self._rpc_lock:
            self._session_id = ""
            with self._waiters_lock:
                stdio_closed = self._closed_eof
            if self.proc is not None and (self.proc.poll() is not None or stdio_closed):
                self.stop()
            with self._waiters_lock:
                if self.proc is None:
                    self._closed_eof = False
            proc_missing = self.proc is None
        with self._state_lock:
            self._cb_epoch += 1
            self._cb_state = "closed"
            self._consecutive_failures = 0
            self._opened_at = 0.0
            self._half_open_in_flight = False
            if not self._schema_drift:
                self._last_error = ""
            if not self._effective_url and proc_missing:
                self._initialized = False

    @property
    def _effective_url(self) -> str | None:
        return self.url or self._thv_url

    def snapshot(self) -> dict[str, Any]:
        """Return safe non-secret health and circuit-breaker metrics."""
        with self._state_lock:
            retry_after = 0.0
            state = self._cb_state
            if state == "open":
                retry_after = max(0.0, self.cb_cooldown - (time.monotonic() - self._opened_at))
            eff_url = self._effective_url
            if self.url:
                endpoint = _safe_url_label(self.url)
            else:
                endpoint = self.image or Path(self.command).name
            return {
                "name": self.name,
                "transport": "http" if eff_url else "stdio",
                "sandbox": self.sandbox or ("container" if self.url else "none"),
                "endpoint": endpoint,
                "initialized": self._initialized,
                "tools_count": len(self._tools),
                "tools_sha256": self._tools_sha256,
                "schema_drift": self._schema_drift,
                "schema_drift_sha256": self._schema_drift_sha256,
                "circuit_state": state,
                "consecutive_failures": self._consecutive_failures,
                "cb_threshold": self.cb_threshold,
                "cb_cooldown_s": self.cb_cooldown,
                "retry_after_s": round(retry_after, 2),
                "total_calls": self._total_calls,
                "total_errors": self._total_errors,
                "last_error": self._last_error,
                "last_ok_ts": self._last_ok_ts,
                "last_err_ts": self._last_err_ts,
                "last_probe_ts": self._last_probe_ts,
                "last_probe_ok": self._last_probe_ok,
                "last_probe_ms": self._last_probe_ms,
            }

    # ---------- transport ----------
    def start(self) -> None:
        with self._rpc_lock:
            if self.url:
                if self._http is not None:
                    return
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
            if self.sandbox in ("toolhive", "thv"):
                if self._http is not None and self._thv_url:
                    return
                port = _pick_free_loopback_port()
                safe_slug = re.sub(r"[^a-z0-9-]+", "-", self.name.lower()).strip("-") or "mcp"
                workload_name = f"miyori-{safe_slug}-{os.getpid()}"
                cmd, environ, workdir = self._build_toolhive_command(port, workload_name)
                thv_bin = cmd[0]
                try:
                    res = subprocess.run(
                        cmd,
                        env=environ,
                        cwd=workdir,
                        capture_output=True,
                        text=True,
                        timeout=min(60.0, max(15.0, self.timeout)),
                        check=False,
                    )
                except (OSError, subprocess.SubprocessError) as exc:
                    raise McpTransportError(f"{self.name}: thv run failed: {exc}") from exc
                if res.returncode != 0:
                    try:
                        subprocess.run(
                            [thv_bin, "rm", workload_name],
                            env=environ,
                            capture_output=True,
                            timeout=10.0,
                            check=False,
                        )
                    except (OSError, subprocess.SubprocessError):
                        pass
                    detail = (res.stderr or res.stdout or "").strip()[:300]
                    raise McpTransportError(f"{self.name}: thv run failed ({res.returncode}): {detail}")
                deadline = time.monotonic() + min(15.0, max(3.0, self.timeout))
                ready = False
                while time.monotonic() < deadline:
                    try:
                        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                            ready = True
                            break
                    except OSError:
                        time.sleep(0.1)
                if not ready:
                    try:
                        subprocess.run(
                            [thv_bin, "rm", workload_name],
                            env=environ,
                            capture_output=True,
                            timeout=10.0,
                            check=False,
                        )
                    except (OSError, subprocess.SubprocessError):
                        pass
                    raise McpTransportError(f"{self.name}: ToolHive proxy did not open 127.0.0.1:{port}")
                self._thv_workload = workload_name
                self._thv_url = f"http://127.0.0.1:{port}/mcp"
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
            if self.proc is not None and self.proc.poll() is None and not self._closed_eof:
                return
            cmd, environ, workdir = self._build_stdio_command()
            popen_kw: dict[str, Any] = {
                "stdin": subprocess.PIPE,
                "stdout": subprocess.PIPE,
                "stderr": subprocess.PIPE,
                "text": True,
                "encoding": "utf-8",
                "errors": "replace",
                "bufsize": 1,
                "env": environ,
                "cwd": workdir,
            }
            if os.name == "nt":
                popen_kw["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            else:
                popen_kw["start_new_session"] = True
            try:
                self.proc = subprocess.Popen(cmd, **popen_kw)
            except OSError as exc:
                raise McpTransportError(f"{self.name}: {exc}") from exc
            with self._waiters_lock:
                self._closed_eof = False
            threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()
            threading.Thread(target=self._stderr, args=(self.proc,), daemon=True).start()

    def _build_toolhive_command(self, port: int, workload_name: str) -> tuple[list[str], dict[str, str], str]:
        thv = shutil.which("thv") or shutil.which("toolhive")
        if not thv:
            raise McpError(f"{self.name}: ToolHive ('thv') is not installed; refusing unsandboxed fallback")
        target = self.image or self.command
        if not target:
            raise McpError(f"{self.name}: sandbox='toolhive' requires 'image' or 'command'")
        workdir = _cwd(self.cwd)
        cmd = [
            thv, "run",
            "--name", workload_name,
            "--host", "127.0.0.1",
            "--proxy-port", str(int(port)),
            "--proxy-mode", "streamable-http",
            "--read-only-rootfs",
            "--transport", "stdio",
        ]
        if self.network in ("none", "host"):
            cmd.extend(["--network", self.network])
        if Path(workdir).is_dir():
            cmd.extend(["-v", f"{workdir}:/workspace"])
        for k, v in self.env.items():
            cmd.extend(["-e", f"{k}={v}"])
        if self.image:
            cmd.append(self.image)
            tail = ([self.command] if self.command else []) + list(self.args)
            if tail:
                cmd.extend(["--", *tail])
        else:
            cmd.append(self.command)
            if self.args:
                cmd.extend(["--", *self.args])
        return cmd, _safe_stdio_environ({}), workdir

    def _build_stdio_command(self) -> tuple[list[str], dict[str, str], str]:
        mode = self.sandbox
        workdir = _cwd(self.cwd)
        if mode in ("", "none"):
            if not self.command:
                raise McpError(f"{self.name}: neither command nor url is configured")
            exe = shutil.which(self.command) or self.command
            return [exe, *self.args], _safe_stdio_environ(self.env), workdir

        if mode in ("docker", "gvisor", "runsc"):
            if not self.image:
                raise McpError(f"{self.name}: sandbox={mode!r} requires 'image'")
            cmd = [
                "docker", "run", "--rm", "-i",
                "--read-only",
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges",
                "--tmpfs", "/tmp:rw,nosuid,noexec,size=64m",
                f"--network={self.network}",
                "-v", f"{workdir}:/workspace",
                "-w", "/workspace",
            ]
            if mode in ("gvisor", "runsc"):
                cmd.append("--runtime=runsc")
            for k, v in self.env.items():
                cmd.extend(["-e", f"{k}={v}"])
            cmd.append(self.image)
            if self.command:
                cmd.append(self.command)
            cmd.extend(self.args)
            return cmd, _safe_stdio_environ({}), workdir

        if mode in ("toolhive", "thv"):
            return self._build_toolhive_command(0, f"miyori-{self.name}")

        raise McpError(f"{self.name}: unsupported sandbox mode {mode!r}")

    def _reader(self, proc: subprocess.Popen[str]):
        assert proc.stdout is not None
        max_line = _max_http_response_bytes()
        buf = getattr(proc.stdout, "buffer", None)
        try:
            while True:
                if buf is not None:
                    raw_bytes = buf.readline(max_line + 1)
                    if not raw_bytes:
                        break
                    if (len(raw_bytes) > max_line and not raw_bytes.endswith(b"\n")) or len(
                        raw_bytes.rstrip(b"\r\n")
                    ) > max_line:
                        self._err = (
                            self._err + f"\n{self.name}: stdio JSON-RPC line exceeded {max_line} bytes"
                        )[-2000:]
                        break
                    line = raw_bytes.decode("utf-8", errors="replace").strip()
                else:
                    raw_line = proc.stdout.readline(max_line + 1)
                    if not raw_line:
                        break
                    if (len(raw_line) > max_line and not raw_line.endswith("\n")) or len(
                        raw_line.rstrip("\r\n").encode("utf-8", "replace")
                    ) > max_line:
                        self._err = (
                            self._err + f"\n{self.name}: stdio JSON-RPC line exceeded {max_line} bytes"
                        )[-2000:]
                        break
                    line = raw_line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                rid = msg.get("id")
                if isinstance(rid, int) and not isinstance(rid, bool):
                    with self._waiters_lock:
                        q = self._waiters.get(rid)
                    if q is not None:
                        with contextlib.suppress(queue.Full):
                            q.put_nowait(msg)
        except (OSError, ValueError):
            pass
        finally:
            with contextlib.suppress(OSError, ValueError):
                proc.stdout.close()
            with self._waiters_lock:
                if self.proc is proc:
                    self._closed_eof = True
                    for q in self._waiters.values():
                        with contextlib.suppress(queue.Full):
                            q.put_nowait(None)

    def _stderr(self, proc: subprocess.Popen[str]):
        assert proc.stderr is not None
        try:
            while True:
                chunk = proc.stderr.readline(4096)
                if not chunk:
                    break
                if isinstance(chunk, bytes):
                    chunk = chunk.decode("utf-8", errors="replace")
                self._err = (self._err + chunk)[-2000:]
        except (OSError, ValueError):
            pass
        finally:
            with contextlib.suppress(OSError, ValueError):
                proc.stderr.close()

    def stop(self):
        with self._rpc_lock:
            try:
                eff_url = self._effective_url
                if self._http is not None:
                    if self._session_id and eff_url:
                        try:
                            self._http.delete(eff_url, headers=self._http_headers(), timeout=5.0)
                        except httpx.HTTPError:
                            pass
                    try:
                        self._http.close()
                    finally:
                        self._http = None
                        self._session_id = ""
                if self._thv_workload:
                    thv = shutil.which("thv") or shutil.which("toolhive")
                    if thv:
                        try:
                            subprocess.run(
                                [thv, "rm", self._thv_workload],
                                env=_safe_stdio_environ({}),
                                capture_output=True,
                                text=True,
                                timeout=15.0,
                                check=False,
                            )
                        except (OSError, subprocess.SubprocessError):
                            pass
                    self._thv_workload = ""
                    self._thv_url = None
                proc = self.proc
                self.proc = None
                if proc is not None:
                    if proc.stdin is not None:
                        with contextlib.suppress(OSError, ValueError):
                            proc.stdin.close()
                    if proc.poll() is None:
                        terminated = False
                        try:
                            from models import registry as _registry
                            _registry._terminate(proc.pid)
                            terminated = True
                        except Exception:
                            terminated = False
                        if not terminated:
                            with contextlib.suppress(OSError):
                                proc.terminate()
                        try:
                            proc.wait(timeout=3)
                        except subprocess.TimeoutExpired:
                            with contextlib.suppress(OSError):
                                proc.kill()
                            with contextlib.suppress(subprocess.TimeoutExpired, OSError):
                                proc.wait(timeout=2)
            finally:
                with self._waiters_lock:
                    self._closed_eof = True
                    for q in self._waiters.values():
                        with contextlib.suppress(queue.Full):
                            q.put_nowait(None)
                    self._waiters.clear()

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
        tp = observability.current_traceparent()
        if tp:
            hdrs["traceparent"] = tp
        if self.name == "eis" and eis_reader.get():
            if not security._is_loopback_host(urlsplit(self._effective_url or "").hostname):
                raise McpRpcError("Employee checks require a loopback EIS sidecar")
            hdrs = {k: v for k, v in hdrs.items() if k.lower() not in ("x-eis-reader-token", "x-eis-agent-token")}
            hdrs["X-EIS-Reader-Token"] = eis_reader.get()
        return hdrs

    def _read_http_body_capped(
        self,
        resp: httpx.Response,
        limit: int = _MAX_HTTP_RESPONSE_BYTES,
        *,
        truncate: bool = False,
    ):
        chunks: list[bytes] = []
        total = 0
        for chunk in resp.iter_bytes():
            if not chunk:
                continue
            if truncate:
                remaining = limit - total
                if remaining <= 0:
                    break
                if len(chunk) > remaining:
                    chunks.append(chunk[:remaining])
                    break
                chunks.append(chunk)
                total += len(chunk)
                if total >= limit:
                    break
            else:
                total += len(chunk)
                if total > limit:
                    raise McpTransportError(f"{self.name}: HTTP response exceeded {limit} bytes")
                chunks.append(chunk)
        return b"".join(chunks)

    def _read_sse_stream_result(self, resp: httpx.Response, rid: int):
        buf: list[str] = []
        last_msg: dict[str, Any] | None = None
        total_bytes = 0
        pending = bytearray()

        def _flush():
            nonlocal last_msg
            if not buf:
                return False, {}
            payload = "\n".join(buf)
            buf.clear()
            try:
                msg = json.loads(payload)
            except ValueError:
                return False, {}
            if isinstance(msg, dict):
                last_msg = msg
                if msg.get("id") == rid:
                    if "error" in msg:
                        raise McpRpcError(f"{self.name}: {msg['error'].get('message', 'rpc error')}")
                    return True, (msg.get("result") or {})
            return False, {}

        def _process_line(raw_line: bytes):
            line = raw_line.rstrip(b"\r").decode("utf-8", "replace")
            if not line:
                return _flush()
            if line.startswith("data:"):
                buf.append(line[5:].lstrip())
            return False, {}

        max_sse_bytes = _max_http_response_bytes()
        for chunk in resp.iter_bytes():
            if not chunk:
                continue
            total_bytes += len(chunk)
            if total_bytes > max_sse_bytes:
                raise McpTransportError(f"{self.name}: SSE response exceeded {max_sse_bytes} bytes")
            pending.extend(chunk)
            while True:
                nl = pending.find(b"\n")
                if nl < 0:
                    break
                raw_line = bytes(pending[:nl])
                del pending[: nl + 1]
                matched, result = _process_line(raw_line)
                if matched:
                    return result

        if pending:
            matched, result = _process_line(bytes(pending))
            if matched:
                return result
        matched, result = _flush()
        if matched:
            return result
        if last_msg and "error" in last_msg:
            raise McpRpcError(f"{self.name}: {last_msg['error'].get('message', 'rpc error')}")
        raise McpTransportError(f"{self.name}: missing SSE result for id {rid}")

    def _reinitialize_http_session(self, expected_sid: str) -> None:
        """Re-establish a dropped stateful HTTP session and re-verify pinned tools_digest."""
        with self._reinit_lock:
            with self._rpc_lock:
                if self._session_id != expected_sid:
                    return
                self._session_id = ""
            self.initialize()
        with self._state_lock:
            if self._schema_drift:
                raise McpRpcError(
                    f"{self.name}: blocked due to MCP tool schema drift; admin reload_mcp required"
                )

    def _http_request(self, method: str, params: dict[str, Any] | None,
                      timeout: float, *, _allow_reinit: bool = True):
        with self._rpc_lock:
            if self._http is None:
                self.start()
            eff_url = self._effective_url
            if self._http is None or eff_url is None:
                raise McpTransportError(f"{self.name}: http client not initialized")
            self._id += 1
            rid = self._id
            sent_sid = self._session_id
            headers = self._http_headers()
            http_cli = self._http
        payload = {"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}
        attempts = 9 if (self.sandbox in ("toolhive", "thv") and not self._initialized) else 1
        need_reinit = False
        for idx in range(attempts):
            try:
                with http_cli.stream("POST", eff_url, json=payload, headers=headers, timeout=timeout) as resp:
                    if resp.status_code in (502, 503) and idx + 1 < attempts:
                        time.sleep(0.25)
                        continue
                    if (
                        resp.status_code == 404
                        and sent_sid
                        and _allow_reinit
                        and method not in ("initialize", "tools/list")
                    ):
                        # Release the 404 HTTP stream before re-initializing the stateful session.
                        need_reinit = True
                        break
                    if resp.status_code >= 500:
                        snippet = self._read_http_body_capped(resp, limit=4096, truncate=True).decode("utf-8", "replace")[:300]
                        raise McpTransportError(f"{self.name}: HTTP {resp.status_code}: {snippet}")
                    if resp.status_code >= 400:
                        snippet = self._read_http_body_capped(resp, limit=4096, truncate=True).decode("utf-8", "replace")[:300]
                        raise McpRpcError(f"{self.name}: HTTP {resp.status_code}: {snippet}")
                    sid = resp.headers.get("mcp-session-id")
                    if sid:
                        with self._rpc_lock:
                            self._session_id = sid
                    ctype = (resp.headers.get("content-type") or "").lower()
                    if "text/event-stream" in ctype:
                        return self._read_sse_stream_result(resp, rid)
                    raw_body = self._read_http_body_capped(resp, limit=_max_http_response_bytes())
                    try:
                        msg = json.loads(raw_body.decode("utf-8", "replace"))
                    except ValueError as exc:
                        raise McpTransportError(f"{self.name}: invalid JSON response: {exc}") from exc
                    if isinstance(msg, dict) and "error" in msg:
                        raise McpRpcError(f"{self.name}: {msg['error'].get('message', 'rpc error')}")
                    return (msg.get("result") or {}) if isinstance(msg, dict) else {}
            except (httpx.ConnectError, httpx.ReadError) as exc:
                if idx + 1 < attempts:
                    time.sleep(0.25)
                    continue
                raise McpTransportError(f"{self.name}: {type(exc).__name__}: {exc}") from exc
            except httpx.HTTPError as exc:
                raise McpTransportError(f"{self.name}: {type(exc).__name__}: {exc}") from exc
        if need_reinit:
            self._reinitialize_http_session(sent_sid)
            return self._http_request(method, params, timeout, _allow_reinit=False)
        raise McpTransportError(f"{self.name}: HTTP request exhausted retries")

    def _http_notify(self, method: str, params: dict[str, Any] | None):
        with self._rpc_lock:
            if self._http is None:
                self.start()
            eff_url = self._effective_url
            if self._http is None or eff_url is None:
                raise McpTransportError(f"{self.name}: http client not initialized")
            headers = self._http_headers()
            http_cli = self._http
        payload = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        try:
            with http_cli.stream("POST", eff_url, json=payload, headers=headers, timeout=15.0) as resp:
                sid = resp.headers.get("mcp-session-id")
                if sid:
                    with self._rpc_lock:
                        self._session_id = sid
                if resp.status_code >= 500:
                    snippet = self._read_http_body_capped(resp, limit=4096, truncate=True).decode("utf-8", "replace")[:300]
                    raise McpTransportError(f"{self.name}: notify HTTP {resp.status_code}: {snippet}")
                if resp.status_code not in (200, 202, 204):
                    snippet = self._read_http_body_capped(resp, limit=4096, truncate=True).decode("utf-8", "replace")[:300]
                    raise McpRpcError(f"{self.name}: notify HTTP {resp.status_code}: {snippet}")
        except httpx.HTTPError as exc:
            raise McpTransportError(f"{self.name}: {type(exc).__name__}: {exc}") from exc

    def _send(self, payload: dict[str, Any]) -> None:
        if not self.proc or self.proc.poll() is not None or self.proc.stdin is None:
            raise McpTransportError(f"{self.name}: process is not running {self._err[-300:]}")
        try:
            self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()
        except OSError as exc:
            raise McpTransportError(f"{self.name}: {exc}") from exc

    def _await_waiter(self, waiter: queue.Queue[dict[str, Any] | None], rid: int, timeout: float) -> dict[str, Any]:
        try:
            msg = waiter.get(timeout=max(0.05, float(timeout)))
        except queue.Empty:
            raise McpTransportError(f"{self.name}: response timeout") from None
        if msg is None:
            raise McpTransportError(f"{self.name}: process closed stdout {self._err[-300:]}")
        if not isinstance(msg, dict) or msg.get("id") != rid:
            raise McpTransportError(f"{self.name}: mismatched stdio response")
        if "error" in msg:
            raise McpRpcError(f"{self.name}: {msg['error'].get('message', 'rpc error')}")
        return msg.get("result") or {}

    def request(self, method: str, params: dict[str, Any] | None = None,
                timeout: float = 60) -> dict[str, Any]:
        if self._effective_url:
            return self._http_request(method, params, timeout)
        waiter: queue.Queue[dict[str, Any] | None] = queue.Queue(maxsize=1)
        with self._rpc_lock:
            self._id += 1
            rid = self._id
            with self._waiters_lock:
                if self._closed_eof:
                    raise McpTransportError(f"{self.name}: process closed stdout {self._err[-300:]}")
                self._waiters[rid] = waiter
            try:
                self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
            except BaseException:
                with self._waiters_lock:
                    self._waiters.pop(rid, None)
                raise
        try:
            return self._await_waiter(waiter, rid, timeout)
        finally:
            with self._waiters_lock:
                self._waiters.pop(rid, None)

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        if self._effective_url:
            self._http_notify(method, params)
            return
        with self._rpc_lock:
            self._send({"jsonrpc": "2.0", "method": method, "params": params or {}})

    # ---------- lifecycle ----------
    def initialize(self) -> list[dict[str, Any]]:
        self.start()
        self.request("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}, "roots": {"listChanged": False}},
            "clientInfo": {"name": "miyori-agent", "version": "0.1"},
        }, timeout=30)
        self.notify("notifications/initialized")
        listed = self.request("tools/list", {}, timeout=30)
        tools_list = (listed.get("tools", []) if isinstance(listed, dict) else []) or []
        digest = tools_digest(tools_list)
        with self._state_lock:
            if self._schema_drift:
                if self._tools_sha256 and digest != self._tools_sha256:
                    self._schema_drift_sha256 = digest
                    self._schema_drift_ts = time.time()
                    self._last_error = (
                        f"{self.name}: MCP tool schema drift detected "
                        f"(pinned {self._tools_sha256[:12]}, got {digest[:12]}); admin reload_mcp required"
                    )
            elif self._tools_sha256 and digest != self._tools_sha256:
                self._schema_drift = True
                self._schema_drift_sha256 = digest
                self._schema_drift_ts = time.time()
                self._last_error = (
                    f"{self.name}: MCP tool schema drift detected "
                    f"(pinned {self._tools_sha256[:12]}, got {digest[:12]}); admin reload_mcp required"
                )
            else:
                self._tools = tools_list
                self._tools_sha256 = digest
                self._schema_drift = False
                self._schema_drift_sha256 = ""
                self._schema_drift_ts = None
                self._last_error = ""
            self._initialized = True
            self._cb_state = "closed"
            self._consecutive_failures = 0
            self._half_open_in_flight = False
            self._last_ok_ts = time.time()
            pinned_tools = list(self._tools)
        return pinned_tools

    def health_probe(self, timeout: float = 5.0) -> dict[str, Any]:
        """Run a non-destructive tools/list probe (and respawn dead transport if needed)."""
        allowed, was_half_open, retry_after, epoch = self._allow_call()
        t0 = time.perf_counter()
        if not allowed:
            snap = self.snapshot()
            snap["probe_ok"] = False
            snap["probe_error"] = f"circuit open (retry in {retry_after:.1f}s)"
            return snap
        released = False
        probe_ok = False
        probe_error = ""
        try:
            with self._waiters_lock:
                stdio_closed = self._closed_eof
            needs_init = not self._initialized or (
                not self._effective_url and (self.proc is None or self.proc.poll() is not None or stdio_closed)
            )
            if needs_init:
                if not self._effective_url:
                    self.stop()
                self.initialize()
                released = True
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                with self._state_lock:
                    drift_detected = self._schema_drift
                    if drift_detected:
                        probe_error = self._last_error or (
                            f"{self.name}: MCP tool schema drift detected; admin reload_mcp required"
                        )
                    self._last_probe_ts = time.time()
                    self._last_probe_ok = not drift_detected
                    self._last_probe_ms = round(elapsed_ms, 2)
                self._record_transport_ok(epoch, clear_error=not drift_detected)
                probe_ok = not drift_detected
            else:
                listed = self.request("tools/list", {}, timeout=max(0.2, float(timeout)))
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                drift_detected = False
                with self._state_lock:
                    if isinstance(listed, dict) and isinstance(listed.get("tools"), list):
                        new_digest = tools_digest(listed["tools"])
                        if self._schema_drift:
                            drift_detected = True
                            if self._tools_sha256 and new_digest != self._tools_sha256:
                                self._schema_drift_sha256 = new_digest
                                self._schema_drift_ts = time.time()
                                self._last_error = (
                                    f"{self.name}: MCP tool schema drift detected "
                                    f"(pinned {self._tools_sha256[:12]}, got {new_digest[:12]}); admin reload_mcp required"
                                )
                            probe_error = self._last_error or (
                                f"{self.name}: MCP tool schema drift detected; admin reload_mcp required"
                            )
                        elif self._tools_sha256 and new_digest != self._tools_sha256:
                            drift_detected = True
                            self._schema_drift = True
                            self._schema_drift_sha256 = new_digest
                            self._schema_drift_ts = time.time()
                            probe_error = (
                                f"{self.name}: MCP tool schema drift detected "
                                f"(pinned {self._tools_sha256[:12]}, got {new_digest[:12]}); admin reload_mcp required"
                            )
                            self._last_error = probe_error
                        else:
                            self._tools = listed["tools"]
                            self._tools_sha256 = new_digest
                    elif self._schema_drift:
                        drift_detected = True
                        probe_error = self._last_error or (
                            f"{self.name}: MCP tool schema drift detected; admin reload_mcp required"
                        )
                    self._last_probe_ts = time.time()
                    self._last_probe_ok = not drift_detected
                    self._last_probe_ms = round(elapsed_ms, 2)
                self._record_transport_ok(epoch, clear_error=not drift_detected)
                released = True
                probe_ok = not drift_detected
        except McpRpcError as exc:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            probe_error = _scrub_secret_text(str(exc))[:300]
            self._record_transport_ok(epoch, clear_error=False)
            released = True
            with self._state_lock:
                self._last_probe_ts = time.time()
                self._last_probe_ok = False
                self._last_probe_ms = round(elapsed_ms, 2)
                self._last_error = probe_error
        except (McpTransportError, McpError, OSError) as exc:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            probe_error = _scrub_secret_text(str(exc))[:300]
            self._record_transport_failure(probe_error, was_half_open=was_half_open, epoch=epoch)
            released = True
            with self._state_lock:
                self._last_probe_ts = time.time()
                self._last_probe_ok = False
                self._last_probe_ms = round(elapsed_ms, 2)
        finally:
            if was_half_open and not released:
                self._release_half_open(epoch)
        snap = self.snapshot()
        snap["probe_ok"] = probe_ok
        if probe_error:
            snap["probe_error"] = probe_error
        return snap

    def call(self, tool: str, arguments: dict[str, Any], timeout: float | None = None):
        srv_name = (self.name or "").strip().lower()
        if eis_reader.get() and (srv_name != "eis" or not self._effective_url
                                or tool not in {"eis_search_products", "eis_get_product"}):
            raise McpRpcError("Tool unavailable for catalog readers")
        with self._state_lock:
            has_drift = self._schema_drift
        if has_drift:
            raise McpRpcError(f"{self.name}: blocked due to MCP tool schema drift; admin reload_mcp required")
        eff_timeout = max(self.timeout, 120.0) if timeout is None else float(timeout)
        t0 = time.perf_counter()

        from . import ctx_index as _ctx_idx, store as _store, tools as _tools
        scope_owner = str(_ctx_idx.current_ctx_scope().get("owner") or "").strip()
        admin_user = os.environ.get("MIYORI_USER", "miyori")
        is_member_scope = bool(
            scope_owner
            and scope_owner != admin_user
            and _store.get_user_public(scope_owner, admin_user=admin_user).get("role") != "admin"
        )
        call_args = dict(arguments or {})
        if is_member_scope:
            is_catalog_reader_call = (
                bool(eis_reader.get())
                and srv_name == "eis"
                and tool in {"eis_search_products", "eis_get_product"}
            )
            if not is_catalog_reader_call and srv_name not in member_allowed_mcp_servers():
                raise McpRpcError(f"{self.name}: tool requires admin permission")
            if srv_name == "comfy" and tool == "comfy_status" and str(call_args.get("switch_profile") or "").strip():
                raise McpRpcError("comfy.comfy_status: switch_profile requires admin permission")
            if srv_name in ("docs", "media", "comfy"):
                ws_root = WORKSPACE.resolve()
                allowed_roots = [
                    (ws_root / "users" / scope_owner).resolve(),
                    (ws_root / "projects" / scope_owner).resolve(),
                ]
                active_root = _tools._active_local_root().expanduser().resolve()
                if not any(active_root == r or active_root.is_relative_to(r) for r in allowed_roots):
                    active_root = (ws_root / "users" / scope_owner / "scratch").resolve()
                if srv_name == "docs" and tool == "doc_list" and not str(call_args.get("path") or "").strip():
                    call_args["path"] = active_root.relative_to(ws_root).as_posix()

                def _validate_member_path(raw_val: str, *, allow_root_dir: bool = False) -> str:
                    clean_val = raw_val.strip()
                    norm_str = clean_val.replace("\\", "/")
                    p_obj = Path(clean_val).expanduser()
                    if norm_str.startswith("/") and not p_obj.is_absolute():
                        raise McpRpcError(f"{self.name}.{tool}: path outside member workspace sandbox: {clean_val}")
                    norm_rel = norm_str.lstrip("/")
                    top_seg = norm_rel.split("/", 1)[0].lower()
                    if p_obj.is_absolute():
                        resolved = p_obj.resolve()
                    elif top_seg in ("users", "projects", "mcp", "skills"):
                        resolved = (ws_root / norm_rel).resolve()
                    else:
                        resolved = (active_root / clean_val).resolve()
                    if allow_root_dir:
                        in_allowed = any(resolved == r or resolved.is_relative_to(r) for r in allowed_roots)
                    else:
                        in_allowed = any(resolved != r and resolved.is_relative_to(r) for r in allowed_roots)
                    if not in_allowed or not resolved.is_relative_to(ws_root):
                        raise McpRpcError(f"{self.name}.{tool}: path outside member workspace sandbox: {clean_val}")
                    return resolved.relative_to(ws_root).as_posix()

                allow_root_dir = srv_name == "docs" and tool == "doc_list"
                for key in ("path", "output_path", "input_path", "image_path", "video_path", "source", "destination"):
                    raw_val = call_args.get(key)
                    if not isinstance(raw_val, str) or not raw_val.strip():
                        continue
                    call_args[key] = _validate_member_path(raw_val, allow_root_dir=allow_root_dir and key == "path")

                raw_paths = call_args.get("paths")
                if isinstance(raw_paths, list):
                    safe_paths: list[str] = []
                    for elem in raw_paths:
                        if not isinstance(elem, str) or not elem.strip():
                            raise McpRpcError(f"{self.name}.{tool}: invalid path entry in member workspace sandbox")
                        safe_paths.append(_validate_member_path(elem))
                    call_args["paths"] = safe_paths
                elif isinstance(raw_paths, str) and raw_paths.strip():
                    call_args["paths"] = _validate_member_path(raw_paths)
        if srv_name == "comfy" and tool == "gen_video":
            call_args.pop("output_subdir", None)
            has_subdir_prop = any(
                t.get("name") == tool
                and "output_subdir" in ((t.get("inputSchema") or {}).get("properties") or {})
                for t in self._tools
            )
            if has_subdir_prop and is_member_scope:
                call_args["output_subdir"] = f"users/{scope_owner}/media"

        allowed, was_half_open, retry_after, epoch = self._allow_call()
        if not allowed:
            err = f"{self.name}: circuit open (retry in {retry_after:.1f}s)"
            record_call_log(
                server=self.name, tool=tool, args=arguments, ok=False,
                latency_ms=(time.perf_counter() - t0) * 1000.0, error=err, status="circuit_open",
            )
            raise McpCircuitOpenError(err)

        released = False
        try:
            with self._state_lock:
                self._total_calls += 1

            if not self._effective_url and (self.command or self.image):
                with self._waiters_lock:
                    stdio_closed = self._closed_eof
                with self._state_lock:
                    is_init = self._initialized
                proc_dead = self.proc is None or self.proc.poll() is not None or stdio_closed
                if proc_dead and (was_half_open or not is_init):
                    with self._rpc_lock:
                        with self._waiters_lock:
                            stdio_closed = self._closed_eof
                        with self._state_lock:
                            is_init = self._initialized
                        proc_dead = self.proc is None or self.proc.poll() is not None or stdio_closed
                        if proc_dead and (was_half_open or not is_init):
                            self.stop()
                            self.initialize()
                            with self._state_lock:
                                respawn_drift = self._schema_drift
                            if respawn_drift:
                                raise McpRpcError(
                                    f"{self.name}: blocked due to MCP tool schema drift; admin reload_mcp required"
                                )
            res = self.request("tools/call", {"name": tool, "arguments": call_args}, timeout=eff_timeout)
            self._record_transport_ok(epoch, clear_error=True)
            released = True
        except McpRpcError as exc:
            self._record_transport_ok(epoch, clear_error=False)
            released = True
            with self._state_lock:
                self._total_errors += 1
            record_call_log(
                server=self.name, tool=tool, args=arguments, ok=False,
                latency_ms=(time.perf_counter() - t0) * 1000.0, error=str(exc), status="rpc_error",
            )
            raise
        except (McpTransportError, McpError, OSError) as exc:
            self._record_transport_failure(str(exc), was_half_open=was_half_open, epoch=epoch)
            released = True
            with self._state_lock:
                self._total_errors += 1
            record_call_log(
                server=self.name, tool=tool, args=arguments, ok=False,
                latency_ms=(time.perf_counter() - t0) * 1000.0, error=str(exc), status="transport_error",
            )
            raise
        finally:
            if was_half_open and not released:
                self._release_half_open(epoch)

        parts: list[str] = []
        for item in res.get("content", []) or []:
            if not isinstance(item, dict):
                continue
            itype = item.get("type")
            if itype == "text":
                txt_part = item.get("text", "")
                if (
                    srv_name == "comfy"
                    and tool == "gen_video"
                    and is_member_scope
                    and txt_part.lstrip().startswith("{")
                ):
                    txt_part = _relocate_member_video_media(txt_part, scope_owner)
                parts.append(txt_part)
            elif itype == "image":
                raw_b64 = item.get("data") or ""
                mime = str(item.get("mimeType") or "image/png")
                ext = {
                    "image/png": "png", "image/jpeg": "jpg", "image/webp": "webp",
                    "image/gif": "gif", "image/bmp": "bmp",
                }.get(mime.lower(), "png")
                try:
                    blob = base64.b64decode(raw_b64, validate=True)
                    if is_member_scope:
                        media_dir = WORKSPACE / "users" / scope_owner / "media"
                    else:
                        media_dir = WORKSPACE / "media"
                    media_dir.mkdir(parents=True, exist_ok=True)
                    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", self.name) or "mcp"
                    media_action = {"upscale_image": "upscale_", "gen_image": "gen_image_"}.get(tool, "") if self.name == "comfy" else ""
                    fname = f"mcp_{slug}_{media_action}{int(time.time())}_{uuid.uuid4().hex[:8]}.{ext}"
                    (media_dir / fname).write_bytes(blob)
                    rel_media = f"users/{scope_owner}/media/{fname}" if is_member_scope else f"media/{fname}"
                    parts.append(f"[image saved: {rel_media} ({len(blob)} bytes, {mime})]")
                except (ValueError, OSError) as exc:
                    parts.append(f"[image decode error: {exc}]")
            elif itype == "resource":
                res_obj = item.get("resource", {})
                if isinstance(res_obj, dict) and res_obj.get("mimeType") == WIDGET_MIME_TYPE:
                    valid_widgets = extract_mcp_widgets(res_obj)
                    if valid_widgets:
                        parts.append(json.dumps({"miyori_widgets": valid_widgets}, ensure_ascii=False))
                else:
                    parts.append(json.dumps(res_obj, ensure_ascii=False)[:4000])
        text = "\n".join(p for p in parts if p).strip()
        is_err = bool(res.get("isError"))
        if is_err:
            with self._state_lock:
                self._total_errors += 1
        record_call_log(
            server=self.name,
            tool=tool,
            args=arguments,
            ok=not is_err,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
            error=text[:240] if is_err else "",
            status="tool_error" if is_err else "ok",
        )
        return {"ok": not is_err, "content": text[:20000] or "(empty)"}


def _relocate_member_video_media(raw_json: str, owner: str) -> str:
    """Move legacy shared-workspace comfy gen_video outputs into users/<owner>/media."""
    try:
        data = json.loads(raw_json)
    except ValueError:
        return raw_json
    if not isinstance(data, dict) or not isinstance(data.get("files"), list):
        return raw_json
    ws_root = WORKSPACE.resolve()
    shared_dir = (ws_root / "media").resolve()
    member_dir = (ws_root / "users" / owner / "media").resolve()
    if ws_root not in member_dir.parents:
        return raw_json
    changed = False
    for entry in data["files"]:
        if not isinstance(entry, dict):
            continue
        ws_rel = str(entry.get("workspace_path") or "").strip()
        if not ws_rel.startswith("media/"):
            continue
        src = (ws_root / ws_rel).resolve()
        if shared_dir in src.parents and src.is_file():
            member_dir.mkdir(parents=True, exist_ok=True)
            dst = member_dir / src.name
            shutil.move(str(src), str(dst))
            entry["workspace_path"] = f"users/{owner}/media/{src.name}"
            changed = True
    return json.dumps(data, ensure_ascii=False) if changed else raw_json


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
        image = spec.get("image") or ""
        sandbox = spec.get("sandbox") or ""
        url = spec.get("url")
        if not command and not url and not (sandbox and image):
            continue
        if isinstance(url, str) and url.strip():
            try:
                security.validate_provider_base_url(url)
            except ValueError:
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
            sandbox=str(sandbox),
            image=str(image),
            network=str(spec.get("network") or "none"),
        ))
    return servers
