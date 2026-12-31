#!/usr/bin/env python3
"""Miyori Outbound Device Agent (T-5.1, HTTP long-polling over httpx, no websockets)."""
from __future__ import annotations

import argparse
from contextlib import suppress
import json
import os
from pathlib import Path
import platform
import re
import shlex
import subprocess
import sys
import time
from typing import Any

import httpx

DEFAULT_CONFIG = Path.home() / ".miyori" / "device.json"
MAX_READ_BYTES = 256_000
MAX_WRITE_BYTES = 4 * 1024 * 1024
_SENSITIVE_CHILD_ENV_RE = re.compile(r"(?:TOKEN|SECRET|PASSWORD|PASS|KEY|AUTH|COOKIE|CREDENTIAL)", re.I)


def _split_windows_argv(command: str) -> list[str]:
    """Parse a Windows command line following CommandLineToArgvW quoting rules."""
    argv: list[str] = []
    buf: list[str] = []
    in_token = False
    in_quote = False
    i = 0
    n = len(command)
    while i < n:
        ch = command[i]
        if ch in (" ", "\t") and not in_quote:
            if in_token:
                argv.append("".join(buf))
                buf.clear()
                in_token = False
            i += 1
            continue
        in_token = True
        if ch == "\\":
            bs = 0
            while i < n and command[i] == "\\":
                bs += 1
                i += 1
            if i < n and command[i] == '"':
                buf.append("\\" * (bs // 2))
                if bs % 2 == 1:
                    buf.append('"')
                else:
                    in_quote = not in_quote
                i += 1
            else:
                buf.append("\\" * bs)
            continue
        if ch == '"':
            if in_quote and i + 1 < n and command[i + 1] == '"':
                buf.append('"')
                i += 2
            else:
                in_quote = not in_quote
                i += 1
            continue
        buf.append(ch)
        i += 1
    if in_quote:
        raise ValueError("unterminated quote in command")
    if in_token:
        argv.append("".join(buf))
    return argv


def _split_command_argv(command: str, *, is_windows: bool | None = None) -> list[str]:
    win = (os.name == "nt") if is_windows is None else bool(is_windows)
    if win:
        return _split_windows_argv(command)
    return shlex.split(command, posix=True)


def resolve_sandbox_path(root: Path, rel_path: str = ".") -> Path:
    root_res = root.resolve()
    raw = (rel_path or ".").strip()
    if os.path.isabs(raw):
        raise PermissionError(f"absolute paths are blocked outside device root: {raw}")
    candidate = root_res / raw
    # Walk every existing ancestor/target component to block symlink escapes out of root
    cur = root_res
    for part in Path(raw).parts:
        if part in ("", "."):
            continue
        cur = cur / part
        if cur.exists() or cur.is_symlink():
            cur_res = cur.resolve()
            if cur_res != root_res and root_res not in cur_res.parents:
                raise PermissionError(f"path escapes sandbox via symlink or traversal: {raw}")
    resolved = candidate.resolve(strict=False)
    if resolved != root_res and root_res not in resolved.parents:
        raise PermissionError(f"path outside device root: {raw}")
    return resolved


def execute_command(
    root: Path,
    cmd: dict[str, Any],
    *,
    allow_write: bool = False,
    allow_shell: bool = False,
) -> dict[str, Any]:
    action = str(cmd.get("action") or "")
    params = cmd.get("params") or {}
    if not isinstance(params, dict):
        return {"ok": False, "error": "invalid params"}

    try:
        if action == "list_dir":
            target = resolve_sandbox_path(root, str(params.get("path") or "."))
            if not target.is_dir():
                return {"ok": False, "error": "not a directory"}
            entries = [
                {"name": p.name + ("/" if p.is_dir() else ""), "is_dir": p.is_dir()}
                for p in sorted(target.iterdir(), key=lambda x: x.name.lower())[:200]
            ]
            return {"ok": True, "result": {"entries": entries}}

        if action == "read_file":
            target = resolve_sandbox_path(root, str(params.get("path") or ""))
            if not target.is_file():
                return {"ok": False, "error": "file not found"}
            with target.open("rb") as fh:
                raw = fh.read(MAX_READ_BYTES)
            return {"ok": True, "result": {"content": raw.decode("utf-8", errors="replace")}}

        if action == "write_file":
            if not allow_write:
                return {"ok": False, "error": "device started without --allow-write"}
            target = resolve_sandbox_path(root, str(params.get("path") or ""))
            content = str(params.get("content") or "")
            raw_bytes = content.encode("utf-8")
            if len(raw_bytes) > MAX_WRITE_BYTES:
                return {"ok": False, "error": f"content exceeds {MAX_WRITE_BYTES} byte limit"}
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw_bytes)
            return {"ok": True, "result": {"bytes": len(raw_bytes)}}

        if action == "run_shell":
            if not allow_shell:
                return {"ok": False, "error": "device started without --allow-shell"}
            command = str(params.get("command") or "").strip()
            if not command:
                return {"ok": False, "error": "empty command"}
            cwd = resolve_sandbox_path(root, str(params.get("path") or "."))
            if not cwd.is_dir():
                return {"ok": False, "error": "invalid working directory"}
            argv = _split_command_argv(command)
            if not argv:
                return {"ok": False, "error": "empty command"}
            timeout = max(1, min(int(params.get("timeout") or 30), 60))
            child_env = {k: v for k, v in os.environ.items() if not _SENSITIVE_CHILD_ENV_RE.search(k)}
            proc = subprocess.run(
                argv,
                cwd=str(cwd),
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
                shell=False,
                env=child_env,
            )
            return {
                "ok": proc.returncode == 0,
                "result": {
                    "returncode": proc.returncode,
                    "stdout": (proc.stdout or "")[:20_000],
                    "stderr": (proc.stderr or "")[:20_000],
                },
                **({} if proc.returncode == 0 else {"error": f"exit code {proc.returncode}"}),
            }

        return {"ok": False, "error": f"unsupported action: {action}"}
    except PermissionError as exc:
        return {"ok": False, "error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def _capabilities(allow_write: bool, allow_shell: bool) -> list[str]:
    caps = ["list_dir", "read_file"]
    if allow_write:
        caps.append("write_file")
    if allow_shell:
        caps.append("run_shell")
    return caps


def _load_cfg(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _save_cfg(path: Path, cfg: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    with suppress(OSError):
        os.chmod(path, 0o600)


def pair_device(
    client: httpx.Client,
    server: str,
    code: str,
    *,
    name: str,
    root: Path,
    allow_write: bool,
    allow_shell: bool,
    config_path: Path,
) -> dict[str, Any]:
    base = server.rstrip("/")
    resp = client.post(
        f"{base}/api/devices/pair",
        json={
            "code": code,
            "name": name,
            "platform": platform.system(),
            "root_path": str(root.resolve()),
            "capabilities": _capabilities(allow_write, allow_shell),
        },
        timeout=20.0,
    )
    resp.raise_for_status()
    data = resp.json()
    cfg = {
        "server": base,
        "device_id": data["id"],
        "name": data["name"],
        "token": data["token"],
        "root": str(root.resolve()),
    }
    _save_cfg(config_path, cfg)
    return cfg


def poll_once(
    client: httpx.Client,
    cfg: dict[str, Any],
    root: Path,
    *,
    allow_write: bool,
    allow_shell: bool,
    poll_timeout: float = 20.0,
) -> bool:
    base = str(cfg["server"]).rstrip("/")
    headers = {"Authorization": f"Bearer {cfg['token']}"}
    r = client.get(
        f"{base}/api/devices/poll",
        params={"timeout": poll_timeout},
        headers=headers,
        timeout=poll_timeout + 10.0,
    )
    if r.status_code == 401:
        raise RuntimeError("device token rejected or revoked (401)")
    r.raise_for_status()
    cmd = (r.json() or {}).get("command")
    if not cmd:
        return False
    reply = execute_command(root, cmd, allow_write=allow_write, allow_shell=allow_shell)
    rep = client.post(
        f"{base}/api/devices/reply/{cmd['req_id']}",
        json=reply,
        headers=headers,
        timeout=20.0,
    )
    rep.raise_for_status()
    return True


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Miyori outbound HTTP long-polling Device Agent")
    ap.add_argument("--server", default="", help="Agent base URL (e.g. http://127.0.0.1:9444 or https://host/agent)")
    ap.add_argument("--pair-code", default="", help="One-time pairing code from POST /api/devices/pair/start")
    ap.add_argument("--name", default=platform.node() or "miyori-device", help="Device display name")
    ap.add_argument("--root", default=".", help="Strict sandbox directory for file/shell actions")
    ap.add_argument("--config", default=str(DEFAULT_CONFIG), help="Path to saved device credentials JSON")
    ap.add_argument("--allow-write", action="store_true", help="Allow write_file inside --root")
    ap.add_argument("--allow-shell", action="store_true", help="Allow run_shell inside --root")
    ap.add_argument("--poll-timeout", type=float, default=20.0, help="Long-poll timeout seconds (0.1..30)")
    ap.add_argument("--once", action="store_true", help="Poll once and exit")
    args = ap.parse_args(argv)

    cfg_path = Path(args.config).expanduser()
    root = Path(args.root).expanduser().resolve()
    cfg = _load_cfg(cfg_path)

    with httpx.Client() as client:
        if args.pair_code:
            server = (args.server or cfg.get("server") or "").strip()
            if not server:
                print("--server is required with --pair-code", file=sys.stderr)
                return 2
            cfg = pair_device(
                client,
                server,
                args.pair_code,
                name=args.name,
                root=root,
                allow_write=bool(args.allow_write),
                allow_shell=bool(args.allow_shell),
                config_path=cfg_path,
            )
            print(f"Paired device {cfg['device_id']} ({cfg['name']}) -> {cfg_path}")
            if args.once:
                return 0

        if not cfg.get("token") or not cfg.get("server"):
            print("No device credentials; run with --server ... --pair-code ...", file=sys.stderr)
            return 2

        while True:
            try:
                poll_once(
                    client,
                    cfg,
                    root,
                    allow_write=bool(args.allow_write),
                    allow_shell=bool(args.allow_shell),
                    poll_timeout=float(args.poll_timeout),
                )
            except KeyboardInterrupt:
                return 0
            except Exception as exc:  # noqa: BLE001
                print(f"poll error: {exc}", file=sys.stderr)
                if args.once:
                    return 1
                time.sleep(2.0)
            if args.once:
                return 0


if __name__ == "__main__":
    raise SystemExit(main())
