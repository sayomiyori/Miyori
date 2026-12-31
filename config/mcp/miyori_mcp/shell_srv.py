"""Shell server: work on this machine and on named remote hosts.

Two gates, both default-closed. SHELL_MODE=deny refuses local execution outright.
When it is "allow", every command must match SHELL_ALLOW line by line - the first
non-matching command is refused whole, not filtered into something that still runs.

Remote work goes through explicit SSH_TARGETS. There is no "any host" path.
"""

from __future__ import annotations

import json
import os
import posixpath
import re
import shlex
import subprocess
import time
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from .common import clip, env, env_int, fail, mcp_transport_security, ok, resolve_path, run_mcp_http

mcp = FastMCP(
    "miyori-shell",
    host=env("MCP_HOST", "127.0.0.1"),
    port=env_int("SHELL_PORT", 9105),
    stateless_http=True,
    transport_security=mcp_transport_security(),
)

MODE = env("SHELL_MODE", "deny").lower()
SSH_MODE = env("SSH_MODE", "deny").lower()
TIMEOUT = env_int("SHELL_TIMEOUT", 180)
MAX_OUTPUT = env_int("SHELL_MAX_OUTPUT", 40000)
SSH_TIMEOUT = env_int("SSH_TIMEOUT", 180)
SSH_MAX_OUTPUT = env_int("SSH_MAX_OUTPUT", 60000)
_SENSITIVE_ENV_RE = re.compile(r"(?:^SSH_TARGETS$|TOKEN|KEY|PASSWORD|SECRET|PASS)", re.I)


def _allow_patterns(env_name: str = "SHELL_ALLOW") -> list[re.Pattern[str]]:
    raw = env(env_name)
    if not raw:
        return []
    return [re.compile(line.strip()) for line in raw.splitlines() if line.strip()]


_FORBIDDEN_SHELL_META = re.compile(r"[;&|`<>]|\$[\(\{'\"]|\$[A-Za-z0-9_]")
_FORBIDDEN_ROOTS = ("/keys", "/proc")
_FORBIDDEN_SEGMENT_RE = re.compile(r"(?:^|[^A-Za-z0-9_])/(?:keys|proc)(?:/|$)", re.I)
_URI_SCHEME_RE = re.compile(r"^https?://", re.I)


def _extract_path_candidates(token: str) -> list[str]:
    if not token:
        return []
    raw_cands: list[str] = [token]
    stripped = token.strip().strip("'\"")
    if stripped.startswith("@") and len(stripped) > 1:
        raw_cands.append(stripped[1:])
    if "=" in stripped:
        eq_val = stripped.split("=", 1)[1].strip().strip("'\"")
        raw_cands.append(eq_val)
        if eq_val.startswith("@") and len(eq_val) > 1:
            raw_cands.append(eq_val[1:])
    elif ":" in stripped and not _URI_SCHEME_RE.match(stripped):
        col_val = stripped.split(":", 1)[1].strip().strip("'\"")
        raw_cands.append(col_val)
        if col_val.startswith("@") and len(col_val) > 1:
            raw_cands.append(col_val[1:])
    if stripped.startswith("-") and not stripped.startswith("--") and len(stripped) > 2:
        raw_cands.append(stripped[2:])
        slash_idx = stripped.find("/")
        if slash_idx > 0:
            raw_cands.append(stripped[slash_idx:])
        dots_idx = stripped.find("..")
        if dots_idx > 0:
            raw_cands.append(stripped[dots_idx:])
    out: list[str] = []
    seen: set[str] = set()
    for cand in raw_cands:
        cleaned = cand.strip().strip("'\"")
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            out.append(cleaned)
    return out


def _normalize_posix(raw: str, norm_wd: str) -> str:
    if raw.startswith("/"):
        norm = posixpath.normpath("/" + raw.lstrip("/"))
    else:
        norm = posixpath.normpath(posixpath.join(norm_wd, raw))
    if norm.startswith("//"):
        norm = "/" + norm.lstrip("/")
    return norm


