"""W3C traceparent propagation, secret-redacted JSONL turn spans, and optional OTLP/HTTP export.

Zero external OpenTelemetry SDK dependency: uses Python stdlib + existing `httpx` so
the direct engine path stays overhead-free unless `MIYORI_TURN_LOG` or
`MIYORI_OTLP_ENDPOINT` is explicitly configured.
"""
from __future__ import annotations

import atexit
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
import contextvars
import json
import os
from pathlib import Path
import re
import secrets
import threading
import time
from typing import Any
from urllib.parse import quote

import httpx

from . import security

_TRACEPARENT_RE = re.compile(r"^([0-9a-f]{2})-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$", re.IGNORECASE)
_SECRET_KEY_NAMES = (
    r"authorization|x-api-key|x-eis-agent-token|api[_-]?key|password|passwd|secret|"
    r"access[_-]?token|refresh[_-]?token|private[_-]?key|miyori_session|token"
)
_JSON_SECRET_RE = re.compile(
    rf"""(?i)(?P<prefix>["'](?:{_SECRET_KEY_NAMES})["']\s*:\s*)(?P<q>["'])(?:\\.|(?!(?P=q))[^\\])*(?P=q)"""
)
_URL_USERINFO_RE = re.compile(r"(https?://)([^:/\s@]+):([^@/\s]+)@")
_QUERY_SECRET_RE = re.compile(
    rf"(?i)([?&](?:{_SECRET_KEY_NAMES}|key|auth|credential)=)[^&\s\"'#;]+"
)
_COOKIE_HDR_RE = re.compile(r"(?i)((?:set-)?cookie\s*[:=]\s*)[^\r\n]+")
_SECRET_RE = re.compile(
    r"(?i)"
    r"(?:authorization\s*[:=]\s*(?:bearer|basic|token)\s+[^\s,;\"'&#]+)"
    r"|(?:bearer\s+[^\s,;\"'&#]+)"
    r"|(?:basic\s+[A-Za-z0-9+/=]{8,})"
    rf"|(?:(?:{_SECRET_KEY_NAMES})\s*[:=]\s*(?:\"[^\"]*\"|'[^']*'|[^\s,;\"'&#]+))"
    r"|\b(?:sk-(?:ant-|proj-)?[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"glpat-[A-Za-z0-9_-]{16,}|AIzaSy[A-Za-z0-9_-]{20,}|hf_[A-Za-z0-9]{20,})"
)

_TRACE_CTX: contextvars.ContextVar[dict[str, str]] = contextvars.ContextVar(
    "miyori_trace_ctx", default={}
)
_LOG_LOCK = threading.Lock()
_MAX_TURN_LOG_BYTES = 50 * 1024 * 1024
_EXPORT_LOCK = threading.Lock()
_EXPORT_POOL: ThreadPoolExecutor | None = None
_EXPORT_INFLIGHT = 0
_MAX_EXPORT_PENDING = 256


def _submit_export(fn, *args) -> bool:
    global _EXPORT_POOL, _EXPORT_INFLIGHT
    with _EXPORT_LOCK:
        if _EXPORT_INFLIGHT >= _MAX_EXPORT_PENDING:
            return False
        if _EXPORT_POOL is None:
            _EXPORT_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="miyori-obs")
            atexit.register(_EXPORT_POOL.shutdown, wait=False, cancel_futures=True)
        pool = _EXPORT_POOL
        _EXPORT_INFLIGHT += 1

    def _run() -> None:
        global _EXPORT_INFLIGHT
        try:
            fn(*args)
        finally:
            with _EXPORT_LOCK:
                _EXPORT_INFLIGHT = max(0, _EXPORT_INFLIGHT - 1)

    try:
        pool.submit(_run)
        return True
    except RuntimeError:
        with _EXPORT_LOCK:
            _EXPORT_INFLIGHT = max(0, _EXPORT_INFLIGHT - 1)
        return False


