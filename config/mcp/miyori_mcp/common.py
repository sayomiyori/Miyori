"""Shared helpers for the Miyori MCP sidecars.

Small on purpose: env parsing, path containment, output bounds, JSON replies.
Every server returns errors as data the model can read, never as a crash.
"""

from __future__ import annotations

import hmac
import json
import os
from pathlib import Path
from typing import Any

DEFAULT_WORKSPACE = Path(os.environ.get("WORKSPACE", "/workspace")).resolve()
MAX_OUTPUT_CHARS = int(os.environ.get("MAX_OUTPUT_CHARS", "60000"))


def mcp_transport_security() -> Any:
    """Enable FastMCP DNS-rebinding Host/Origin validation even when bound to 0.0.0.0 in Docker."""
    try:
        from mcp.server.transport_security import TransportSecuritySettings
    except ImportError:
        return None
    extra = [h.strip() for h in env("MCP_ALLOWED_HOSTS").split(",") if h.strip()]
    allowed = [
        "127.0.0.1:*",
        "localhost:*",
        "[::1]:*",
        "mcp-docs:*",
        "mcp-comfy:*",
        "mcp-onec:*",
        "mcp-media:*",
        "mcp-shell:*",
        "mcp-eis:*",
        *extra,
    ]
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=allowed,
    )


def wrap_bearer_auth_asgi(app: Any, token_env: str = "MIYORI_MCP_TOKEN") -> Any:
    """Wrap an ASGI app with fail-closed Bearer token enforcement (unless MIYORI_MCP_ALLOW_UNAUTH=1)."""

    async def _asgi(scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") == "http":
            expected = env(token_env)
            if not expected:
                if not env_flag("MIYORI_MCP_ALLOW_UNAUTH", False):
                    is_head = (scope.get("method") or "").upper() == "HEAD"
                    body = b"" if is_head else f'{{"ok":false,"error":"{token_env} is not configured"}}'.encode("utf-8")
                    await send({
                        "type": "http.response.start",
                        "status": 503,
                        "headers": [
                            (b"content-type", b"application/json"),
                            (b"content-length", str(len(body)).encode("ascii")),
                        ],
                    })
                    await send({"type": "http.response.body", "body": body})
                    return
            else:
                auth_val = ""
                for k, v in scope.get("headers") or ():
                    if k.lower() == b"authorization":
                        auth_val = v.decode("latin-1", "replace").strip()
                        break
                authorized = False
                if auth_val.lower().startswith("bearer "):
                    supplied = auth_val[7:].strip()
                    if supplied and hmac.compare_digest(
                        supplied.encode("utf-8"), expected.encode("utf-8")
                    ):
                        authorized = True
                if not authorized:
                    is_head = (scope.get("method") or "").upper() == "HEAD"
                    body = b"" if is_head else b'{"ok":false,"error":"unauthorized"}'
                    await send({
                        "type": "http.response.start",
                        "status": 401,
                        "headers": [
                            (b"content-type", b"application/json"),
                            (b"content-length", str(len(body)).encode("ascii")),
                            (b"www-authenticate", b'Bearer realm="miyori-mcp"'),
                        ],
                    })
                    await send({"type": "http.response.body", "body": body})
                    return
        await app(scope, receive, send)

    return _asgi


def run_mcp_http(mcp_instance: Any, *, host: str, port: int, token_env: str = "MIYORI_MCP_TOKEN") -> None:
    """Run a FastMCP streamable-http server wrapped with fail-closed Bearer auth."""
    allow_unauth = env_flag("MIYORI_MCP_ALLOW_UNAUTH", False)
    if not env(token_env) and not allow_unauth:
        raise RuntimeError(
            f"{token_env} is required for streamable-http MCP (set MIYORI_MCP_ALLOW_UNAUTH=1 only for local dev)"
        )
    if hasattr(mcp_instance, "streamable_http_app"):
        import uvicorn

        app = wrap_bearer_auth_asgi(mcp_instance.streamable_http_app(), token_env=token_env)
        uvicorn.run(app, host=host, port=port, log_level="warning")
        return
    if not allow_unauth:
        raise RuntimeError(
            "FastMCP instance lacks streamable_http_app; refusing unauthenticated streamable-http fallback"
        )
    mcp_instance.run(transport="streamable-http")


def env(name: str, default: str = "") -> str:
    value = os.environ.get(name, default)
    return value.strip() if isinstance(value, str) else default


def env_int(name: str, default: int) -> int:
    try:
        return int(env(name, str(default)))
    except ValueError:
        return default


def env_flag(name: str, default: bool = False) -> bool:
    raw = env(name, "1" if default else "0").lower()
    return raw in {"1", "true", "yes", "on"}


def roots() -> list[Path]:
    """Every directory a server may touch. Empty config means WORKSPACE only."""
    declared = [p.strip() for p in env("DOCS_ROOTS").split(",") if p.strip()]
    candidates = [DEFAULT_WORKSPACE] + [Path(p) for p in declared]
    out: list[Path] = []
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if resolved not in out:
            out.append(resolved)
    return out


def resolve_path(raw: str, *, must_exist: bool = False) -> Path:
    """Resolve a user-supplied path and refuse anything outside the allowed roots.

    Relative paths land inside WORKSPACE. Absolute paths are allowed only when they
    sit under one of the declared roots - a model does not get to read /etc/shadow
    because it asked nicely.
    """
    if not raw or not str(raw).strip():
        raise ValueError("empty path")
    candidate = Path(str(raw).strip())
    if not candidate.is_absolute():
        candidate = DEFAULT_WORKSPACE / candidate
    resolved = candidate.resolve()

    for root in roots():
        if resolved == root or root in resolved.parents:
            break
    else:
        raise PermissionError(f"path outside allowed roots: {resolved}")

    if must_exist and not resolved.exists():
        raise FileNotFoundError(f"no such file: {resolved}")
    return resolved


def clip(text: str, limit: int | None = None) -> str:
    try:
        req = int(limit) if limit is not None else MAX_OUTPUT_CHARS
    except (TypeError, ValueError):
        req = MAX_OUTPUT_CHARS
    eff_limit = MAX_OUTPUT_CHARS if req <= 0 else min(req, MAX_OUTPUT_CHARS)
    if len(text) <= eff_limit:
        return text
    head_len = max(1, eff_limit // 2)
    tail_len = eff_limit // 4
    head = text[:head_len]
    tail = text[-tail_len:] if tail_len > 0 else ""
    dropped = len(text) - len(head) - len(tail)
    return f"{head}\n\n... [{dropped} chars dropped by MAX_OUTPUT_CHARS] ...\n\n{tail}"


def ok(**payload: Any) -> str:
    return json.dumps({"ok": True, **payload}, ensure_ascii=False, default=str)


def fail(error: str, **payload: Any) -> str:
    return json.dumps({"ok": False, "error": error, **payload}, ensure_ascii=False, default=str)