def _is_forbidden_secret_path(token: str, workdir: str) -> bool:
    if not token:
        return False
    norm_wd = (workdir.replace("\\", "/") if workdir else "/workspace").rstrip("/") or "/"
    for cand in _extract_path_candidates(token):
        raw = cand.replace("\\", "/")
        if _URI_SCHEME_RE.match(raw):
            continue
        if _FORBIDDEN_SEGMENT_RE.search(raw):
            return True
        norm = _normalize_posix(raw, norm_wd)
        if norm == "/":
            return True
        for root in _FORBIDDEN_ROOTS:
            if norm == root or norm.startswith(root + "/") or root.startswith(norm.rstrip("/") + "/"):
                return True
        if os.name != "nt":
            try:
                real = os.path.realpath(os.path.join(workdir or "/workspace", raw))
                if real == "/":
                    return True
                for root in _FORBIDDEN_ROOTS:
                    if real == root or real.startswith(root + "/") or root.startswith(real.rstrip("/") + "/"):
                        return True
            except OSError:
                pass
    return False


def _is_outside_allowed_roots(token: str, workdir: str) -> bool:
    if not token:
        return False
    norm_wd = (workdir.replace("\\", "/") if workdir else "/workspace").rstrip("/") or "/workspace"
    allowed_posix: list[str] = [norm_wd, "/tmp"]
    ws_env = env("WORKSPACE", "/workspace").replace("\\", "/").rstrip("/")
    if ws_env and ws_env not in allowed_posix:
        allowed_posix.append(ws_env)
    for extra in env("DOCS_ROOTS").split(","):
        cleaned = extra.strip().replace("\\", "/").rstrip("/")
        if cleaned and cleaned not in allowed_posix:
            allowed_posix.append(cleaned)
    allowed_real: list[str] = []
    if os.name != "nt":
        for root in allowed_posix:
            try:
                r_real = os.path.realpath(root).rstrip("/") or "/"
                if r_real not in allowed_real:
                    allowed_real.append(r_real)
            except OSError:
                pass
    for cand in _extract_path_candidates(token):
        raw = cand.replace("\\", "/")
        if _URI_SCHEME_RE.match(raw):
            continue
        if raw.startswith("/") or ".." in raw.split("/"):
            norm = _normalize_posix(raw, norm_wd)
            if not any(norm == root or norm.startswith(root + "/") for root in allowed_posix):
                return True
        if os.name != "nt" and not raw.startswith("-"):
            try:
                joined = raw if raw.startswith("/") else os.path.join(workdir or "/workspace", raw)
                if os.path.lexists(joined):
                    real = os.path.realpath(joined).rstrip("/") or "/"
                    if not any(real == r or real.startswith(r + "/") for r in allowed_real):
                        return True
            except OSError:
                pass
    return False