def _append_turn_log_line(path: Path, line: str) -> None:
    with _LOG_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            if path.is_file() and path.stat().st_size >= _MAX_TURN_LOG_BYTES:
                backup = path.with_name(path.name + ".1")
                os.replace(path, backup)
        except OSError:
            pass
        if os.name != "nt":
            flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(path, flags, 0o600)
            if hasattr(os, "fchmod"):
                with suppress(OSError):
                    os.fchmod(fd, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        else:
            with path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")


def redact_text(raw: str | None) -> str:
    s = str(raw or "")
    if not s:
        return ""
    s = _URL_USERINFO_RE.sub(r"\1[REDACTED]@", s)
    s = _QUERY_SECRET_RE.sub(r"\1[REDACTED]", s)
    s = _JSON_SECRET_RE.sub(r"\g<prefix>\g<q>[REDACTED]\g<q>", s)
    s = _COOKIE_HDR_RE.sub(r"\1[REDACTED]", s)
    return _SECRET_RE.sub(lambda _m: "[REDACTED]", s)


def parse_traceparent(header: str | None) -> tuple[str, str, str] | None:
    clean = (header or "").strip()
    if not clean:
        return None
    m = _TRACEPARENT_RE.fullmatch(clean)
    if not m:
        return None
    version, trace_id, span_id, flags = (g.lower() for g in m.groups())
    if version != "00" or trace_id == "0" * 32 or span_id == "0" * 16:
        return None
    return trace_id, span_id, flags


def new_trace_id() -> str:
    return secrets.token_hex(16)


def new_span_id() -> str:
    return secrets.token_hex(8)


def derive_trace_context(incoming_header: str | None = None) -> dict[str, str]:
    parsed = parse_traceparent(incoming_header)
    if parsed is not None:
        trace_id, parent_span_id, flags = parsed
    else:
        trace_id, parent_span_id, flags = new_trace_id(), "", "01"
    span_id = new_span_id()
    return {
        "trace_id": trace_id,
        "span_id": span_id,
        "parent_span_id": parent_span_id,
        "trace_flags": flags,
        "traceparent": f"00-{trace_id}-{span_id}-{flags}",
    }


def set_trace_context(incoming_header: str | None = None) -> tuple[Any, dict[str, str]]:
    ctx = derive_trace_context(incoming_header)
    token = _TRACE_CTX.set(ctx)
    return token, ctx


def reset_trace_context(token: Any) -> None:
    _TRACE_CTX.reset(token)


def current_trace_context() -> dict[str, str]:
    return dict(_TRACE_CTX.get() or {})


def current_traceparent() -> str:
    return str((_TRACE_CTX.get() or {}).get("traceparent") or "")


def current_trace_id() -> str:
    return str((_TRACE_CTX.get() or {}).get("trace_id") or "")


def build_otlp_payload(span: dict[str, Any]) -> dict[str, Any]:
    start_ns = int(round(float(span.get("started_epoch") or time.time()) * 1_000_000_000))
    wall_ms = float(span.get("wall_ms") or 0.0)
    end_ns = max(start_ns + 1, start_ns + int(round(wall_ms * 1_000_000)))
    attrs = []
    for k, v in (
        ("miyori.turn.id", span.get("turn_id")),
        ("miyori.session.id", span.get("session_id")),
        ("miyori.owner", span.get("owner")),
        ("miyori.model", span.get("model")),
        ("miyori.status", span.get("status")),
        ("miyori.steps", span.get("steps")),
        ("miyori.ttft_ms", span.get("ttft_ms")),
        ("miyori.decode_tok_s", span.get("decode_tok_s")),
        ("miyori.wall_ms", span.get("wall_ms")),
        ("llm.usage.prompt_tokens", span.get("prompt_tokens")),
        ("llm.usage.completion_tokens", span.get("completion_tokens")),
        ("llm.usage.total_tokens", span.get("total_tokens")),
    ):
        if v is None or v == "":
            continue
        if isinstance(v, bool):
            val_obj: dict[str, Any] = {"boolValue": v}
        elif isinstance(v, int):
            val_obj = {"intValue": str(v)}
        elif isinstance(v, float):
            val_obj = {"doubleValue": v}
        else:
            val_obj = {"stringValue": redact_text(str(v))}
        attrs.append({"key": k, "value": val_obj})

    span_obj: dict[str, Any] = {
        "traceId": span.get("trace_id") or new_trace_id(),
        "spanId": span.get("span_id") or new_span_id(),
        "name": "miyori.turn",
        "kind": 2,  # SPAN_KIND_SERVER
        "startTimeUnixNano": str(start_ns),
        "endTimeUnixNano": str(end_ns),
        "attributes": attrs,
        "status": {
            "code": 2 if span.get("status") == "failed" else 1,
            "message": redact_text(str(span.get("error") or ""))[:500],
        },
    }
    if span.get("parent_span_id"):
        span_obj["parentSpanId"] = span["parent_span_id"]

    return {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": "miyori-agent"}},
                    ]
                },
                "scopeSpans": [
                    {
                        "scope": {"name": "miyori.observability", "version": "1.0"},
                        "spans": [span_obj],
                    }
                ],
            }
        ]
    }


def _post_otlp_sync(endpoint: str, payload: dict[str, Any]) -> None:
    url = endpoint.rstrip("/")
    if not url.endswith("/v1/traces"):
        url = f"{url}/v1/traces"
    try:
        is_local = security.is_local_url(url)
        with httpx.Client(timeout=3.0, trust_env=not is_local) as cli:
            cli.post(url, json=payload, headers={"content-type": "application/json"})
    except Exception:  # noqa: BLE001 - OTLP collector outage must never affect user turns
        pass


