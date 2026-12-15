"""W3C traceparent propagation, secret-redacted JSONL turn spans, and optional OTLP/HTTP export.

Zero external OpenTelemetry SDK dependency: uses Python stdlib + existing `httpx` so
the direct engine path stays overhead-free unless `MIYORI_TURN_LOG` or
`MIYORI_OTLP_ENDPOINT` is explicitly configured.
"""
from __future__ import annotations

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

import httpx

_TRACEPARENT_RE = re.compile(r"^([0-9a-f]{2})-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$", re.IGNORECASE)
_SECRET_RE = re.compile(
    r"(?i)"
    r"((?:authorization\s*[:=]\s*bearer\s+|bearer\s+|x-api-key\s*[:=]\s*|api[_-]?key\s*[:=]\s*|password\s*[:=]\s*|token\s*[:=]\s*)[^\s,;\"'&]+)"
    r"|\b(sk-(?:ant-|proj-)?[A-Za-z0-9_-]{8,})"
)

_TRACE_CTX: contextvars.ContextVar[dict[str, str]] = contextvars.ContextVar(
    "miyori_trace_ctx", default={}
)
_LOG_LOCK = threading.Lock()


def redact_text(raw: str | None) -> str:
    s = str(raw or "")
    if not s:
        return ""
    return _SECRET_RE.sub(lambda m: "[REDACTED]", s)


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
        is_local = url.startswith(("http://127.0.0.1", "http://localhost"))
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

    log_target = (os.environ.get("MIYORI_TURN_LOG") or "").strip()
    if log_target:
        p = Path(log_target).expanduser()
        line = json.dumps(span, ensure_ascii=False)
        try:
            with _LOG_LOCK:
                p.parent.mkdir(parents=True, exist_ok=True)
                with p.open("a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
                with suppress(OSError):
                    os.chmod(p, 0o600)
        except OSError:
            pass

    otlp_endpoint = (os.environ.get("MIYORI_OTLP_ENDPOINT") or "").strip()
    if otlp_endpoint:
        payload = build_otlp_payload(span)
        if async_otlp:
            t = threading.Thread(target=_post_otlp_sync, args=(otlp_endpoint, payload), daemon=True)
            t.start()
        else:
            _post_otlp_sync(otlp_endpoint, payload)

    return span
