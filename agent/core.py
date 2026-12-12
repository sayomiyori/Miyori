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
import re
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


TONE_PRESETS: dict[str, str] = {
    "balanced": "",
    "concise": "Response style: be direct, compact, and bullet-first. Skip filler and long preambles.",
    "technical": "Response style: engineering precision, exact commands, file paths, edge cases, and verification steps.",
    "business_1c": "Response style: formal corporate clarity tailored for 1C:Enterprise, accounting workflows, and auditability.",
    "creative": "Response style: vivid, structured, and visually expressive for copy, prompts, and media briefs.",
}


def _system_prompt(project: dict[str, Any] | None = None,
                   memories: list[dict[str, Any]] | None = None,
                   tone: str = "balanced",
                   custom_tone: str = "") -> str:
    parts = [
        "You are an engineering agent running on a self-hosted server.",
        f"Working directory: {WORKSPACE}. You have full access to this machine "
        "through shell, file tools, the web and MCP servers. Commands run on the server.",
        "Work iteratively: look around first (list_dir, read_file, shell), then edit files, "
        "then verify the result with a command. Never invent file contents - read them.",
        "Never finish without verifying: run the build, the tests or the service.",
        f"Today is {datetime.now().strftime('%Y-%m-%d')}.",
    ]
    eff_tone = (tone or (project.get("tone") if project else "") or "balanced").strip().lower()
    tone_note = TONE_PRESETS.get(eff_tone, "")
    if custom_tone and custom_tone.strip():
        tone_note = (tone_note + "\n" if tone_note else "") + "Custom style: " + custom_tone.strip()[:600]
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
        "stream_options": {"include_usage": True},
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
AUTO_COMPACT_ENABLED = os.environ.get("MIYORI_AUTO_COMPACT", "1") not in ("0", "false", "no")
AUTO_COMPACT_THRESHOLD = min(0.95, max(0.5, float(os.environ.get("MIYORI_AUTO_COMPACT_THRESHOLD", "0.85"))))
AUTO_COMPACT_KEEP_TAIL = max(2, int(os.environ.get("MIYORI_AUTO_COMPACT_KEEP_TAIL", "6")))
MASK_TOOL_MIN_CHARS = max(200, int(os.environ.get("MIYORI_MASK_TOOL_MIN_CHARS", "1200")))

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
    saved_mems = [m for f in candidates if (m := store.add_memory_if_new(f, scope=scope)) is not None]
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
                                    project_id: str, stateful: bool) -> list[dict]:
    """Two-tier non-silent auto-compression above threshold; never alters index-0 system prompt."""
    if not AUTO_COMPACT_ENABLED or model_registry is None or len(messages) < 3:
        return messages
    try:
        max_ctx = int(model_registry.context_limits(model_name)["max"])
    except model_registry.RegistryError:
        return messages
    before_tokens = estimate_tokens(messages)
    trigger = int(max_ctx * AUTO_COMPACT_THRESHOLD)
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
    if stateful:
        for fact in candidates:
            m = store.add_memory_if_new(fact, scope=scope)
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


async def run_turn(session_id: str, text: str, emit: Emit, model: str | None = None,
                   history: list[dict] | None = None,
                   user_content: str | list[dict[str, Any]] | None = None,
                   user_extra: dict[str, Any] | None = None,
                   project_id: str = "",
                   tone: str = "",
                   custom_tone: str = "",
                   auto_compact: bool = True) -> None:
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

    sess_meta = store.get_session(session_id) or {}
    eff_project_id = (project_id or sess_meta.get("project_id") or "").strip()
    eff_tone = (tone or sess_meta.get("tone") or "balanced").strip()
    project = store.get_project(eff_project_id) if eff_project_id else None
    memories = store.active_memories(eff_project_id)
    if memories:
        await emit({
            "type": "memory_report",
            "count": len(memories),
            "items": [{"id": m["id"], "scope": m["scope"], "content": m["content"]} for m in memories],
        })

    prior_history = history if history is not None else store.history(session_id)
    store.append(session_id, "user", text, user_extra)
    store.touch(session_id, text.strip().splitlines()[0][:90] if text.strip() else None)

    messages: list[dict] = [{"role": "system", "content": _system_prompt(project, memories, eff_tone, custom_tone)}]
    messages.extend(prior_history)
    messages.append({"role": "user", "content": user_content if user_content is not None else text})

    schema = tools.schemas()
    started = time.perf_counter()
    stateful = history is None
    for step in range(MAX_STEPS):
        if auto_compact:
            messages = await _auto_compress_if_needed(
                session_id, messages, emit, model_name, base, token, eff_project_id, stateful
            )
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
            wall_s = round(time.perf_counter() - started, 2)
            comp = int((usage or {}).get("completion_tokens") or 0)
            tok_s = round(comp / max(wall_s, 0.01), 1) if comp > 0 else 0.0
            store.append(session_id, "assistant", content, {"usage": usage})
            await emit({"type": "done", "text": content, "wall_s": wall_s, "usage": usage, "tok_s": tok_s})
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