def _gate(command: str, workdir: str = "") -> list[list[str]]:
    if MODE != "allow":
        raise PermissionError(
            "local shell is disabled (SHELL_MODE != allow); set SHELL_MODE=allow and a "
            "SHELL_ALLOW pattern list on the sidecar to enable it"
        )
    patterns = _allow_patterns()
    if not patterns:
        raise PermissionError("SHELL_ALLOW is empty; refusing to run anything")
    if _FORBIDDEN_SHELL_META.search(command or ""):
        raise PermissionError(
            "shell chaining, pipes, subshells, and redirection are refused in SHELL_MODE=allow"
        )
    eff_wd = workdir or str(resolve_path("."))
    parsed_commands: list[list[str]] = []
    for raw_line in (command or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if not any(p.fullmatch(line) for p in patterns):
            raise PermissionError(f"command not in SHELL_ALLOW: {line[:120]}")
        argv = shlex.split(line)
        if not argv:
            continue
        for tok in argv[1:]:
            if _is_forbidden_secret_path(tok, eff_wd):
                raise PermissionError("access to /keys or /proc is forbidden in SHELL_MODE=allow")
            if _is_outside_allowed_roots(tok, eff_wd):
                raise PermissionError(f"path outside allowed workspace/docs roots: {tok}")
        parsed_commands.append(argv)
    if not parsed_commands:
        raise ValueError("empty command")
    return parsed_commands


def _ssh_gate(command: str) -> str:
    if SSH_MODE != "allow":
        raise PermissionError(
            "remote ssh_run is disabled (SSH_MODE != allow); set SSH_MODE=allow and a "
            "SSH_ALLOW pattern list on the sidecar to enable it"
        )
    patterns = _allow_patterns("SSH_ALLOW")
    if not patterns:
        raise PermissionError("SSH_ALLOW is empty; refusing to run remote command")
    if _FORBIDDEN_SHELL_META.search(command or ""):
        raise PermissionError(
            "shell chaining, pipes, subshells, and redirection are refused in SSH_MODE=allow"
        )
    non_empty = [line.strip() for line in (command or "").splitlines() if line.strip()]
    if not non_empty:
        raise ValueError("empty command")
    for line in non_empty:
        if not any(p.fullmatch(line) for p in patterns):
            raise PermissionError(f"command not in SSH_ALLOW: {line[:120]}")
    return "\n".join(non_empty)


@mcp.tool()
def run(command: str, cwd: str = "", timeout: int = 0) -> str:
    """Run an allowlisted command inside the sidecar container without /bin/sh chaining.

    Disabled unless the sidecar was started with SHELL_MODE=allow and a SHELL_ALLOW list.

    Args:
        command: The command line (no chaining, pipes, subshells, or redirection).
        cwd: Working directory inside the workspace.
        timeout: Seconds; 0 uses SHELL_TIMEOUT.
    """
    try:
        workdir = str(resolve_path(cwd, must_exist=True)) if cwd else str(resolve_path("."))
        commands = _gate(command, workdir=workdir)
        limit = max(1, min(int(timeout or TIMEOUT), 600))
        run_env = {k: v for k, v in os.environ.items() if not _SENSITIVE_ENV_RE.search(k)}
        run_env["PAGER"] = "cat"
        run_env["GIT_PAGER"] = "cat"
        stdouts: list[str] = []
        stderrs: list[str] = []
        exit_code = 0
        for argv in commands:
            completed = subprocess.run(
                argv,
                cwd=workdir,
                capture_output=True,
                text=True,
                timeout=limit,
                env=run_env,
            )
            if completed.stdout:
                stdouts.append(completed.stdout)
            if completed.stderr:
                stderrs.append(completed.stderr)
            exit_code = completed.returncode
            if exit_code != 0:
                break
        return clip(
            json.dumps(
                {
                    "ok": exit_code == 0,
                    "exit": exit_code,
                    "cwd": workdir,
                    "stdout": "".join(stdouts),
                    "stderr": "".join(stderrs),
                },
                ensure_ascii=False,
            ),
            MAX_OUTPUT,
        )
    except subprocess.TimeoutExpired:
        return fail(f"timed out after {timeout or TIMEOUT}s", command=command[:200])
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}", command=command[:200])


def _targets() -> dict[str, dict[str, Any]]:
    raw = env("SSH_TARGETS")
    if not raw:
        return {}
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise RuntimeError("SSH_TARGETS must be a JSON object")
    return data


@mcp.tool()
def ssh_targets() -> str:
    """List the SSH hosts this server may reach. Names are the only accepted handles."""
    try:
        targets = _targets()
        return ok(
            targets=[
                {
                    "name": name,
                    "host": spec.get("host"),
                    "user": spec.get("user"),
                    "port": spec.get("port", 22),
                }
                for name, spec in targets.items()
                if isinstance(spec, dict)
            ]
        )
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}")


