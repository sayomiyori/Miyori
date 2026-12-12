"""Agent loop: a local model, a tool belt, and a streaming event feed.

The loop is deliberately small: one model round, execute the requested tools,
append the results, repeat until the model stops asking for tools or the step
budget runs out. Everything the UI shows is an event dict, so a new frontend
only has to consume the same stream.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable

import httpx

from . import mcp as mcp_mod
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
_mcp_ready = False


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


def endpoint(model: str | None) -> tuple[str, str, str]:
    """(base_url, model_name, token) for one turn. The catalog wins over env."""
    name = (model or "").strip() or default_model()
    if model_registry is None:
        return MODEL_BASE, name, ""
    try:
        return model_registry.base_for(name), name, model_registry.token_for(name)
    except model_registry.RegistryError:
        return MODEL_BASE, name, ""


def _system_prompt() -> str:
    parts = [
        "You are an engineering agent running on a self-hosted server.",
        f"Working directory: {WORKSPACE}. You have full access to this machine "
        "through shell, file tools, the web and MCP servers. Commands run on the server.",
        "Work iteratively: look around first (list_dir, read_file, shell), then edit files, "
        "then verify the result with a command. Never invent file contents - read them.",
        "Never finish without verifying: run the build, the tests or the service.",
        f"Today is {datetime.now().strftime('%Y-%m-%d')}.",
    ]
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


async def init_mcp() -> dict[str, Any]:
    """Start stdio MCP servers once, expose their tools as mcp__<server>__<tool>."""
    global _mcp_ready
    if _mcp_ready:
        names = sorted(n for n in tools.REGISTRY if n.startswith("mcp__"))
        return {"servers": [s.name for s in _mcp_servers], "tools": len(names), "errors": []}
    _mcp_ready = True
    servers = mcp_mod.load_servers(MCP_CONFIG)
    registered: dict[str, Callable[..., dict]] = {}
    errors: list[str] = []
    for srv in servers:
        try:
            listed = await asyncio.to_thread(srv.initialize)
        except (mcp_mod.McpError, OSError) as exc:
            errors.append(f"{srv.name}: {exc}")
            continue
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
        _mcp_servers.append(srv)
    tools.register_mcp(registered)
    return {"servers": [s.name for s in _mcp_servers], "tools": len(registered), "errors": errors}


def shutdown_mcp() -> None:
    for srv in _mcp_servers:
        srv.stop()


def _chat_template_kwargs() -> dict[str, Any]:
    """Default Qwen contract disables inline thinking in fast agent turns."""
    raw = os.environ.get("MIYORI_CHAT_TEMPLATE_KWARGS")
    if raw is None:
        return {"enable_thinking": False}
    raw = raw.strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        return {"enable_thinking": False}
    return parsed if isinstance(parsed, dict) else {"enable_thinking": False}


async def _chat_stream(messages: list[dict], schema: list[dict],
                       base: str, name: str, token: str = "",
                       max_tokens: int | None = None) -> tuple[str, str, list[dict], dict]:
    """One model round. Returns (content, reasoning, tool_calls, usage)."""
    body: dict[str, Any] = {
        "model": name,
        "messages": messages,
        "stream": True,
        "temperature": TEMPERATURE,
        "top_p": 0.95,
        "max_tokens": MAX_TOKENS if max_tokens is None else int(max_tokens),
        "cache_prompt": True,
    }
    ct_kwargs = _chat_template_kwargs()
    if ct_kwargs:
        body["chat_template_kwargs"] = ct_kwargs
    if schema:
        body["tools"] = schema
        body["tool_choice"] = "auto"
    content: list[str] = []
    reasoning: list[str] = []
    calls: list[dict] = []
    usage: dict[str, Any] = {}
    async with httpx.AsyncClient(timeout=httpx.Timeout(20, read=900)) as cli:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        async with cli.stream("POST", f"{base}/v1/chat/completions", json=body,
                              headers=headers) as resp:
            if resp.status_code != 200:
                raw = (await resp.aread())[:400].decode("utf-8", "replace")
                raise RuntimeError(f"model HTTP {resp.status_code}: {raw}")
            async for line in resp.aiter_lines():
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
                    if think:
                        reasoning.append(think)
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
    return "".join(content), "".join(reasoning), calls, usage


AUTO_START = os.environ.get("MIYORI_AUTO_START", "1") not in ("0", "false", "no")

# Rough prompt size estimate: characters per token. Deliberately pessimistic so
# the platform policy trips before the engine rejects the request.
CHARS_PER_TOKEN = float(os.environ.get("MIYORI_CHARS_PER_TOKEN", "3.5"))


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


def _context_budget(model: str, messages: list[dict]) -> tuple[int, str | None]:
    """Return (max_tokens_we_may_ask_for, error). Enforces the 512K platform policy.

    The model profile may declare a larger ceiling; the platform default applies
    when it does not. Requests that cannot fit must fail loudly - silently
    truncating the prompt turns a config error into a wrong answer.
    """
    if model_registry is None:
        return MAX_TOKENS, None
    try:
        limits = model_registry.context_limits(model)
    except model_registry.RegistryError:
        return MAX_TOKENS, None
    prompt = estimate_tokens(messages)
    available = int(limits["max"]) - prompt
    if available < 256:
        return 0, (f"context_exceeds_model_limit: prompt about {prompt} tokens, "
                   f"model {model} allows {limits['max']}")
    return max(1, min(MAX_TOKENS, available)), None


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


async def run_turn(session_id: str, text: str, emit: Emit, model: str | None = None,
                   history: list[dict] | None = None,
                   user_content: str | list[dict[str, Any]] | None = None) -> None:
    base, model_name, token = endpoint(model)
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

    prior_history = history if history is not None else store.history(session_id)
    store.append(session_id, "user", text)
    store.touch(session_id, text.strip().splitlines()[0][:90] if text.strip() else None)

    messages: list[dict] = [{"role": "system", "content": _system_prompt()}]
    messages.extend(prior_history)
    messages.append({"role": "user", "content": user_content if user_content is not None else text})

    schema = tools.schemas()
    started = time.perf_counter()
    for step in range(MAX_STEPS):
        budget, budget_error = _context_budget(model_name, messages)
        if budget_error:
            await emit({"type": "error", "text": budget_error})
            return
        await emit({"type": "status", "text": f"step {step + 1}: {model_name} thinking"})
        try:
            content, reasoning, calls, usage = await _chat_stream(
                messages, schema, base, model_name, token, max_tokens=budget
            )
        except (httpx.HTTPError, RuntimeError) as exc:
            await emit({"type": "error", "text": f"{model_name} did not answer: {exc}"})
            return
        if reasoning:
            await emit({"type": "reasoning", "text": reasoning[-4000:]})
        if content:
            await emit({"type": "assistant", "text": content})
        if usage:
            await emit({"type": "usage", "text": json.dumps(usage, ensure_ascii=False)})

        if not calls:
            store.append(session_id, "assistant", content, {"usage": usage})
            await emit({"type": "done", "text": content,
                        "wall_s": round(time.perf_counter() - started, 2)})
            return

        assistant_msg = {"role": "assistant", "content": content, "tool_calls": calls}
        messages.append(assistant_msg)
        store.append(session_id, "assistant", content, {"tool_calls": calls, "usage": usage})

        for call in calls:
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
                result = await asyncio.to_thread(tools.call, name, args)
            result = json_safe(result)
            await emit({"type": "tool_result", "name": name, "result": result})
            payload = json.dumps(result, ensure_ascii=False)[:24000]
            messages.append({"role": "tool", "tool_call_id": call.get("id", ""),
                             "name": name, "content": payload})
            store.append(session_id, "tool", payload,
                         {"tool_call_id": call.get("id", ""), "name": name})

    await emit({"type": "error", "text": f"step limit {MAX_STEPS} reached - work is unfinished"})
