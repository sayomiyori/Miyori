"""Agent loop: a local model, a tool belt, and a streaming event feed.

The loop is deliberately small: one model round, execute the requested tools,
append the results, repeat until the model stops asking for tools or the step
budget runs out. Everything the UI shows is an event dict, so a new frontend
only has to consume the same stream.
"""
from __future__ import annotations

import asyncio
import contextvars
import json
import os
import re
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable

import anyio
import httpx

from . import ctx_index as ctx_index_mod
from . import mcp as mcp_mod
from . import observability
from . import providers as providers_mod
from . import skills as skills_mod
from . import store
from . import tools

try:  # the model catalog lives next to the agent packages, not inside them
    from models import registry as model_registry
except ImportError:  # without a catalog the agent runs on MIYORI_MODEL_BASE/NAME
    model_registry = None  # type: ignore[assignment]

ROOT = Path(os.environ.get("MIYORI_ROOT", Path.home() / "miyori"))
WORKSPACE = Path(os.environ.get("MIYORI_WORKSPACE", ROOT / "workspace"))
AGENTS_MD = WORKSPACE / "AGENTS.md"
MODEL_BASE = os.environ.get("MIYORI_MODEL_BASE", "http://127.0.0.1:8081")
MODEL_NAME = os.environ.get("MIYORI_MODEL_NAME", "local-model")
MAX_STEPS = int(os.environ.get("MIYORI_MAX_STEPS", "64"))
MAX_TOKENS = int(os.environ.get("MIYORI_MAX_TOKENS", "3072"))
TEMPERATURE = float(os.environ.get("MIYORI_TEMPERATURE", "0.6"))
MCP_CONFIG = Path(os.environ.get("MIYORI_MCP_CONFIG", ROOT / "agent" / "mcp.json"))
AGENTS_MD_MAX_CHARS = int(os.environ.get("MIYORI_AGENTS_MD_MAX_CHARS", "4000"))
IMAGE_TOKENS_ESTIMATE = 2048
APPROVAL_TIMEOUT = max(0.05, float(os.environ.get("MIYORI_APPROVAL_TIMEOUT", "120")))

_SENSITIVE_ARG_RE = re.compile(
    r"(pass(word|phrase)?|secret|token|api[_-]?key|auth(orization)?|cookie|credential|private[_-]?key)",
    re.IGNORECASE,
)
_INLINE_BEARER_RE = re.compile(r"(Bearer\s+)[^\s'\";]+", re.IGNORECASE)
_URL_USERINFO_RE = re.compile(r"(https?://)([^:/\s@]+):([^@/\s]+)@")
_MCP_DANGEROUS_SERVERS = frozenset({"shell", "ssh"})
_MCP_DANGEROUS_WORDS = frozenset({
    "exec", "shell", "run", "delete", "remove", "drop", "write", "create",
    "update", "put", "post", "ssh", "restart", "stop", "kill", "gen",
    "edit", "upscale", "upload", "commit", "push", "set", "patch", "modify",
    "clear", "reset", "move", "rename", "copy", "mkdir", "send", "apply",
    "alter", "eval", "grant", "revoke", "chmod", "chown",
})
_MCP_READ_WORDS = frozenset({
    "get", "list", "read", "search", "find", "status", "health",
    "info", "describe", "fetch", "query",
})
_READ_BUILTIN_TOOLS = frozenset({
    "read_file", "list_dir", "grep", "http_fetch", "web_search",
    "ctx_search", "ctx_stats", "model_list", "gpu_status",
    "skill_list", "skill_read", "delegate_to_local_agent",
})

Emit = Callable[[dict[str, Any]], Awaitable[None]]


