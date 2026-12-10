"""Shared helpers for the Miyori MCP sidecars.

Small on purpose: env parsing, path containment, output bounds, JSON replies.
Every server returns errors as data the model can read, never as a crash.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

DEFAULT_WORKSPACE = Path(os.environ.get("WORKSPACE", "/workspace")).resolve()
MAX_OUTPUT_CHARS = int(os.environ.get("MAX_OUTPUT_CHARS", "60000"))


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
    limit = limit or MAX_OUTPUT_CHARS
    if len(text) <= limit:
        return text
    head = text[: limit // 2]
    tail = text[-limit // 4 :]
    dropped = len(text) - len(head) - len(tail)
    return f"{head}\n\n... [{dropped} chars dropped by MAX_OUTPUT_CHARS] ...\n\n{tail}"


def ok(**payload: Any) -> str:
    return json.dumps({"ok": True, **payload}, ensure_ascii=False, default=str)


def fail(error: str, **payload: Any) -> str:
    return json.dumps({"ok": False, "error": error, **payload}, ensure_ascii=False, default=str)