def record_turn_span(
    *,
    turn_id: str,
    session_id: str,
    owner: str,
    model: str,
    status: str,
    steps: int,
    wall_ms: float | None = None,
    ttft_ms: float | None = None,
    decode_tok_s: float | None = None,
    usage: dict[str, Any] | None = None,
    error: str = "",
    started_epoch: float | None = None,
    trace_ctx: dict[str, str] | None = None,
    async_otlp: bool = True,
    catalog_stages: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    ctx = dict(trace_ctx or current_trace_context() or {})
    trace_id = ctx.get("trace_id") or new_trace_id()
    span_id = ctx.get("span_id") or new_span_id()
    u = usage or {}
    span: dict[str, Any] = {
        "ts": time.time(),
        "started_epoch": float(started_epoch or time.time()),
        "trace_id": trace_id,
        "span_id": span_id,
        "parent_span_id": ctx.get("parent_span_id") or "",
        "traceparent": ctx.get("traceparent") or f"00-{trace_id}-{span_id}-01",
        "turn_id": turn_id,
        "session_id": session_id,
        "owner": redact_text(owner),
        "model": redact_text(model),
        "status": status,
        "steps": int(steps),
        "wall_ms": round(float(wall_ms), 2) if wall_ms is not None else None,
        "ttft_ms": round(float(ttft_ms), 2) if ttft_ms is not None else None,
        "decode_tok_s": round(float(decode_tok_s), 2) if decode_tok_s is not None else None,
        "prompt_tokens": int(u.get("prompt_tokens") or 0),
        "completion_tokens": int(u.get("completion_tokens") or 0),
        "total_tokens": int(u.get("total_tokens") or 0),
        "error": redact_text(error)[:500],
    }
    if catalog_stages is not None:
        # Reader traces carry correlation IDs and bounded timings only. Remove
        # identity and free-form fields before any configured log or exporter.
        for key in ("owner", "session_id", "turn_id", "model", "error"):
            span.pop(key)
        safe_stages = []
        for timing in catalog_stages:
            stage, tool, ms = timing.get("stage"), timing.get("tool", ""), timing.get("ms")
            if stage not in ("status", "rules", "model", "tool", "eis", "render"):
                continue
            if type(ms) not in (int, float) or not 0 <= ms < 86_400_000:
                continue
            item = {"stage": stage, "ms": round(ms, 2)}
            if stage in ("tool", "eis"):
                if tool not in ("eis_search_products", "eis_get_product"):
                    continue
                item["tool"] = tool
            safe_stages.append(item)
        span["stages"] = safe_stages

    log_target = (os.environ.get("MIYORI_TURN_LOG") or "").strip()
    if log_target:
        p = Path(log_target).expanduser()
        line = json.dumps(span, ensure_ascii=False)
        try:
            _append_turn_log_line(p, line)
        except OSError:
            pass

    otlp_endpoint = (os.environ.get("MIYORI_OTLP_ENDPOINT") or "").strip()
    if otlp_endpoint:
        payload = build_otlp_payload(span)
        if async_otlp:
            _submit_export(_post_otlp_sync, otlp_endpoint, payload)
        else:
            _post_otlp_sync(otlp_endpoint, payload)

    lf = _langfuse_auth()
    if lf is not None:
        lf_host, lf_pk, lf_sk = lf
        lf_batch = build_langfuse_batch(span)
        if async_otlp:
            _submit_export(_post_langfuse_sync, lf_host, lf_pk, lf_sk, lf_batch)
        else:
            _post_langfuse_sync(lf_host, lf_pk, lf_sk, lf_batch)

    return span


def _langfuse_auth() -> tuple[str, str, str] | None:
    host = (os.environ.get("MIYORI_LANGFUSE_HOST") or "").strip().rstrip("/")
    pk = (os.environ.get("MIYORI_LANGFUSE_PUBLIC_KEY") or "").strip()
    sk = (os.environ.get("MIYORI_LANGFUSE_SECRET_KEY") or "").strip()
    if host and pk and sk:
        return host, pk, sk
    return None


def langfuse_status() -> dict[str, Any]:
    host = (os.environ.get("MIYORI_LANGFUSE_HOST") or "").strip().rstrip("/")
    return {
        "ok": True,
        "configured": _langfuse_auth() is not None,
        "host": host,
    }


def _iso_utc(epoch: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def build_langfuse_batch(span: dict[str, Any]) -> dict[str, Any]:
    """Build secret-redacted Langfuse ``/api/public/ingestion`` batch payload."""
    started = float(span.get("started_epoch") or time.time())
    wall_ms = float(span.get("wall_ms") or 0.0)
    ended = started + max(0.001, wall_ms / 1000.0)
    trace_id = str(span.get("trace_id") or new_trace_id())
    gen_id = str(span.get("span_id") or new_span_id())
    turn_id = str(span.get("turn_id") or "")
    meta = {
        "turn_id": turn_id,
        "status": span.get("status"),
        "steps": span.get("steps"),
        "ttft_ms": span.get("ttft_ms"),
        "decode_tok_s": span.get("decode_tok_s"),
        "wall_ms": span.get("wall_ms"),
        "error": redact_text(str(span.get("error") or ""))[:500],
    }
    raw_sid = str(span.get("session_id") or "").strip()
    raw_uid = redact_text(str(span.get("owner") or "")).strip()
    trace_body: dict[str, Any] = {
        "id": trace_id,
        "name": "miyori.turn",
        "metadata": meta,
    }
    if raw_sid:
        trace_body["sessionId"] = raw_sid
    if raw_uid:
        trace_body["userId"] = raw_uid

    batch: list[dict[str, Any]] = [
        {
            "id": f"tr-{trace_id[:16]}-{turn_id[:12]}",
            "type": "trace-create",
            "timestamp": _iso_utc(started),
            "body": trace_body,
        },
        {
            "id": f"gen-{gen_id}-{turn_id[:12]}",
            "type": "generation-create",
            "timestamp": _iso_utc(started),
            "body": {
                "id": gen_id,
                "traceId": trace_id,
                "name": "miyori.llm",
                "startTime": _iso_utc(started),
                "endTime": _iso_utc(ended),
                "model": redact_text(str(span.get("model") or "")),
                "usage": {
                    "input": int(span.get("prompt_tokens") or 0),
                    "output": int(span.get("completion_tokens") or 0),
                    "total": int(span.get("total_tokens") or 0),
                },
                "metadata": meta,
                "level": "ERROR" if span.get("status") == "failed" else "DEFAULT",
            },
        },
    ]
    return {"batch": batch}


def _post_langfuse_sync(host: str, pk: str, sk: str, payload: dict[str, Any]) -> None:
    url = f"{host.rstrip('/')}/api/public/ingestion"
    try:
        is_local = security.is_local_url(url)
        with httpx.Client(timeout=3.0, trust_env=not is_local, auth=(pk, sk)) as cli:
            cli.post(url, json=payload, headers={"content-type": "application/json"})
    except Exception:  # noqa: BLE001 - Langfuse outage must never affect user turns
        pass


def langfuse_score(
    trace_id: str,
    name: str,
    value: float,
    *,
    comment: str = "",
) -> dict[str, Any]:
    lf = _langfuse_auth()
    if lf is None:
        return {"ok": False, "error": "Langfuse is not configured"}
    tid = (trace_id or "").strip()
    sname = (name or "").strip()
    if not tid or not sname:
        return {"ok": False, "error": "trace_id and name are required"}
    host, pk, sk = lf
    url = f"{host}/api/public/scores"
    is_local = security.is_local_url(url)
    body: dict[str, Any] = {
        "traceId": tid,
        "name": sname,
        "value": float(value),
    }
    if comment.strip():
        body["comment"] = redact_text(comment)[:500]
    with httpx.Client(timeout=5.0, trust_env=not is_local, auth=(pk, sk)) as cli:
        resp = cli.post(url, json=body, headers={"content-type": "application/json"})
        if resp.status_code >= 400:
            return {"ok": False, "error": f"Langfuse HTTP {resp.status_code}: {resp.text[:300]}"}
        data = resp.json() if resp.content else {}
    return {"ok": True, "score": data}


def langfuse_get_prompt(name: str, *, label: str = "production") -> dict[str, Any]:
    lf = _langfuse_auth()
    if lf is None:
        return {"ok": False, "error": "Langfuse is not configured"}
    pname = (name or "").strip()
    if (
        not pname
        or pname in (".", "..")
        or ".." in pname
        or any(ch in pname for ch in ("/", "\\", "?", "#"))
        or any(ord(c) < 32 for c in pname)
    ):
        return {"ok": False, "error": "invalid prompt name"}
    host, pk, sk = lf
    url = f"{host}/api/public/v2/prompts/{quote(pname, safe='')}"
    is_local = security.is_local_url(url)
    params = {"label": label.strip()} if label.strip() else {}
    with httpx.Client(timeout=5.0, trust_env=not is_local, auth=(pk, sk)) as cli:
        resp = cli.get(url, params=params)
        if resp.status_code >= 400:
            return {"ok": False, "error": f"Langfuse HTTP {resp.status_code}: {resp.text[:300]}"}
        data = resp.json() if resp.content else {}
    return {"ok": True, "prompt": data}