def json_safe(value: Any) -> Any:
    """Make a tool result JSON-serialisable; bytes are decoded, dicts walked."""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, dict):
        return {k: json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    return value


_mcp_servers: list[mcp_mod.McpServer] = []
_mcp_init_errors: list[str] = []
_mcp_ready = False
_mcp_init_lock = asyncio.Lock()
_active_turns: dict[str, dict[str, Any]] = {}
_pending_approvals: dict[str, dict[str, Any]] = {}


def _owner_matches(entry_owner: str, owner: str | None, allow_legacy: bool) -> bool:
    if owner is None:
        return True
    return entry_owner == owner or (allow_legacy and entry_owner == "")


def classify_tool_risk(name: str, args: dict[str, Any] | None = None) -> str:
    """Classify tool call risk into 'read', 'write', or 'dangerous' (fail-safe to 'write')."""
    low = (name or "").strip().lower()
    if low == "device_exec":
        act = str((args or {}).get("action") or "").strip().lower()
        if act in ("list_dir", "read_file"):
            return "read"
        if act == "run_shell":
            return "dangerous"
        return "write"
    if low in _READ_BUILTIN_TOOLS:
        return "read"
    if low in ("shell", "model_switch", "model_stop"):
        return "dangerous"
    if low in ("write_file", "edit_file", "ctx_index"):
        return "write"
    if low.startswith("mcp__"):
        parts = low.split("__", 2)
        srv = parts[1] if len(parts) > 1 else ""
        sub = parts[2] if len(parts) > 2 else low
        if srv in _MCP_DANGEROUS_SERVERS:
            return "dangerous"
        words = [w for w in re.split(r"[_\-.]+", sub) if w]
        if any(w in _MCP_DANGEROUS_WORDS for w in words):
            return "dangerous"
        if any(w in _MCP_READ_WORDS for w in words):
            return "read"
        return "write"
    return "write"


def _scrub_inline_secrets(text: str) -> str:
    text = _INLINE_BEARER_RE.sub(r"\1***", text)
    text = _URL_USERINFO_RE.sub(r"\1***:***@", text)
    return text


def _redact_approval_value(val: Any, depth: int = 0) -> Any:
    if depth >= 4:
        return "..."
    if isinstance(val, dict):
        out: dict[str, Any] = {}
        for k, v in list(val.items())[:25]:
            ks = str(k)
            out[ks] = "***" if _SENSITIVE_ARG_RE.search(ks) else _redact_approval_value(v, depth + 1)
        return out
    if isinstance(val, (list, tuple)):
        return [_redact_approval_value(item, depth + 1) for item in list(val)[:20]]
    if isinstance(val, str):
        scrubbed = _scrub_inline_secrets(val)
        return scrubbed if len(scrubbed) <= 240 else scrubbed[:240] + "...[truncated]"
    return val


def _preview_tool_args(args: dict[str, Any] | None) -> str:
    if not args:
        return "{}"
    redacted = _redact_approval_value(args)
    raw = json.dumps(redacted, ensure_ascii=False, default=str)
    return raw if len(raw) <= 500 else raw[:497] + "..."


def cancel_approvals_for_turn(turn_id: str) -> int:
    """Unblock and cancel any pending tool approvals owned by `turn_id`."""
    count = 0
    for entry in list(_pending_approvals.values()):
        if entry.get("turn_id") == turn_id and entry.get("decision") is None:
            entry["decision"] = "cancelled"
            entry["event"].set()
            count += 1
    return count


def list_pending_approvals(
    owner: str | None = None,
    allow_legacy: bool = False,
    session_id: str | None = None,
) -> list[dict[str, Any]]:
    rows = []
    for entry in list(_pending_approvals.values()):
        if entry.get("decision") is not None:
            continue
        if session_id and entry.get("session_id") != session_id:
            continue
        if not _owner_matches(str(entry.get("owner") or ""), owner, allow_legacy):
            continue
        rows.append({
            "id": entry["id"],
            "turn_id": entry["turn_id"],
            "session_id": entry["session_id"],
            "tool": entry["tool"],
            "risk": entry["risk"],
            "args_preview": entry["args_preview"],
            "created": entry["created"],
            "expires": entry["expires"],
        })
    rows.sort(key=lambda r: float(r["created"]))
    return rows


def resolve_approval(
    approval_id: str,
    decision: str,
    owner: str | None = None,
    allow_legacy: bool = False,
    reason: str = "",
) -> tuple[int, dict[str, Any]]:
    norm = (decision or "").strip().lower()
    if norm in ("approved", "allow", "yes"):
        norm = "approve"
    elif norm in ("denied", "reject", "no"):
        norm = "deny"
    if norm not in ("approve", "deny"):
        return 400, {"error": "decision must be 'approve' or 'deny'"}

    entry = _pending_approvals.get(approval_id)
    if entry is None or not _owner_matches(str(entry.get("owner") or ""), owner, allow_legacy):
        return 404, {"error": "approval not found"}
    if entry.get("decision") is not None:
        return 409, {"error": f"approval already resolved: {entry['decision']}"}

    entry["decision"] = norm
    entry["reason"] = (reason or "").strip()[:300]
    entry["event"].set()
    return 200, {"ok": True, "id": approval_id, "decision": norm}


async def request_tool_approval(
    emit: Emit,
    *,
    turn_id: str,
    session_id: str,
    owner: str,
    tool_name: str,
    args: dict[str, Any],
    risk: str,
    cancel_event: asyncio.Event,
) -> tuple[bool, str]:
    """Pause turn execution until the user approves/denies, timeout expires, or turn is cancelled."""
    aid = f"apr_{uuid.uuid4().hex[:12]}"
    eff_timeout = max(0.05, float(APPROVAL_TIMEOUT))
    now = time.time()
    preview = _preview_tool_args(args)
    entry: dict[str, Any] = {
        "id": aid,
        "turn_id": turn_id,
        "session_id": session_id,
        "owner": owner or "",
        "tool": tool_name,
        "risk": risk,
        "args_preview": preview,
        "created": now,
        "expires": now + eff_timeout,
        "decision": None,
        "reason": "",
        "event": asyncio.Event(),
    }
    wait_ev: asyncio.Task[Any] | None = None
    wait_cancel: asyncio.Task[Any] | None = None
    try:
        _pending_approvals[aid] = entry
        await emit({
            "type": "approval_required",
            "id": aid,
            "turn_id": turn_id,
            "session_id": session_id,
            "tool": tool_name,
            "risk": risk,
            "args_preview": preview,
            "timeout_s": eff_timeout,
        })

        wait_ev = asyncio.create_task(entry["event"].wait())
        wait_cancel = asyncio.create_task(cancel_event.wait())
        done, pending = await asyncio.wait(
            [wait_ev, wait_cancel],
            timeout=eff_timeout,
            return_when=asyncio.FIRST_COMPLETED,
        )
        for p in pending:
            p.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

        if cancel_event.is_set() or entry.get("decision") == "cancelled":
            if entry.get("decision") is None:
                entry["decision"] = "cancelled"
            raise asyncio.CancelledError()

        if not done and entry.get("decision") is None:
            entry["decision"] = "timeout"
            entry["reason"] = f"approval timed out after {eff_timeout:.1f}s"
    finally:
        to_await = []
        for t in (wait_ev, wait_cancel):
            if t is not None and not t.done():
                t.cancel()
                to_await.append(t)
        if to_await:
            with anyio.CancelScope(shield=True):
                try:
                    await asyncio.gather(*to_await, return_exceptions=True)
                except Exception:
                    pass
        _pending_approvals.pop(aid, None)

    dec = str(entry.get("decision") or "deny")
    await emit({
        "type": "approval_resolved",
        "id": aid,
        "turn_id": turn_id,
        "tool": tool_name,
        "decision": dec,
    })
    if cancel_event.is_set():
        raise asyncio.CancelledError()
    if dec == "approve":
        return True, ""
    if dec == "timeout":
        return False, f"tool '{tool_name}' execution denied: {entry['reason']}"
    suffix = f" ({entry['reason']})" if entry.get("reason") else ""
    return False, f"tool '{tool_name}' execution denied by user{suffix}"


def register_turn(
    turn_id: str,
    session_id: str,
    owner: str = "",
    allow_legacy: bool = False,
    cancel_event: asyncio.Event | None = None,
) -> asyncio.Event:
    ev = cancel_event or asyncio.Event()
    _active_turns[turn_id] = {
        "turn_id": turn_id,
        "cancel_event": ev,
        "task": None,
        "session_id": session_id,
        "owner": owner,
        "allow_legacy": allow_legacy,
        "shutdown": False,
        "task_cancelled": False,
    }
    return ev


def bind_turn_task(turn_id: str, task: asyncio.Task[Any]) -> None:
    entry = _active_turns.get(turn_id)
    if entry is None:
        return
    entry["task"] = task
    if entry["cancel_event"].is_set() and not task.done() and not entry.get("task_cancelled"):
        entry["task_cancelled"] = True
        task.cancel()


def unregister_turn(turn_id: str) -> None:
    _active_turns.pop(turn_id, None)


def _cancel_active_entry(entry: dict[str, Any], *, shutdown: bool = False) -> None:
    if shutdown:
        entry["shutdown"] = True
    entry["cancel_event"].set()
    tid = str(entry.get("turn_id") or "")
    if tid:
        cancel_approvals_for_turn(tid)
    task = entry.get("task")
    if task is not None and not task.done() and not entry.get("task_cancelled"):
        entry["task_cancelled"] = True
        task.cancel()


def cancel_turn(turn_id: str, owner: str | None = None, allow_legacy: bool = False) -> dict[str, Any] | None:
    entry = _active_turns.get(turn_id)
    was_active = False
    if entry is not None:
        if not _owner_matches(str(entry.get("owner") or ""), owner, allow_legacy):
            return None
        _cancel_active_entry(entry, shutdown=False)
        was_active = True

    db_row = store.get_turn(turn_id, owner=owner, allow_legacy=allow_legacy)
    if entry is None and db_row is None:
        return None

    status = "cancelled"
    if db_row is not None:
        if db_row["status"] == "working":
            updated = store.update_turn(
                turn_id, status="cancelled", error="cancelled by client", finished=time.time()
            )
            status = (updated or {}).get("status", "cancelled")
        else:
            status = str(db_row["status"])
    return {"ok": True, "turn_id": turn_id, "status": status, "was_active": was_active}


def _cancel_matching_turns(
    *,
    owner: str | None = None,
    allow_legacy: bool = False,
    session_id: str | None = None,
    error: str = "cancelled by client",
) -> int:
    count = 0
    for tid, entry in list(_active_turns.items()):
        if session_id is not None and entry.get("session_id") != session_id:
            continue
        if not _owner_matches(str(entry.get("owner") or ""), owner, allow_legacy):
            continue
        _cancel_active_entry(entry, shutdown=False)
        store.update_turn(tid, status="cancelled", error=error, finished=time.time())
        count += 1
    return count


def cancel_session_turns(session_id: str, owner: str | None = None, allow_legacy: bool = False) -> int:
    """Cancel all active turns belonging to `session_id` and mark working rows cancelled."""
    return _cancel_matching_turns(
        owner=owner, allow_legacy=allow_legacy, session_id=session_id, error="session deleted"
    )


def cancel_owner_turns(owner: str | None = None, allow_legacy: bool = False) -> int:
    """Cancel all active turns visible to `owner` (used when clearing all sessions)."""
    return _cancel_matching_turns(
        owner=owner, allow_legacy=allow_legacy, session_id=None, error="session deleted"
    )


async def cancel_all_active_turns(timeout: float = 3.0) -> int:
    """Cooperatively interrupt all active turns on agent shutdown and await completion."""
    count = 0
    tasks: list[asyncio.Task[Any]] = []
    for tid, entry in list(_active_turns.items()):
        _cancel_active_entry(entry, shutdown=True)
        task = entry.get("task")
        if task is not None and not task.done():
            tasks.append(task)
        await asyncio.to_thread(
            store.update_turn, tid, status="interrupted", error="agent shutting down", finished=time.time()
        )
        count += 1
    if tasks:
        await asyncio.wait(tasks, timeout=timeout)
    return count


def default_model() -> str:
    """The `agent` role from the catalog, falling back to the environment."""
    if model_registry is not None:
        try:
            bound = model_registry.model_for_role("agent")
            if bound:
                return bound
        except model_registry.RegistryError:
            pass
    return MODEL_NAME


_TURN_OPTS: contextvars.ContextVar[dict[str, Any]] = contextvars.ContextVar(
    "miyori_turn_opts", default={}
)

EFFORT_PROFILES: dict[str, dict[str, Any]] = {
    "low": {"max_steps": 12, "max_tokens": 2048, "reasoning_effort": "low"},
    "medium": {"max_steps": 32, "max_tokens": 4096, "reasoning_effort": "medium"},
    "high": {"max_steps": 64, "max_tokens": 12288, "reasoning_effort": "high"},
    "max": {"max_steps": 96, "max_tokens": 16384, "reasoning_effort": "high"},
}


def endpoint_info(model: str | None) -> tuple[str, str, str, str, int | None]:
    """Return (base_url, api_model_name, token, protocol, context_max) for a local or api: model."""
    name = (model or "").strip() or default_model()
    if name.startswith("api:"):
        info = providers_mod.resolve_model(name)
        assert info is not None
        return info["base"], info["remote_model"], info["api_key"], info["protocol"], info["context_max"]
    if model_registry is None:
        return MODEL_BASE, name, "", "local", None
    try:
        return model_registry.base_for(name), name, model_registry.token_for(name), "local", None
    except model_registry.RegistryError:
        return MODEL_BASE, name, "", "local", None


def endpoint(model: str | None) -> tuple[str, str, str]:
    """(base_url, model_name, token) for one turn. The catalog wins over env."""
    base, name, token, _, _ = endpoint_info(model)
    return base, name, token


TONE_PRESETS: dict[str, str] = {
    "balanced": "",
    "warm": "Conversational demeanor: warm, empathetic, approachable, and supportive while staying accurate and clear.",
    "concise": "Conversational demeanor: direct, compact, and to the point. Skip filler, throat-clearing, and long preambles.",
    "formal": "Conversational demeanor: composed, executive business tone, precise terminology, objective and structured.",
    "mentor": "Conversational demeanor: patient senior mentor. Explain reasoning, key trade-offs, and practical examples clearly.",
    "witty": "Conversational demeanor: lively, sharp, with subtle dry wit when natural, never sacrificing technical accuracy.",
    "technical": "Response style: engineering precision, exact commands, file paths, edge cases, and verification steps.",
    "business_1c": "Response style: formal corporate clarity tailored for 1C:Enterprise, accounting workflows, and auditability.",
    "creative": "Response style: vivid, structured, and visually expressive for copy, prompts, and media briefs.",
}

_TRAIT_HINTS: dict[str, dict[str, str]] = {
    "warmth": {
        "restrained": "Keep tone neutral and matter-of-fact.",
        "warm": "Keep tone noticeably warm and welcoming.",
    },
    "brevity": {
        "short": "Keep replies compact and concise unless deep detail is requested.",
        "detailed": "Give thorough, well-explained answers with clear step-by-step context.",
    },
    "structure": {
        "prose": "Prefer flowing paragraphs over heavy bullet lists when explaining ideas.",
        "lists": "Organize answers with clear headings and scannable bullet points.",
    },
    "emoji": {
        "none": "Do not use emojis.",
        "rare": "Use emojis very sparingly when helpful.",
        "moderate": "Use tasteful emojis where natural to improve clarity.",
    },
}


def _compile_traits(traits: dict[str, str] | None) -> str:
    if not isinstance(traits, dict):
        return ""
    notes = []
    for key, table in _TRAIT_HINTS.items():
        val = str(traits.get(key) or "").strip().lower()
        if val in table:
            notes.append(table[val])
    return " ".join(notes)


def _system_prompt(project: dict[str, Any] | None = None,
                   memories: list[dict[str, Any]] | None = None,
                   tone: str = "balanced",
                   custom_tone: str = "",
                   traits: dict[str, str] | None = None,
                   active_workspace: Path | str | None = None,
                   about_user: str = "") -> str:
    ws_label = str(active_workspace or WORKSPACE)
    if project and project.get("workspace_path"):
        if project.get("kind") == "remote" and project.get("ssh_host"):
            ws_label = f"SSH {project['ssh_host']}:{project['workspace_path']}"
        else:
            ws_label = str(project["workspace_path"])
    parts = [
        "You are an engineering agent running on a self-hosted server.",
        f"Active project workspace: {ws_label}. Relative file paths resolve inside this workspace. "
        "You have full access to shell, file tools, the web, and MCP servers.",
        "Autonomous Project Building: when the user asks you to build a website, .html page, mini-app, script, "
        "or multi-file project, do NOT only paste snippets in chat — create complete, ready-to-run files directly "
        "in the active workspace via write_file/edit_file (use index.html as entrypoint for web apps), verify "
        "syntax or execution via shell/list_dir, and clearly list the created file paths so the user can open "
        "the live preview or download .html / .zip.",
        "Interactive Visuals: when presenting quantitative metrics, comparisons, 1C analytics, or benchmarks, "
        "render live interactive charts by emitting a fenced ```chart JSON block: "
        "{\"type\":\"bar\"|\"line\"|\"area\"|\"pie\",\"title\":\"...\",\"xKey\":\"name\","
        "\"series\":[{\"key\":\"value\",\"label\":\"...\"}],\"data\":[{\"name\":\"...\",\"value\":123}]}. "
        "For architecture, flow, ER, or sequence diagrams, emit a fenced ```mermaid block.",
        "Work iteratively: look around first (list_dir, read_file, shell), then edit files, "
        "then verify the result with a command. Never invent file contents - read them.",
        f"Today is {datetime.now().strftime('%Y-%m-%d')}.",
    ]
    if about_user and about_user.strip():
        parts.append("User & role profile:\n" + about_user.strip()[:1200])
    eff_tone = (tone or (project.get("tone") if project else "") or "balanced").strip().lower()
    tone_note = TONE_PRESETS.get(eff_tone, "")
    trait_note = _compile_traits(traits)
    if trait_note:
        tone_note = (tone_note + " " if tone_note else "") + trait_note
    if custom_tone and custom_tone.strip():
        tone_note = (tone_note + "\n" if tone_note else "") + "Custom demeanor: " + custom_tone.strip()[:600]
    if tone_note:
        parts.append(tone_note)
    if project and project.get("instructions"):
        parts.append(f"Project instructions ({project.get('name', project.get('id', 'project'))}):\n{project['instructions'][:4000]}")
    if memories:
        mem_lines = "\n".join(f"- [{m['scope']}] {m['content']}" for m in memories)
        parts.append("User memory (explicit facts enabled by the operator):\n" + mem_lines)
    if AGENTS_MD.is_file():
        try:
            limit = int(os.environ.get("MIYORI_AGENTS_MD_MAX_CHARS", str(AGENTS_MD_MAX_CHARS)))
            body = AGENTS_MD.read_text(encoding="utf-8", errors="replace")[:max(0, limit)]
        except OSError:
            body = ""
        if body:
            parts.append("Project context (AGENTS.md):\n" + body)
    block = skills_mod.prompt_block()
    if block:
        parts.append(block)
    return "\n\n".join(parts)


def _register_mcp_server_tools(srv: mcp_mod.McpServer, listed: list[dict[str, Any]]) -> dict[str, Callable[..., dict]]:
    registered: dict[str, Callable[..., dict]] = {}
    skip = set(srv.name and [t for t in (srv.env.get("MIYORI_SKIP") or "").split(",") if t] or [])
    existing = {entry.get("function", {}).get("name") for entry in tools.SCHEMA}
    for tool in listed:
        tname = tool.get("name")
        if not tname or tname in skip:
            continue
        full = f"mcp__{srv.name}__{tname}"
        schema = tool.get("inputSchema") or {"type": "object", "properties": {}}

        def _call(_srv=srv, _name=tname, **kwargs):
            return _srv.call(_name, kwargs)

        registered[full] = _call
        if full not in existing:
            tools.SCHEMA.append({"type": "function", "function": {
                "name": full,
                "description": (tool.get("description") or "")[:500],
                "parameters": schema}})
            existing.add(full)
    if registered:
        tools.register_mcp(registered)
    return registered


async def init_mcp() -> dict[str, Any]:
    """Start configured MCP servers once under a lock; retain failed servers for status & reset."""
    global _mcp_ready
    async with _mcp_init_lock:
        if _mcp_ready:
            names = sorted(n for n in tools.REGISTRY if n.startswith("mcp__"))
            return {
                "servers": [s.name for s in _mcp_servers if s._initialized],
                "tools": len(names),
                "errors": list(_mcp_init_errors),
            }
        _mcp_init_errors.clear()
        servers = mcp_mod.load_servers(MCP_CONFIG)
        total_registered = 0
        for srv in servers:
            try:
                listed = await asyncio.to_thread(srv.initialize)
            except (mcp_mod.McpError, OSError) as exc:
                await asyncio.to_thread(srv.stop)
                clean_exc = mcp_mod._scrub_secret_text(str(exc))[:300]
                srv.mark_init_failed(clean_exc)
                _mcp_init_errors.append(f"{srv.name}: {clean_exc}")
                _mcp_servers.append(srv)
                continue
            reg = _register_mcp_server_tools(srv, listed)
            total_registered += len(reg)
            _mcp_servers.append(srv)
        _mcp_ready = True
        return {
            "servers": [s.name for s in _mcp_servers if s._initialized],
            "tools": total_registered,
            "errors": list(_mcp_init_errors),
        }


async def mcp_status(probe: bool = False) -> dict[str, Any]:
    """Return MCP server health snapshots, optionally probing active servers."""
    init_info = await init_mcp()
    if probe and _mcp_servers:
        async def _probe_one(srv: mcp_mod.McpServer) -> dict[str, Any]:
            was_init = srv._initialized
            snap = await asyncio.to_thread(srv.health_probe)
            if not was_init and srv._initialized and srv._tools:
                _register_mcp_server_tools(srv, srv._tools)
            return snap

        snaps = list(await asyncio.gather(*(_probe_one(srv) for srv in _mcp_servers)))
    else:
        snaps = [srv.snapshot() for srv in _mcp_servers]
    healthy_names = {
        str(s.get("name") or "")
        for s in snaps
        if s.get("initialized") and (not probe or s.get("last_probe_ok") is not False)
    }
    if healthy_names:
        _mcp_init_errors[:] = [
            e for e in _mcp_init_errors if e.split(":", 1)[0].strip() not in healthy_names
        ]
    return {"servers": snaps, "errors": list(_mcp_init_errors)}


async def mcp_reset(name: str) -> dict[str, Any] | None:
    """Reset the transport circuit breaker for MCP server `name`."""
    await init_mcp()
    target = (name or "").strip()
    for srv in _mcp_servers:
        if srv.name == target:
            srv.reset_circuit()
            return {"ok": True, "server": srv.snapshot()}
    return None


def mcp_logs(server: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    """Return recent secret-redacted MCP call logs."""
    return mcp_mod.recent_call_logs(server=server, limit=limit)


def shutdown_mcp() -> None:
    for srv in _mcp_servers:
        srv.stop()


def _chat_template_kwargs(thinking: bool | None = None) -> dict[str, Any]:
    """Default Qwen contract disables inline thinking unless toggled per-turn."""
    raw = os.environ.get("MIYORI_CHAT_TEMPLATE_KWARGS")
    if raw is None:
        base_kw: dict[str, Any] = {"enable_thinking": False}
    else:
        s = raw.strip()
        if not s:
            base_kw = {}
        else:
            try:
                parsed = json.loads(s)
                base_kw = dict(parsed) if isinstance(parsed, dict) else {"enable_thinking": False}
            except ValueError:
                base_kw = {"enable_thinking": False}
    if thinking is not None:
        base_kw["enable_thinking"] = bool(thinking)
    return base_kw


_REASONING_MODEL_RE = re.compile(r"(o1|o3|o4|gpt-5|reasoner|qwq|\br1\b|thinking)", re.IGNORECASE)


async def _chat_stream(messages: list[dict], schema: list[dict],
                       base: str, name: str, token: str = "",
                       max_tokens: int | None = None,
                       thinking: bool | None = None,
                       effort: str | None = None,
                       protocol: str | None = None,
                       on_reasoning: Callable[[str], Awaitable[None]] | None = None) -> tuple[str, str, list[dict], dict]:
    """One model round. Returns (content, reasoning, tool_calls, usage)."""
    opts = _TURN_OPTS.get()
    eff_thinking = opts.get("thinking") if thinking is None else thinking
    eff_effort = opts.get("effort") if effort is None else effort
    eff_protocol = protocol or opts.get("protocol") or "local"
    eff_max_tokens = MAX_TOKENS if max_tokens is None else int(max_tokens)
    cancel_ev: asyncio.Event | None = opts.get("cancel_event")
    eff_on_reasoning = on_reasoning if on_reasoning is not None else opts.get("_on_reasoning")
    if cancel_ev is not None and cancel_ev.is_set():
        raise asyncio.CancelledError()

    if eff_protocol == "anthropic":
        return await providers_mod.stream_anthropic(
            messages, schema, base, name, token, eff_max_tokens,
            thinking=bool(eff_thinking), effort=str(eff_effort or "medium"),
            cancel_event=cancel_ev, on_reasoning=eff_on_reasoning,
        )

    opt_temp = opts.get("temperature")
    opt_top_p = opts.get("top_p")
    opt_cache = opts.get("cache_prompt")
    eff_temp = TEMPERATURE if opt_temp is None else max(0.0, min(2.0, float(opt_temp)))
    eff_top_p = 0.95 if opt_top_p is None else max(0.05, min(1.0, float(opt_top_p)))

    body: dict[str, Any] = {
        "model": name,
        "messages": messages,
        "stream": True,
        "temperature": eff_temp,
        "top_p": eff_top_p,
        "max_tokens": eff_max_tokens,
        "stream_options": {"include_usage": True},
    }
    if eff_protocol == "local":
        body["cache_prompt"] = True if opt_cache is None else bool(opt_cache)
        ct_kwargs = _chat_template_kwargs(eff_thinking)
        if ct_kwargs:
            body["chat_template_kwargs"] = ct_kwargs
        url = f"{base.rstrip('/')}/v1/chat/completions"
    else:
        # External OpenAI-compatible provider
        url = providers_mod.openai_chat_url(base)
        if eff_thinking and eff_effort and _REASONING_MODEL_RE.search(name):
            prof = EFFORT_PROFILES.get(str(eff_effort).lower(), EFFORT_PROFILES["medium"])
            body["reasoning_effort"] = prof["reasoning_effort"]
    if schema:
        body["tools"] = schema
        body["tool_choice"] = "auto"
    content: list[str] = []
    reasoning: list[str] = []
    reasoning_buf: list[str] = []
    reasoning_buf_len = 0
    last_r_flush = time.perf_counter()
    calls: list[dict] = []
    usage: dict[str, Any] = {}
    t_req = time.perf_counter()
    first_chunk_t: float | None = None
    async with httpx.AsyncClient(timeout=httpx.Timeout(20, read=900), trust_env=not providers_mod._is_local_url(url)) as cli:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        tp = observability.current_traceparent()
        if tp:
            headers["traceparent"] = tp
        async with cli.stream("POST", url, json=body, headers=headers) as resp:
            if resp.status_code != 200:
                raw = (await resp.aread())[:400].decode("utf-8", "replace").strip()
                if resp.status_code == 503 and not raw:
                    raise RuntimeError("model HTTP 503 (модель на сервере сейчас занята или перезапускается)")
                raise RuntimeError(f"model HTTP {resp.status_code}: {raw}")
            async for line in resp.aiter_lines():
                if cancel_ev is not None and cancel_ev.is_set():
                    raise asyncio.CancelledError()
                if not line or not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    obj = json.loads(data)
                except ValueError:
                    continue
                if obj.get("usage"):
                    usage = obj["usage"]
                for ch in obj.get("choices", []):
                    delta = ch.get("delta") or {}
                    piece = delta.get("content") or ""
                    think = delta.get("reasoning_content") or ""
                    if first_chunk_t is None and (piece or think or delta.get("tool_calls")):
                        first_chunk_t = time.perf_counter()
                    if think:
                        reasoning.append(think)
                        if eff_on_reasoning is not None:
                            reasoning_buf.append(think)
                            reasoning_buf_len += len(think)
                            now_r = time.perf_counter()
                            if reasoning_buf_len >= 48 or (now_r - last_r_flush) >= 0.08:
                                await eff_on_reasoning("".join(reasoning_buf))
                                reasoning_buf.clear()
                                reasoning_buf_len = 0
                                last_r_flush = now_r
                    if piece:
                        content.append(piece)
                    for tc in delta.get("tool_calls") or []:
                        idx = int(tc.get("index", 0))
                        while len(calls) <= idx:
                            calls.append({"id": "", "type": "function",
                                          "function": {"name": "", "arguments": ""}})
                        slot = calls[idx]
                        if tc.get("id"):
                            slot["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            slot["function"]["name"] += fn["name"]
                        if fn.get("arguments"):
                            slot["function"]["arguments"] += fn["arguments"]
    if eff_on_reasoning is not None and reasoning_buf:
        await eff_on_reasoning("".join(reasoning_buf))
        reasoning_buf.clear()
    end_t = time.perf_counter()
    if isinstance(opts, dict):
        ttft_ms = round((first_chunk_t - t_req) * 1000.0, 2) if first_chunk_t is not None else None
        gen_tok = int((usage or {}).get("completion_tokens") or 0)
        if gen_tok > 0:
            dec_s = (end_t - first_chunk_t) if first_chunk_t is not None and (end_t - first_chunk_t) > 0.005 else max(end_t - t_req, 0.01)
            dec_tps = round(gen_tok / dec_s, 2)
        else:
            dec_tps = None
        opts["_last_metrics"] = {"ttft_ms": ttft_ms, "decode_tok_s": dec_tps}
    return "".join(content), "".join(reasoning), calls, usage


AUTO_START = os.environ.get("MIYORI_AUTO_START", "1") not in ("0", "false", "no")

# Rough prompt size estimate: characters per token. Deliberately pessimistic so
# the platform policy trips before the engine rejects the request.
CHARS_PER_TOKEN = float(os.environ.get("MIYORI_CHARS_PER_TOKEN", "3.5"))
AUTO_COMPACT_ENABLED = os.environ.get("MIYORI_AUTO_COMPACT", "1") not in ("0", "false", "no")
AUTO_COMPACT_THRESHOLD = min(0.95, max(0.5, float(os.environ.get("MIYORI_AUTO_COMPACT_THRESHOLD", "0.85"))))
AUTO_COMPACT_KEEP_TAIL = max(2, int(os.environ.get("MIYORI_AUTO_COMPACT_KEEP_TAIL", "6")))
MASK_TOOL_MIN_CHARS = max(200, int(os.environ.get("MIYORI_MASK_TOOL_MIN_CHARS", "1200")))
CTX_INDEX_MIN_CHARS = max(1024, int(os.environ.get("MIYORI_CTX_INDEX_MIN_CHARS", "4096")))
CTX_EXTERNALIZE_CHARS = max(2048, int(os.environ.get("MIYORI_CTX_EXTERNALIZE_CHARS", "16000")))

COMPACT_SYSTEM_PROMPT = """Compress older conversation turns into a crisp, high-signal engineering handoff checkpoint.
Preserve exact file paths, ports, database/1C/order/session IDs, commands, error messages, constraints, and what was ruled out.

Output these 5 exact markdown sections:
## Goal & Constraints
## Verified Decisions & Why
## Files, Commands & IDs
## Errors & Fixes
## Active Work & Next Steps

Optionally, ONLY if the turns establish up to 3 durable cross-session preferences or workspace facts (never secrets/passwords/tokens), append:
<durable_memories>
- concise durable fact
</durable_memories>"""


def estimate_tokens(messages: list[dict]) -> int:
    """Conservative prompt size estimate, used for the context policy only."""
    chars = 0
    images = 0
    for msg in messages:
        if not isinstance(msg, dict):
            chars += len(json.dumps(msg, ensure_ascii=False))
            continue
        content = msg.get("content")
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("type") == "image_url":
                    images += 1
                else:
                    chars += len(json.dumps(part, ensure_ascii=False))
            rest = {k: v for k, v in msg.items() if k != "content"}
            chars += len(json.dumps(rest, ensure_ascii=False)) + 16
        else:
            chars += len(json.dumps(msg, ensure_ascii=False))
    return int(chars / max(CHARS_PER_TOKEN, 1.0)) + images * IMAGE_TOKENS_ESTIMATE + 16


def _context_max_for(model: str, api_ctx_max: int | None = None) -> int | None:
    if api_ctx_max is not None:
        return int(api_ctx_max)
    if model_registry is None:
        return None
    try:
        return int(model_registry.context_limits(model)["max"])
    except model_registry.RegistryError:
        return None


def _context_budget(model: str, messages: list[dict],
                    desired_max_tokens: int | None = None,
                    api_ctx_max: int | None = None) -> tuple[int, str | None]:
    """Return (max_tokens_we_may_ask_for, error). Enforces the 512K platform policy.

    The model profile may declare a larger ceiling; the platform default applies
    when it does not. Requests that cannot fit must fail loudly - silently
    truncating the prompt turns a config error into a wrong answer.
    """
    opts = _TURN_OPTS.get()
    eff_desired = opts.get("desired_max_tokens") if desired_max_tokens is None else desired_max_tokens
    eff_api_ctx = opts.get("api_ctx_max") if api_ctx_max is None else api_ctx_max
    eff_max = MAX_TOKENS if eff_desired is None else int(eff_desired)
    ctx_max = _context_max_for(model, api_ctx_max=eff_api_ctx)
    if ctx_max is None:
        return eff_max, None
    prompt = estimate_tokens(messages)
    available = ctx_max - prompt
    if available < 256:
        return 0, (f"context_exceeds_model_limit: prompt about {prompt} tokens, "
                   f"model {model} allows {ctx_max}")
    return max(1, min(eff_max, available)), None


async def _ensure_model_ready(name: str) -> str | None:
    """Launch a catalog profile that should be up. Returns a note or an error."""
    if model_registry is None or not AUTO_START:
        return None
    try:
        if model_registry.online(name):
            return None
        prof = model_registry.profiles().get(name) or {}
        if prof.get("backend") == "external" or not prof.get("autostart"):
            return None
        await asyncio.to_thread(model_registry.launch, name)
        return f"{name}: started on GPU {','.join(str(g) for g in prof.get('gpus') or [])}"
    except model_registry.RegistryError as exc:
        return f"{name}: did not start - {exc}"


def _split_preserving_tool_pairs(items: list[dict], keep_tail: int) -> tuple[list[dict], list[dict]]:
    """Split non-system history into (older, tail) without orphaning tool-result messages."""
    n = len(items)
    if n <= keep_tail + 1:
        return [], items
    split = max(0, n - max(1, keep_tail))
    while split > 0 and items[split].get("role") == "tool":
        split -= 1
    if split < 2:
        return [], items
    return items[:split], items[split:]


def _mask_old_tool_observations(messages: list[dict], keep_tail: int) -> tuple[list[dict], int]:
    """Tier 1 (JetBrains Observation Masking): compact stale bulky tool outputs with zero extra LLM calls."""
    n = len(messages)
    cutoff = max(1, n - max(1, keep_tail))
    masked = 0
    out: list[dict] = []
    for idx, msg in enumerate(messages):
        if idx == 0 or idx >= cutoff or msg.get("role") != "tool":
            out.append(msg)
            continue
        content = msg.get("content")
        if not isinstance(content, str) or len(content) <= MASK_TOOL_MIN_CHARS:
            out.append(msg)
            continue
        if content.startswith("[Observation masked:"):
            out.append(msg)
            continue
        tname = msg.get("name") or "tool"
        stub = f"[Observation masked: tool={tname}, original={len(content)} chars; head={content[:220]!r}...]"
        out.append({**msg, "content": stub})
        masked += 1
    return out, masked


def _parse_compaction_output(raw: str) -> tuple[str, list[str]]:
    """Extract clean summary text plus optional <durable_memories> bullets."""
    m = re.search(r"<durable_memories>\s*(.*?)\s*</durable_memories>", raw, flags=re.DOTALL | re.IGNORECASE)
    memories: list[str] = []
    if m:
        for line in m.group(1).splitlines():
            clean = re.sub(r"^\s*[-*•]\s*", "", line).strip()
            if clean and len(clean) >= 6:
                memories.append(clean[:240])
            if len(memories) >= 3:
                break
        summary = (raw[:m.start()] + raw[m.end():]).strip()
    else:
        summary = raw.strip()
    return summary, memories


async def _summarize_older(older: list[dict], base: str, model_name: str,
                           token: str, max_ctx: int) -> tuple[str, list[str]]:
    max_chars = min(120_000, max(6_000, int(max_ctx * 0.45 * CHARS_PER_TOKEN)))
    lines: list[str] = []
    used = 0
    for m in older:
        raw_c = m.get("content")
        c_str = raw_c if isinstance(raw_c, str) else json.dumps(raw_c, ensure_ascii=False)
        line = f"{m.get('role')}: {c_str[:1500]}"
        if used + len(line) > max_chars:
            break
        lines.append(line)
        used += len(line) + 1
    prompt = [
        {"role": "system", "content": COMPACT_SYSTEM_PROMPT},
        {"role": "user", "content": "\n".join(lines)},
    ]
    content, _, _, _ = await _chat_stream(prompt, [], base, model_name, token, max_tokens=1536)
    return _parse_compaction_output(content or "")


async def compact_session(session_id: str, model: str | None = None, mode: str = "manual",
                          keep_tail: int = 4) -> dict[str, Any]:
    """Explicit /compact checkpoint with snapshot archive + durable memory extraction (never silent)."""
    hist = store.history(session_id, limit=200)
    older, tail = _split_preserving_tool_pairs(hist, keep_tail=keep_tail)
    if not older:
        return {"ok": True, "compacted": False, "before": len(hist), "after": len(hist), "saved_memories": []}
    base, model_name, token = endpoint(model)
    max_ctx = 524288
    if model_registry is not None:
        try:
            max_ctx = int(model_registry.context_limits(model_name)["max"])
        except model_registry.RegistryError:
            pass
    before_tokens = estimate_tokens(hist)
    parsed_summary, candidates = await _summarize_older(older, base, model_name, token, max_ctx)
    summary = "[Manual /compact checkpoint]\n" + (parsed_summary or "(empty summary)")
    sess = store.get_session(session_id) or {}
    scope = (sess.get("project_id") or "").strip() or "global"
    sess_owner = str(sess.get("owner") or "")
    sess_allow_leg = (not sess_owner) or (sess_owner == os.environ.get("MIYORI_USER", "miyori"))
    saved_mems = [
        m for f in candidates
        if (m := store.add_memory_if_new(f, scope=scope, owner=sess_owner, allow_legacy=sess_allow_leg)) is not None
    ]
    after_tokens = estimate_tokens([{"role": "assistant", "content": summary}, *tail])
    store.save_compaction_snapshot(session_id, mode, "summary", before_tokens, after_tokens, summary, older)
    counts = store.replace_with_summary(
        session_id, summary, keep_tail=len(tail),
        extra_meta={"mode": mode, "tier": "summary", "before_tokens": before_tokens, "after_tokens": after_tokens},
    )
    return {
        "ok": True, "compacted": True, "mode": mode, "tier": "summary",
        "before_tokens": before_tokens, "after_tokens": after_tokens,
        "saved_memories": saved_mems, "summary": summary, **counts,
    }


async def _auto_compress_if_needed(session_id: str, messages: list[dict], emit: Emit,
                                    model_name: str, base: str, token: str,
                                    project_id: str, stateful: bool,
                                    *, owner: str = "", allow_legacy: bool = False) -> list[dict]:
    """Two-tier non-silent auto-compression above threshold; never alters index-0 system prompt."""
    if not AUTO_COMPACT_ENABLED or model_registry is None or len(messages) < 3:
        return messages
    try:
        max_ctx = int(model_registry.context_limits(model_name)["max"])
    except model_registry.RegistryError:
        return messages
    before_tokens = estimate_tokens(messages)
    opts = _TURN_OPTS.get()
    opt_thresh = opts.get("auto_compact_threshold")
    eff_thresh = AUTO_COMPACT_THRESHOLD if opt_thresh is None else min(0.95, max(0.5, float(opt_thresh)))
    trigger = int(max_ctx * eff_thresh)
    if before_tokens < trigger and (max_ctx - before_tokens) >= 256:
        return messages

    # Tier 1: Zero-cost observation masking on stale tool outputs (keeps index 0 + tail warm)
    masked_msgs, masked_count = _mask_old_tool_observations(messages, keep_tail=AUTO_COMPACT_KEEP_TAIL)
    after_t1 = estimate_tokens(masked_msgs)
    if masked_count > 0 and after_t1 < trigger and (max_ctx - after_t1) >= 256:
        await emit({
            "type": "compacted",
            "mode": "auto",
            "tier": "mask",
            "before_tokens": before_tokens,
            "after_tokens": after_t1,
            "masked_tools": masked_count,
            "saved_memories": [],
        })
        return masked_msgs

    # Tier 2: Structured handoff summary + durable memory preservation + snapshot archive
    older, tail = _split_preserving_tool_pairs(masked_msgs[1:], keep_tail=AUTO_COMPACT_KEEP_TAIL)
    if len(older) < 2:
        return masked_msgs
    try:
        parsed_summary, candidates = await _summarize_older(older, base, model_name, token, max_ctx)
    except (httpx.HTTPError, RuntimeError):
        return masked_msgs
    if not parsed_summary:
        return masked_msgs

    scope = (project_id or "").strip() or "global"
    saved_mems: list[dict[str, Any]] = []
    if stateful and opts.get("auto_extract_memory", True):
        for fact in candidates:
            m = store.add_memory_if_new(fact, scope=scope, owner=owner, allow_legacy=allow_legacy)
            if m is not None:
                saved_mems.append(m)

    summary_block = "[Auto-compact checkpoint · memory preserved]\n" + parsed_summary
    compacted_msgs = [messages[0], {"role": "assistant", "content": summary_block}, *tail]
    after_t2 = estimate_tokens(compacted_msgs)
    if stateful:
        store.save_compaction_snapshot(
            session_id, "auto", "summary", before_tokens, after_t2, summary_block, older
        )
        store.replace_with_summary(
            session_id, summary_block, keep_tail=len(tail),
            extra_meta={"mode": "auto", "tier": "summary", "before_tokens": before_tokens, "after_tokens": after_t2},
        )
    await emit({
        "type": "compacted",
        "mode": "auto",
        "tier": "summary",
        "before_tokens": before_tokens,
        "after_tokens": after_t2,
        "masked_tools": masked_count,
        "saved_memories": [{"id": m["id"], "scope": m["scope"], "content": m["content"]} for m in saved_mems],
        "summary_preview": summary_block[:320],
    })
    return compacted_msgs


_DELEGATE_TOOL_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "delegate_to_local_agent",
        "description": (
            "Delegate a focused coding, 1C, document, or server inspection subtask to the fast local GPU 0 worker model."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "task": {"type": "string", "description": "Clear, self-contained instruction for the local GPU 0 model"},
                "context": {"type": "string", "description": "Optional context snippet or constraints"},
            },
            "required": ["task"],
        },
    },
}


