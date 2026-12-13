"""Shell server: work on this machine and on named remote hosts.

Two gates, both default-closed. SHELL_MODE=deny refuses local execution outright.
When it is "allow", every command must match SHELL_ALLOW line by line - the first
non-matching command is refused whole, not filtered into something that still runs.

Remote work goes through explicit SSH_TARGETS. There is no "any host" path.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
from typing import Any

from mcp.server.fastmcp import FastMCP

from .common import clip, env, env_int, fail, ok, resolve_path

mcp = FastMCP(
    "miyori-shell",
    host=env("MCP_HOST", "0.0.0.0"),
    port=env_int("SHELL_PORT", 9105),
    stateless_http=True,
)

MODE = env("SHELL_MODE", "deny").lower()
TIMEOUT = env_int("SHELL_TIMEOUT", 180)
MAX_OUTPUT = env_int("SHELL_MAX_OUTPUT", 40000)
SSH_TIMEOUT = env_int("SSH_TIMEOUT", 180)
SSH_MAX_OUTPUT = env_int("SSH_MAX_OUTPUT", 60000)


def _allow_patterns() -> list[re.Pattern[str]]:
    raw = env("SHELL_ALLOW")
    if not raw:
        return []
    return [re.compile(line.strip()) for line in raw.splitlines() if line.strip()]


_FORBIDDEN_SHELL_META = re.compile(r"[;&|`<>]|\$\(|\$\{")


def _gate(command: str) -> list[list[str]]:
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
    parsed_commands: list[list[str]] = []
    for raw_line in (command or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if not any(p.match(line) for p in patterns):
            raise PermissionError(f"command not in SHELL_ALLOW: {line[:120]}")
        argv = shlex.split(line)
        if not argv:
            continue
        parsed_commands.append(argv)
    if not parsed_commands:
        raise ValueError("empty command")
    return parsed_commands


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
        commands = _gate(command)
        workdir = str(resolve_path(cwd, must_exist=True)) if cwd else str(resolve_path("."))
        limit = timeout or TIMEOUT
        run_env = {**os.environ, "PAGER": "cat", "GIT_PAGER": "cat"}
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
            stdin, stdout, stderr = client.exec_command(command, timeout=timeout or SSH_TIMEOUT)
            stdin.close()
            out = stdout.read().decode("utf-8", "replace")
            err = stderr.read().decode("utf-8", "replace")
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
            allow_patterns=[line for line in allowed.splitlines() if line.strip()],
            workspace=str(resolve_path(".")),
            ssh_targets=sorted(_targets()),
            note="deny means local execution is off; ssh_run is independent of this gate",
        )
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}")


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