@mcp.tool()
def ssh_run(target: str, command: str, timeout: int = 0) -> str:
    """Run a command on a named SSH host.

    Args:
        target: A name from ssh_targets. Anything else is refused.
        command: The remote command line.
        timeout: Seconds; 0 uses SSH_TIMEOUT.
    """
    try:
        safe_command = _ssh_gate(command)
        import paramiko

        spec = _targets().get(target)
        if not isinstance(spec, dict):
            return fail(
                f"unknown ssh target {target!r}; known: {sorted(_targets()) or 'none'}"
            )
        host = spec.get("host")
        if not host:
            return fail(f"target {target!r} has no host")

        client = paramiko.SSHClient()
        client.load_system_host_keys()
        known_hosts = env("SSH_KNOWN_HOSTS", "/keys/known_hosts")
        if known_hosts and os.path.isfile(known_hosts):
            client.load_host_keys(known_hosts)
        client.set_missing_host_key_policy(paramiko.RejectPolicy())
        connect: dict[str, Any] = {
            "hostname": host,
            "port": int(spec.get("port", 22)),
            "username": spec.get("user"),
            "timeout": 20,
            "banner_timeout": 20,
        }
        if spec.get("key"):
            connect["key_filename"] = spec["key"]
            if spec.get("passphrase"):
                connect["passphrase"] = spec["passphrase"]
        elif spec.get("password"):
            connect["password"] = spec["password"]
        client.connect(**connect)
        try:
            import threading as _threading

            eff_timeout = max(1, min(int(timeout or SSH_TIMEOUT), 600))
            deadline = time.monotonic() + float(eff_timeout)
            stdin, stdout, stderr = client.exec_command(safe_command, timeout=eff_timeout)
            stdin.close()
            stdout.channel.settimeout(min(0.5, float(eff_timeout)))
            read_cap = max(4096, SSH_MAX_OUTPUT * 4)
            out_buf: list[bytes] = []
            err_buf: list[bytes] = []
            read_errs: list[Exception] = []
            timed_out = [False]

            def _drain(stream: Any, target_buf: list[bytes]) -> None:
                collected = bytearray()
                while True:
                    if time.monotonic() >= deadline:
                        timed_out[0] = True
                        return
                    try:
                        chunk = stream.read(4096)
                    except TimeoutError:
                        if time.monotonic() >= deadline:
                            timed_out[0] = True
                            return
                        continue
                    except Exception as exc:  # noqa: BLE001
                        read_errs.append(exc)
                        return
                    if not chunk:
                        break
                    if isinstance(chunk, str):
                        chunk = chunk.encode("utf-8", "replace")
                    rem = read_cap - len(collected)
                    if rem > 0:
                        collected.extend(chunk[:rem])
                    # Keep draining overflow bytes so the remote SSH window never stalls
                target_buf.append(bytes(collected))

            t_out = _threading.Thread(target=_drain, args=(stdout, out_buf), daemon=True)
            t_err = _threading.Thread(target=_drain, args=(stderr, err_buf), daemon=True)
            t_out.start()
            t_err.start()
            t_out.join(timeout=max(0.05, deadline - time.monotonic()))
            t_err.join(timeout=max(0.05, deadline - time.monotonic()))
            if timed_out[0] or t_out.is_alive() or t_err.is_alive():
                stdout.channel.close()
                return fail(f"ssh command timed out after {eff_timeout}s", target=target, command=command[:200])
            if read_errs:
                raise read_errs[0]
            while not stdout.channel.exit_status_ready():
                if time.monotonic() >= deadline:
                    stdout.channel.close()
                    return fail(f"ssh command timed out after {eff_timeout}s", target=target, command=command[:200])
                time.sleep(min(0.05, max(0.005, deadline - time.monotonic())))
            out = (out_buf[0] if out_buf else b"").decode("utf-8", "replace")
            err = (err_buf[0] if err_buf else b"").decode("utf-8", "replace")
            code = stdout.channel.recv_exit_status()
        finally:
            client.close()
        return clip(
            json.dumps(
                {"ok": code == 0, "exit": code, "target": target, "stdout": out, "stderr": err},
                ensure_ascii=False,
            ),
            SSH_MAX_OUTPUT,
        )
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}", target=target, command=command[:200])


@mcp.tool()
def shell_info() -> str:
    """Report which gates are open before attempting server work."""
    try:
        allowed = env("SHELL_ALLOW")
        return ok(
            mode=MODE,
            ssh_mode=SSH_MODE,
            allow_patterns=[line for line in allowed.splitlines() if line.strip()],
            workspace=str(resolve_path(".")),
            ssh_targets=sorted(_targets()),
            note="both local run (SHELL_MODE) and remote ssh_run (SSH_MODE) are default-closed",
        )
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}")


if __name__ == "__main__":
    run_mcp_http(mcp, host=env("MCP_HOST", "127.0.0.1"), port=env_int("SHELL_PORT", 9105))