_WRITE_TOOLS = frozenset({"write_file", "edit_file"})
_EXEC_TOOLS = frozenset({"shell"})


def _is_tool_blocked(tool_name: str, permission_mode: str, disabled: set[str]) -> str | None:
    if tool_name in disabled:
        return f"tool '{tool_name}' is disabled in user tool settings"
    mode = (permission_mode or "auto").strip().lower()
    is_exec = tool_name in _EXEC_TOOLS or tool_name.startswith("mcp__shell__")
    if mode == "safe_read" and (is_exec or tool_name in _WRITE_TOOLS):
        return f"tool '{tool_name}' is blocked by Read-Only (safe_read) permission mode"
    if mode == "no_shell" and is_exec:
        return f"tool '{tool_name}' is blocked by No-Shell (no_shell) permission mode"
    return None


async def run_turn(session_id: str, text: str, emit: Emit, model: str | None = None,
                   history: list[dict] | None = None,
                   user_content: str | list[dict[str, Any]] | None = None,
                   user_extra: dict[str, Any] | None = None,
                   project_id: str = "",
                   tone: str = "",
                   custom_tone: str = "",
                   auto_compact: bool = True,
                   thinking: bool | None = None,
                   effort: str | None = None,
                   traits: dict[str, str] | None = None,
                   use_orchestrator: bool = False,
                   orchestrator_model: str | None = None,
                   owner: str = "",
                   admin_user: str = "",
                   about_user: str = "",
                   memory_enabled: bool = True,
                   auto_extract_memory: bool = True,
                   temperature: float | None = None,
                   top_p: float | None = None,
                   max_steps_override: int | None = None,
                   cache_prompt: bool = True,
                   auto_compact_threshold: float | None = None,
                   ctx_externalize_chars: int | None = None,
                   permission_mode: str = "auto",
                   disabled_tools: list[str] | None = None,
                   ephemeral: bool = False,
                   turn_id: str | None = None,
                   cancel_event: asyncio.Event | None = None,
                   trace_id: str | None = None) -> None:
    worker_id = (model or "").strip() or default_model()
    orch_cfg = providers_mod.get_orchestrator()
    eff_orch_id = (orchestrator_model or "").strip() or (
        orch_cfg["model"] if (use_orchestrator and orch_cfg["model"]) or orch_cfg["enabled"] else ""
    )
    active_id = eff_orch_id if (eff_orch_id and eff_orch_id != worker_id) else worker_id

    trace_ctx = observability.current_trace_context()
    eff_trace_id = (trace_id or "").strip() or trace_ctx.get("trace_id") or observability.new_trace_id()
    eff_owner: str | None = owner.strip() if owner else None
    tid = (turn_id or "").strip() or f"turn_{uuid.uuid4().hex[:12]}"
    active_entry = _active_turns.get(tid)
    self_registered = False
    if active_entry is None:
        eff_cancel = register_turn(tid, session_id, eff_owner or "", False, cancel_event=cancel_event)
        cur_task = asyncio.current_task()
        if cur_task is not None:
            bind_turn_task(tid, cur_task)
        self_registered = True
    else:
        eff_cancel = cancel_event or active_entry["cancel_event"]

    if not ephemeral:
        await asyncio.to_thread(
            store.create_turn, tid, session_id, eff_owner or "", active_id, eff_trace_id
        )

    steps_box = [0]
    metrics_box: dict[str, Any] = {
        "started_epoch": time.time(),
        "started_perf": time.perf_counter(),
        "ttft_ms": None,
        "decode_tok_s": None,
        "usage": {},
    }

    def _finish_span(status_val: str, err_val: str, wall_ms_val: float) -> None:
        observability.record_turn_span(
            turn_id=tid,
            session_id=session_id,
            owner=eff_owner or "",
            model=active_id,
            status=status_val,
            steps=steps_box[0],
            wall_ms=wall_ms_val,
            ttft_ms=metrics_box.get("ttft_ms"),
            decode_tok_s=metrics_box.get("decode_tok_s"),
            usage=metrics_box.get("usage"),
            error=err_val,
            started_epoch=metrics_box["started_epoch"],
            trace_ctx={**trace_ctx, "trace_id": eff_trace_id},
        )

    try:
        if eff_cancel.is_set():
            raise asyncio.CancelledError()
        await emit({"type": "turn", "id": tid, "status": "working", "trace_id": eff_trace_id})
        final_status, final_error = await _run_turn_inner(
            session_id, text, emit, worker_id=worker_id, active_id=active_id,
            orchestrating=bool(eff_orch_id and eff_orch_id != worker_id),
            eff_owner=eff_owner, tid=tid, eff_cancel=eff_cancel, steps_box=steps_box,
            metrics_box=metrics_box,
            history=history, user_content=user_content, user_extra=user_extra,
            project_id=project_id, tone=tone, custom_tone=custom_tone,
            auto_compact=auto_compact, thinking=thinking, effort=effort,
            traits=traits, admin_user=admin_user, about_user=about_user,
            memory_enabled=memory_enabled, auto_extract_memory=auto_extract_memory,
            temperature=temperature, top_p=top_p, max_steps_override=max_steps_override,
            cache_prompt=cache_prompt, auto_compact_threshold=auto_compact_threshold,
            ctx_externalize_chars=ctx_externalize_chars, permission_mode=permission_mode,
            disabled_tools=disabled_tools, ephemeral=ephemeral,
        )
        wall_ms_val = round((time.perf_counter() - metrics_box["started_perf"]) * 1000.0, 2)
        if not ephemeral:
            await asyncio.to_thread(
                store.update_turn,
                tid,
                status=final_status,
                steps=steps_box[0],
                error=final_error,
                finished=time.time(),
                trace_id=eff_trace_id,
                ttft_ms=metrics_box.get("ttft_ms"),
                decode_tok_s=metrics_box.get("decode_tok_s"),
                wall_ms=wall_ms_val,
            )
        _finish_span(final_status, final_error, wall_ms_val)
    except asyncio.CancelledError:
        wall_ms_val = round((time.perf_counter() - metrics_box["started_perf"]) * 1000.0, 2)
        if not ephemeral:
            shutting_down = bool((_active_turns.get(tid) or {}).get("shutdown"))
            cancel_status = "interrupted" if shutting_down else "cancelled"
            cancel_err = "agent shutting down" if shutting_down else "cancelled by client"
            try:
                await asyncio.to_thread(
                    store.update_turn,
                    tid,
                    status=cancel_status,
                    steps=steps_box[0],
                    error=cancel_err,
                    finished=time.time(),
                    trace_id=eff_trace_id,
                    ttft_ms=metrics_box.get("ttft_ms"),
                    decode_tok_s=metrics_box.get("decode_tok_s"),
                    wall_ms=wall_ms_val,
                )
            except asyncio.CancelledError:
                store.update_turn(
                    tid,
                    status=cancel_status,
                    steps=steps_box[0],
                    error=cancel_err,
                    finished=time.time(),
                    trace_id=eff_trace_id,
                    ttft_ms=metrics_box.get("ttft_ms"),
                    decode_tok_s=metrics_box.get("decode_tok_s"),
                    wall_ms=wall_ms_val,
                )
            _finish_span(cancel_status, cancel_err, wall_ms_val)
        else:
            _finish_span("cancelled", "cancelled by client", wall_ms_val)
        try:
            await emit({"type": "cancelled", "turn_id": tid})
        except Exception:
            pass
        raise
    except Exception as exc:
        wall_ms_val = round((time.perf_counter() - metrics_box["started_perf"]) * 1000.0, 2)
        if not ephemeral:
            await asyncio.to_thread(
                store.update_turn,
                tid,
                status="failed",
                steps=steps_box[0],
                error=f"{type(exc).__name__}: {exc}",
                finished=time.time(),
                trace_id=eff_trace_id,
                ttft_ms=metrics_box.get("ttft_ms"),
                decode_tok_s=metrics_box.get("decode_tok_s"),
                wall_ms=wall_ms_val,
            )
        _finish_span("failed", f"{type(exc).__name__}: {exc}", wall_ms_val)
        raise
    finally:
        cancel_approvals_for_turn(tid)
        if self_registered:
            unregister_turn(tid)


async def _run_turn_inner(
    session_id: str,
    text: str,
    emit: Emit,
    *,
    worker_id: str,
    active_id: str,
    orchestrating: bool,
    eff_owner: str | None,
    tid: str,
    eff_cancel: asyncio.Event,
    steps_box: list[int],
    metrics_box: dict[str, Any] | None = None,
    history: list[dict] | None = None,
    user_content: str | list[dict[str, Any]] | None = None,
    user_extra: dict[str, Any] | None = None,
    project_id: str = "",
    tone: str = "",
    custom_tone: str = "",
    auto_compact: bool = True,
    thinking: bool | None = None,
    effort: str | None = None,
    traits: dict[str, str] | None = None,
    admin_user: str = "",
    about_user: str = "",
    memory_enabled: bool = True,
    auto_extract_memory: bool = True,
    temperature: float | None = None,
    top_p: float | None = None,
    max_steps_override: int | None = None,
    cache_prompt: bool = True,
    auto_compact_threshold: float | None = None,
    ctx_externalize_chars: int | None = None,
    permission_mode: str = "auto",
    disabled_tools: list[str] | None = None,
    ephemeral: bool = False,
) -> tuple[str, str]:
    try:
        base, model_name, token, protocol, api_ctx_max = endpoint_info(active_id)
    except RuntimeError as exc:
        await emit({"type": "error", "text": str(exc)})
        return "failed", str(exc)

    if protocol == "local":
        note = await _ensure_model_ready(model_name)
        if note:
            await emit({"type": "note", "text": note})
    skills_mod.ensure()
    tools.register_skills(skills_mod)
    if model_registry is not None:
        tools.register_models(model_registry)
    try:
        await init_mcp()
    except (OSError, mcp_mod.McpError) as exc:
        await emit({"type": "note", "text": f"MCP unavailable: {exc}"})

    eff_owner = eff_owner  # already normalized by caller
    allow_legacy = bool(eff_owner and admin_user and eff_owner == admin_user)
    sess_meta = (
        {}
        if ephemeral
        else (store.get_session(session_id, owner=eff_owner, allow_legacy=allow_legacy) or {})
    )
    eff_project_id = (project_id or sess_meta.get("project_id") or "").strip()
    eff_tone = (tone or sess_meta.get("tone") or "balanced").strip()
    project = store.get_project(eff_project_id, owner=eff_owner, allow_legacy=allow_legacy) if eff_project_id else None
    memories = (
        store.active_memories(eff_project_id, owner=eff_owner, allow_legacy=allow_legacy)
        if memory_enabled
        else []
    )
    if memories:
        await emit({
            "type": "memory_report",
            "count": len(memories),
            "items": [{"id": m["id"], "scope": m["scope"], "content": m["content"]} for m in memories],
        })

    if orchestrating:
        await emit({
            "type": "orchestrator",
            "orchestrator": active_id,
            "worker": worker_id,
            "status": "active",
        })

    prior_history = list(history) if history is not None else ([] if ephemeral else store.history(session_id))
    if not ephemeral:
        store.append(session_id, "user", text, user_extra)
        store.touch(session_id, text.strip().splitlines()[0][:90] if text.strip() else None)

    eff_proj_ctx: dict[str, Any] | None = dict(project) if project else None
    active_ws: Path | str = WORKSPACE
    if eff_proj_ctx and eff_proj_ctx.get("workspace_path"):
        active_ws = eff_proj_ctx["workspace_path"]
        if eff_proj_ctx.get("kind") != "remote":
            Path(str(active_ws)).expanduser().mkdir(parents=True, exist_ok=True)
    elif eff_owner and eff_owner != admin_user:
        u_ws = (WORKSPACE / "users" / eff_owner / "scratch").resolve()
        u_ws.mkdir(parents=True, exist_ok=True)
        eff_proj_ctx = {"kind": "local", "_user_root": str(u_ws)}
        active_ws = u_ws

    eff_key = (effort or "").strip().lower()
    effort_prof = EFFORT_PROFILES.get(eff_key)
    max_steps = (
        max(1, min(128, int(max_steps_override)))
        if max_steps_override is not None
        else (effort_prof["max_steps"] if effort_prof else MAX_STEPS)
    )
    desired_tok = effort_prof["max_tokens"] if effort_prof else MAX_TOKENS
    eff_perm = (permission_mode or "auto").strip().lower()
    disabled_set = {str(n).strip() for n in (disabled_tools or []) if str(n).strip()}
    eff_ext_chars = max(2048, int(ctx_externalize_chars)) if ctx_externalize_chars is not None else CTX_EXTERNALIZE_CHARS

    messages: list[dict] = [{
        "role": "system",
        "content": _system_prompt(
            project, memories, eff_tone, custom_tone,
            traits=traits, active_workspace=active_ws, about_user=about_user,
        ),
    }]
    if eff_perm == "safe_read":
        messages[0]["content"] += "\n\nSecurity policy: READ-ONLY mode is active. Do not attempt to write files or execute shell commands."
    elif eff_perm == "no_shell":
        messages[0]["content"] += "\n\nSecurity policy: NO-SHELL mode is active. File creation/edits are allowed, shell command execution is disabled."
    elif eff_perm == "ask":
        messages[0]["content"] += (
            "\n\nSecurity policy: INTERACTIVE APPROVAL (ask) mode is active. Read-only tools run immediately; "
            "write or dangerous tools pause for user confirmation and may be denied."
        )
    if orchestrating:
        messages[0]["content"] += (
            f"\n\nOrchestrator mode active ({active_id}). You can coordinate high-level planning and call "
            f"`delegate_to_local_agent` to run focused subtasks on local GPU 0 ({worker_id})."
        )
    messages.extend(prior_history)
    messages.append({"role": "user", "content": user_content if user_content is not None else text})

    schema = [
        item
        for item in tools.schemas()
        if not _is_tool_blocked(str((item.get("function") or {}).get("name") or ""), eff_perm, disabled_set)
    ]
    if orchestrating:
        schema.append(_DELEGATE_TOOL_SCHEMA)

    started = time.perf_counter()
    stateful = (history is None) and (not ephemeral)
    turn_tok = _TURN_OPTS.set({
        "thinking": thinking,
        "effort": eff_key or None,
        "protocol": protocol,
        "desired_max_tokens": desired_tok,
        "api_ctx_max": api_ctx_max,
        "temperature": temperature,
        "top_p": top_p,
        "cache_prompt": cache_prompt,
        "auto_compact_threshold": auto_compact_threshold,
        "auto_extract_memory": auto_extract_memory,
        "cancel_event": eff_cancel,
    })
    proj_tok = tools.set_project_context(eff_proj_ctx)
    ctx_tok = ctx_index_mod.set_ctx_scope(session_id=session_id, owner=eff_owner or "", allow_legacy=allow_legacy)
    try:
        for step in range(max_steps):
            if eff_cancel.is_set():
                raise asyncio.CancelledError()
            steps_box[0] = step + 1
            if not ephemeral:
                store.update_turn(tid, steps=steps_box[0])
            if auto_compact and protocol == "local":
                messages = await _auto_compress_if_needed(
                    session_id, messages, emit, model_name, base, token, eff_project_id, stateful,
                    owner=eff_owner or "", allow_legacy=allow_legacy,
                )
            budget, budget_error = _context_budget(
                active_id if api_ctx_max is not None else model_name,
                messages,
            )
            if budget_error:
                await emit({"type": "error", "text": budget_error})
                return "failed", budget_error
            await emit({"type": "status", "text": f"step {step + 1}: {model_name} thinking"})
            streamed_reasoning = [False]

            async def _on_reasoning_delta(chunk: str) -> None:
                if chunk:
                    streamed_reasoning[0] = True
                    await emit({"type": "reasoning_delta", "text": chunk})

            cur_opts = _TURN_OPTS.get()
            if isinstance(cur_opts, dict):
                cur_opts["_on_reasoning"] = _on_reasoning_delta
            try:
                content, reasoning, calls, usage = await _chat_stream(
                    messages, schema, base, model_name, token, max_tokens=budget
                )
            except (httpx.HTTPError, RuntimeError) as exc:
                err_msg = f"{model_name} did not answer: {exc}"
                await emit({"type": "error", "text": err_msg})
                return "failed", err_msg
            finally:
                if isinstance(cur_opts, dict):
                    cur_opts.pop("_on_reasoning", None)
            if metrics_box is not None:
                last_m = (_TURN_OPTS.get() or {}).get("_last_metrics") or {}
                if last_m.get("ttft_ms") is not None and metrics_box.get("ttft_ms") is None:
                    metrics_box["ttft_ms"] = last_m["ttft_ms"]
                if last_m.get("decode_tok_s") is not None:
                    metrics_box["decode_tok_s"] = last_m["decode_tok_s"]
                if usage:
                    metrics_box["usage"] = usage
            if reasoning:
                ev_r: dict[str, Any] = {"type": "reasoning", "text": reasoning[-4000:]}
                if streamed_reasoning[0]:
                    ev_r["streamed"] = True
                await emit(ev_r)
            if content:
                await emit({"type": "assistant", "text": content})
            if usage:
                await emit({"type": "usage", "text": json.dumps(usage, ensure_ascii=False)})

            if not calls:
                wall_s = round(time.perf_counter() - started, 2)
                comp = int((usage or {}).get("completion_tokens") or 0)
                tok_s = round(comp / max(wall_s, 0.01), 1) if comp > 0 else 0.0
                extra_done: dict[str, Any] = {"usage": usage}
                if orchestrating:
                    extra_done["orchestrator"] = active_id
                if not ephemeral:
                    store.append(session_id, "assistant", content, extra_done)
                await emit({
                    "type": "done", "text": content, "wall_s": wall_s,
                    "usage": usage, "tok_s": tok_s, "turn_id": tid,
                    **({"orchestrator": active_id} if orchestrating else {}),
                })
                return "completed", ""

            assistant_msg = {"role": "assistant", "content": content, "tool_calls": calls}
            messages.append(assistant_msg)
            if not ephemeral:
                store.append(session_id, "assistant", content, {"tool_calls": calls, "usage": usage})

            responded_idx = -1
            try:
                for idx, call in enumerate(calls):
                    if eff_cancel.is_set():
                        raise asyncio.CancelledError()
                    name = (call.get("function") or {}).get("name", "")
                    raw_args = (call.get("function") or {}).get("arguments") or "{}"
                    try:
                        args = json.loads(raw_args) if raw_args.strip() else {}
                        if not isinstance(args, dict):
                            raise ValueError("arguments are not an object")
                    except ValueError as exc:
                        args = {}
                        result = {"ok": False, "error": f"bad tool JSON: {exc}: {raw_args[:200]}"}
                    else:
                        await emit({"type": "tool", "name": name, "args": args})
                        blocked_reason = _is_tool_blocked(name, eff_perm, disabled_set)
                        if blocked_reason:
                            result = {"ok": False, "error": blocked_reason}
                        else:
                            approved = True
                            deny_error = ""
                            if eff_perm == "ask":
                                risk = classify_tool_risk(name, args)
                                if risk in ("write", "dangerous"):
                                    approved, deny_error = await request_tool_approval(
                                        emit,
                                        turn_id=tid,
                                        session_id=session_id,
                                        owner=eff_owner or "",
                                        tool_name=name,
                                        args=args,
                                        risk=risk,
                                        cancel_event=eff_cancel,
                                    )
                            if not approved:
                                result = {"ok": False, "error": deny_error}
                            else:
                                cur_task = asyncio.current_task()
                                if eff_cancel.is_set() or (cur_task is not None and cur_task.cancelling() > 0):
                                    raise asyncio.CancelledError()
                                if name == "delegate_to_local_agent" and orchestrating:
                                    w_base, w_name, w_tok, w_proto, _ = endpoint_info(worker_id)
                                    sub_task = str(args.get("task") or "")
                                    sub_ctx = str(args.get("context") or "")
                                    sub_msgs = [
                                        {"role": "system", "content": f"You are local GPU worker {w_name} helping orchestrator {active_id}. Active workspace: {active_ws}."},
                                        {"role": "user", "content": f"{sub_task}\n\n{sub_ctx}".strip()},
                                    ]
                                    w_tok_guard = _TURN_OPTS.set({
                                        "thinking": False,
                                        "effort": "medium",
                                        "protocol": w_proto,
                                        "cancel_event": eff_cancel,
                                    })
                                    try:
                                        w_content, _, _, w_usage = await _chat_stream(
                                            sub_msgs, [], w_base, w_name, w_tok, max_tokens=2048
                                        )
                                        result = {"ok": True, "worker": worker_id, "content": w_content, "usage": w_usage}
                                    except (httpx.HTTPError, RuntimeError) as exc:
                                        result = {"ok": False, "worker": worker_id, "error": str(exc)}
                                    finally:
                                        _TURN_OPTS.reset(w_tok_guard)
                                else:
                                    result = await asyncio.to_thread(tools.call, name, args)
                    result = json_safe(result)
                    await emit({"type": "tool_result", "name": name, "result": result})
                    full_payload = json.dumps(result, ensure_ascii=False)
                    if (not ephemeral) and len(full_payload) >= CTX_INDEX_MIN_CHARS and name not in ("ctx_search", "ctx_index", "ctx_stats"):
                        if len(full_payload) > eff_ext_chars:
                            idx_info = ctx_index_mod.index_text(
                                full_payload,
                                label=f"tool:{name}",
                                session_id=session_id,
                                owner=eff_owner or "",
                                context_bytes=12200,
                            )
                            payload = (
                                full_payload[:10000]
                                + f"\n\n[Context Vault FTS5: full output ({len(full_payload)} chars, {idx_info['chunks']} chunks) "
                                f"indexed losslessly as source_id='{idx_info['source_id']}'. "
                                f"Call ctx_search(query='...', source_id='{idx_info['source_id']}') to inspect omitted middle.]\n\n"
                                + full_payload[-2000:]
                            )
                        else:
                            ctx_index_mod.index_text(
                                full_payload,
                                label=f"tool:{name}",
                                session_id=session_id,
                                owner=eff_owner or "",
                                context_bytes=len(full_payload.encode("utf-8", errors="replace")),
                            )
                            payload = full_payload
                    else:
                        payload = full_payload[:24000]
                    messages.append({"role": "tool", "tool_call_id": call.get("id", ""),
                                     "name": name, "content": payload})
                    if not ephemeral:
                        store.append(session_id, "tool", payload,
                                     {"tool_call_id": call.get("id", ""), "name": name})
                    responded_idx = idx
            except asyncio.CancelledError:
                synth_payload = json.dumps({"ok": False, "error": "cancelled before completion"}, ensure_ascii=False)
                for rem in calls[responded_idx + 1:]:
                    rem_id = rem.get("id", "")
                    rem_name = (rem.get("function") or {}).get("name", "")
                    messages.append({"role": "tool", "tool_call_id": rem_id,
                                     "name": rem_name, "content": synth_payload})
                    if not ephemeral:
                        store.append(session_id, "tool", synth_payload,
                                     {"tool_call_id": rem_id, "name": rem_name})
                raise

        limit_err = f"step limit {max_steps} reached - work is unfinished"
        await emit({"type": "error", "text": limit_err})
        return "failed", limit_err
    finally:
        ctx_index_mod.reset_ctx_scope(ctx_tok)
        tools.reset_project_context(proj_tok)
        _TURN_OPTS.reset(turn_tok)
