"""External LLM API providers and Orchestrator model routing.

Secrets are stored only in an untracked file (`MIYORI_PROVIDERS_FILE` or
`config/miyori/providers.json`, mode 0600 on POSIX) and masked in every read API.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Awaitable, Callable
import weakref

import httpx

from . import security

_ORIG_ASYNC_CLIENT = httpx.AsyncClient
_HTTP_CLIENTS: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, dict[tuple[bool, str], httpx.AsyncClient]
] = weakref.WeakKeyDictionary()


@contextlib.asynccontextmanager
async def _http_client(base: str, kind: str = "stream"):
    trust_env = not _is_local_url(base)
    timeout: float | httpx.Timeout = 20.0 if kind == "probe" else httpx.Timeout(20, read=600)
    if httpx.AsyncClient is not _ORIG_ASYNC_CLIENT:
        async with httpx.AsyncClient(timeout=timeout, trust_env=trust_env) as cli:
            yield cli
        return
    loop = asyncio.get_running_loop()
    pool = _HTTP_CLIENTS.get(loop)
    if pool is None:
        pool = {}
        _HTTP_CLIENTS[loop] = pool
    key = (trust_env, kind)
    cli = pool.get(key)
    if cli is None or cli.is_closed:
        cli = _ORIG_ASYNC_CLIENT(
            timeout=timeout,
            trust_env=trust_env,
            cookies=security.noop_cookie_jar(),
            limits=httpx.Limits(max_connections=32, max_keepalive_connections=16),
        )
        pool[key] = cli
    yield cli


async def shutdown_http_clients() -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    pool = _HTTP_CLIENTS.pop(loop, None)
    if not pool:
        return
    for cli in list(pool.values()):
        with contextlib.suppress(Exception):
            await cli.aclose()

ROOT = Path(os.environ.get("MIYORI_ROOT", Path.home() / "miyori"))

PROVIDER_PRESETS: dict[str, dict[str, Any]] = {
    "opencode": {
        "label": "OpenCode Zen",
        "base": "https://opencode.ai/zen/v1",
        "protocol": "openai",
        "models": ["claude-sonnet-4-6", "gpt-5.4", "gemini-2.5-pro", "deepseek-v4-flash-free"],
        "context_max": 200000,
    },
    "opencode-go": {
        "label": "OpenCode Go",
        "base": "https://opencode.ai/zen/go/v1",
        "protocol": "openai",
        "models": ["deepseek-v4.1-flash", "glm-5.3-flash", "glm-5.4", "deepseek-v4-pro", "glm-5.3"],
        "context_max": 1000000,
    },
    "openai": {
        "label": "OpenAI",
        "base": "https://api.openai.com/v1",
        "protocol": "openai",
        "models": ["gpt-5.4", "gpt-5.4-mini", "o3"],
        "context_max": 272000,
    },
    "anthropic": {
        "label": "Anthropic Claude",
        "base": "https://api.anthropic.com/v1",
        "protocol": "anthropic",
        "models": ["claude-opus-4-6", "claude-sonnet-4-6", "claude-haiku-4-5"],
        "context_max": 200000,
    },
    "gemini": {
        "label": "Google Gemini",
        "base": "https://generativelanguage.googleapis.com/v1beta/openai",
        "protocol": "openai",
        "models": ["gemini-2.5-pro", "gemini-2.5-flash"],
        "context_max": 1000000,
    },
    "openrouter": {
        "label": "OpenRouter",
        "base": "https://openrouter.ai/api/v1",
        "protocol": "openai",
        "models": ["anthropic/claude-sonnet-4.6", "openai/gpt-5.4", "deepseek/deepseek-r1"],
        "context_max": 200000,
    },
    "deepseek": {
        "label": "DeepSeek",
        "base": "https://api.deepseek.com/v1",
        "protocol": "openai",
        "models": ["deepseek-chat", "deepseek-reasoner"],
        "context_max": 128000,
    },
    "groq": {
        "label": "Groq",
        "base": "https://api.groq.com/openai/v1",
        "protocol": "openai",
        "models": ["llama-3.3-70b-versatile", "qwen-qwq-32b"],
        "context_max": 131072,
    },
    "xai": {
        "label": "xAI Grok",
        "base": "https://api.x.ai/v1",
        "protocol": "openai",
        "models": ["grok-3", "grok-3-mini"],
        "context_max": 131072,
    },
    "mistral": {
        "label": "Mistral AI",
        "base": "https://api.mistral.ai/v1",
        "protocol": "openai",
        "models": ["mistral-large-latest", "codestral-latest"],
        "context_max": 131072,
    },
    "together": {
        "label": "Together AI",
        "base": "https://api.together.xyz/v1",
        "protocol": "openai",
        "models": ["Qwen/Qwen3-235B-A22B-Instruct-FP8", "deepseek-ai/DeepSeek-R1"],
        "context_max": 131072,
    },
    "fireworks": {
        "label": "Fireworks AI",
        "base": "https://api.fireworks.ai/inference/v1",
        "protocol": "openai",
        "models": ["accounts/fireworks/models/deepseek-v3p1", "accounts/fireworks/models/qwen3-235b-a22b"],
        "context_max": 131072,
    },
    "perplexity": {
        "label": "Perplexity",
        "base": "https://api.perplexity.ai",
        "protocol": "openai",
        "models": ["sonar-pro", "sonar-reasoning-pro"],
        "context_max": 128000,
    },
    "qwen": {
        "label": "Alibaba Qwen (DashScope)",
        "base": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
        "protocol": "openai",
        "models": ["qwen-max", "qwen-plus", "qwen3-coder-plus"],
        "context_max": 131072,
    },
    "zhipu": {
        "label": "Zhipu GLM",
        "base": "https://open.bigmodel.cn/api/paas/v4",
        "protocol": "openai",
        "models": ["glm-4.5", "glm-4-plus"],
        "context_max": 128000,
    },
    "ollama": {
        "label": "Ollama (Local/LAN)",
        "base": "http://127.0.0.1:11434/v1",
        "protocol": "openai",
        "models": ["qwen3:32b"],
        "context_max": 131072,
    },
    "custom": {
        "label": "Custom OpenAI-Compatible",
        "base": "",
        "protocol": "openai",
        "models": [],
        "context_max": 524288,
    },
}

_VALID_PID = re.compile(r"^[A-Za-z0-9_-]{1,48}$")
_STATE_LOCK = threading.RLock()


def _providers_file() -> Path:
    env = (os.environ.get("MIYORI_PROVIDERS_FILE") or "").strip()
    if env:
        return Path(env).expanduser()
    root = Path(os.environ.get("MIYORI_ROOT", str(ROOT)))
    return root / "config" / "miyori" / "providers.json"


def _read_state():
    with _STATE_LOCK:
        path = _providers_file()
        empty = {"providers": {}, "orchestrator_model": "", "orchestrator_enabled": False, "review_model": ""}
        if not path.is_file():
            return empty
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return empty
        if not isinstance(raw, dict):
            return empty
        provs = raw.get("providers")
        return {
            "providers": provs if isinstance(provs, dict) else {},
            "orchestrator_model": str(raw.get("orchestrator_model") or ""),
            "orchestrator_enabled": bool(raw.get("orchestrator_enabled")),
            "review_model": str(raw.get("review_model") or ""),
        }


def _write_state(data: dict[str, Any]):
    with _STATE_LOCK:
        path = _providers_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        try:
            if os.name != "nt":
                flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
                fd = os.open(tmp, flags, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(payload)
                with contextlib.suppress(OSError):
                    os.chmod(tmp, 0o600)
            else:
                tmp.write_text(payload, encoding="utf-8")
            os.replace(tmp, path)
        finally:
            with contextlib.suppress(OSError):
                tmp.unlink()


def mask_key(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    if len(s) < 8:
        return "****"
    return f"{s[:3]}...{s[-4:]}"


def _public_entry(pid: str, item: dict[str, Any]) -> dict[str, Any]:
    key = str(item.get("api_key") or "")
    return {
        "id": pid,
        "kind": str(item.get("kind") or "custom"),
        "label": str(item.get("label") or pid),
        "base": str(item.get("base") or ""),
        "protocol": str(item.get("protocol") or "openai"),
        "models": [str(m) for m in (item.get("models") or []) if str(m).strip()],
        "enabled": bool(item.get("enabled", True)),
        "context_max": int(item.get("context_max") or 524288),
        "has_key": bool(key),
        "masked_key": mask_key(key),
    }


def list_providers_public() -> dict[str, Any]:
    st = _read_state()
    items = [_public_entry(pid, entry) for pid, entry in st["providers"].items() if isinstance(entry, dict)]
    return {
        "providers": items,
        "orchestrator_model": st["orchestrator_model"],
        "orchestrator_enabled": st["orchestrator_enabled"],
        "review_model": st["review_model"],
        "presets": PROVIDER_PRESETS,
    }


def _slug_id(kind: str, label: str, existing: dict[str, Any]) -> str:
    base = re.sub(r"[^a-zA-Z0-9_-]+", "-", (kind or label or "provider").strip().lower()).strip("-")[:32] or "provider"
    if base not in existing:
        return base
    for i in range(2, 100):
        cand = f"{base}-{i}"
        if cand not in existing:
            return cand
    return f"{base}-{os.urandom(2).hex()}"


def upsert_provider(spec: dict[str, Any]) -> dict[str, Any]:
    with _STATE_LOCK:
        st = _read_state()
        kind = str(spec.get("kind") or "custom").strip().lower()
        preset = PROVIDER_PRESETS.get(kind, PROVIDER_PRESETS["custom"])
        raw_id = str(spec.get("id") or "").strip()
        pid = raw_id or _slug_id(kind, str(spec.get("label") or ""), st["providers"])
        if not _VALID_PID.fullmatch(pid):
            raise ValueError("provider id: 1-48 chars [A-Za-z0-9_-]")

        prev = st["providers"].get(pid) if isinstance(st["providers"].get(pid), dict) else {}
        base = security.validate_provider_base_url(
            str(spec.get("base") if spec.get("base") is not None else (prev.get("base") or preset["base"]))
        )

        protocol = str(spec.get("protocol") or prev.get("protocol") or preset["protocol"]).strip().lower()
        if protocol not in ("openai", "anthropic"):
            raise ValueError("protocol must be openai or anthropic")

        label = str(spec.get("label") or prev.get("label") or preset["label"]).strip()[:80] or pid
        raw_models = spec.get("models")
        if isinstance(raw_models, str):
            models = [m.strip() for m in raw_models.replace("\n", ",").split(",") if m.strip()]
        elif isinstance(raw_models, list):
            models = [str(m).strip() for m in raw_models if str(m).strip()]
        else:
            models = list(prev.get("models") or preset["models"])

        api_key = prev.get("api_key", "")
        if spec.get("clear_key"):
            api_key = ""
        elif spec.get("api_key") is not None and str(spec.get("api_key")).strip():
            api_key = str(spec.get("api_key")).strip()

        default_ctx = 200000 if protocol == "anthropic" else int(preset.get("context_max") or 524288)
        context_max = max(4096, int(spec.get("context_max") or prev.get("context_max") or default_ctx))
        enabled = bool(spec.get("enabled", prev.get("enabled", True)))

        st["providers"][pid] = {
            "kind": kind,
            "label": label,
            "base": base,
            "protocol": protocol,
            "api_key": api_key,
            "models": models,
            "enabled": enabled,
            "context_max": context_max,
        }
        _write_state(st)
        return _public_entry(pid, st["providers"][pid])


def delete_provider(provider_id: str) -> bool:
    with _STATE_LOCK:
        st = _read_state()
        if provider_id not in st["providers"]:
            return False
        st["providers"].pop(provider_id)
        prefixes = (f"api:{provider_id}/", f"api:{provider_id}:")
        if st["orchestrator_model"].startswith(prefixes):
            st["orchestrator_model"] = ""
            st["orchestrator_enabled"] = False
        if st["review_model"].startswith(prefixes):
            st["review_model"] = ""
        _write_state(st)
        return True


def set_orchestrator(model: str, enabled: bool) -> dict[str, Any]:
    with _STATE_LOCK:
        st = _read_state()
        clean_model = (model or "").strip()
        if clean_model.startswith("api:"):
            resolve_model(clean_model)
        st["orchestrator_model"] = clean_model
        st["orchestrator_enabled"] = bool(enabled and clean_model)
        _write_state(st)
        return {"model": st["orchestrator_model"], "enabled": st["orchestrator_enabled"]}


def get_orchestrator() -> dict[str, Any]:
    st = _read_state()
    return {"model": st["orchestrator_model"], "enabled": bool(st["orchestrator_enabled"] and st["orchestrator_model"])}


def set_review_model(model: str) -> dict[str, Any]:
    with _STATE_LOCK:
        st = _read_state()
        clean_model = (model or "").strip()
        if clean_model.startswith("api:"):
            resolve_model(clean_model)
        st["review_model"] = clean_model
        _write_state(st)
        return {"model": st["review_model"]}


def get_review_model() -> str:
    return str(_read_state().get("review_model") or "").strip()


def resolve_model(model_id: str) -> dict[str, Any] | None:
    if not model_id or not model_id.startswith("api:"):
        return None
    rest = model_id[4:]
    sep_char = "/" if "/" in rest else (":" if ":" in rest else "")
    pid, sep, remote = rest.partition(sep_char) if sep_char else (rest, "", "")
    if not sep or not pid or not remote:
        raise RuntimeError(f"invalid API model id: {model_id}")
    st = _read_state()
    prov = st["providers"].get(pid)
    if not isinstance(prov, dict):
        raise RuntimeError(f"API provider '{pid}' is not configured")
    if not prov.get("enabled", True):
        raise RuntimeError(f"API provider '{pid}' is disabled")
    return {
        "provider_id": pid,
        "label": str(prov.get("label") or pid),
        "protocol": str(prov.get("protocol") or "openai"),
        "base": str(prov.get("base") or "").rstrip("/"),
        "api_key": str(prov.get("api_key") or ""),
        "remote_model": remote,
        "context_max": int(prov.get("context_max") or 524288),
        "enabled": True,
    }


_is_local_url = security.is_local_url


try:
    from models.registry import _ALWAYS_THINKING_RE, _NO_THINKING_RE
except ImportError:
    _ALWAYS_THINKING_RE = re.compile(
        r"(muse-glimmer|nemochonk|gemini-2\.5-pro|\bo1\b|\bo3\b|\bo4(?:-mini)?\b|deepseek-r1|reasoner|\bqwq\b|\br1\b|-thinking\b)",
        re.IGNORECASE,
    )
    _NO_THINKING_RE = re.compile(
        r"(gpt-4o|gpt-4\.1|gpt-4-turbo|gpt-3\.5|codestral|whisper|tts-|embedding)",
        re.IGNORECASE,
    )

_OPENAI_REASONING_RE = re.compile(r"(?:^|/)(?:o1|o3|o4|gpt-5)(?:[-.]|$)", re.IGNORECASE)


def is_openai_reasoning_model(model_name: str) -> bool:
    """True for OpenAI reasoning/GPT-5 models requiring max_completion_tokens."""
    return bool(_OPENAI_REASONING_RE.search(str(model_name or "").strip()))


def infer_thinking_mode(model_id: str, protocol: str = "openai") -> str:
    """Return 'always', 'none', or 'toggle' for an external/API model id."""
    _ = protocol
    raw = str(model_id or "").strip()
    if raw.startswith("api:"):
        rest = raw[4:]
        if "/" in rest:
            raw = rest.split("/", 1)[1]
        elif ":" in rest:
            raw = rest.split(":", 1)[1]
    if _ALWAYS_THINKING_RE.search(raw):
        return "always"
    if _NO_THINKING_RE.search(raw):
        return "none"
    return "toggle"


def as_model_cards() -> list[dict[str, Any]]:
    st = _read_state()
    orch = st["orchestrator_model"] if st["orchestrator_enabled"] else ""
    rev = st["review_model"]
    cards: list[dict[str, Any]] = []
    for pid, prov in st["providers"].items():
        if not isinstance(prov, dict) or not prov.get("enabled", True):
            continue
        ctx = int(prov.get("context_max") or 524288)
        online = bool(prov.get("api_key") or _is_local_url(str(prov.get("base") or "")))
        for remote in prov.get("models") or []:
            rname = str(remote).strip()
            if not rname:
                continue
            mid = f"api:{pid}/{rname}"
            roles = [r for r, flag in (("orchestrator", orch == mid), ("review", rev == mid)) if flag]
            cards.append({
                "id": mid,
                "label": f"{prov.get('label', pid)} · {rname}",
                "backend": f"api:{prov.get('protocol', 'openai')}",
                "gpus": [],
                "port": None,
                "online": online,
                "running": online,
                "vram_mib": None,
                "n_ctx": ctx,
                "context": {"default": min(ctx, 524288), "max": ctx},
                "roles": roles,
                "group": f"api:{pid}",
                "group_label": str(prov.get("label") or pid),
                "thinking_mode": infer_thinking_mode(rname, str(prov.get("protocol") or "openai")),
                "note": f"API · {prov.get('base', '')}",
            })
    return cards


def openai_chat_url(base: str) -> str:
    b = base.rstrip("/")
    if "perplexity.ai" in b.lower() and not b.endswith("/v1"):
        return f"{b}/chat/completions"
    if b.endswith(("/v1", "/v4", "/openai", "/compatible-mode/v1")):
        return f"{b}/chat/completions"
    return f"{b}/v1/chat/completions"


def openai_models_urls(base: str) -> list[str]:
    b = base.rstrip("/")
    if b.endswith(("/v1", "/v4", "/openai", "/compatible-mode/v1")):
        return [f"{b}/models"]
    return [f"{b}/models", f"{b}/v1/models"]


def extra_request_headers(url: str, session_id: str = "") -> dict[str, str]:
    """Return provider-specific extra HTTP headers (e.g. OpenCode Go session routing)."""
    if "opencode.ai/zen/go" in (url or "").lower():
        sid = (session_id or "").strip()[:128] or "miyori-session"
        return {"x-opencode-session": sid}
    return {}


async def test_provider_connection(provider_id: str) -> dict[str, Any]:
    with _STATE_LOCK:
        st = _read_state()
        prov = st["providers"].get(provider_id)
        if not isinstance(prov, dict):
            raise RuntimeError(f"provider not found: {provider_id}")
        raw_base = str(prov.get("base") or "")
        protocol = str(prov.get("protocol") or "openai")
        api_key = str(prov.get("api_key") or "")
        initial_models = list(prov.get("models") or [])
    base = await asyncio.to_thread(security.validate_provider_base_url, raw_base)

    def _persist_models(discovered: list[str]) -> list[str]:
        if not discovered:
            return initial_models
        trimmed = discovered[:50]
        with _STATE_LOCK:
            fresh_st = _read_state()
            fresh_prov = fresh_st["providers"].get(provider_id)
            if isinstance(fresh_prov, dict):
                fresh_prov["models"] = trimmed
                _write_state(fresh_st)
                return list(fresh_prov["models"])
        return trimmed

    async with _http_client(base, "probe") as cli:
        if protocol == "anthropic":
            headers = {"anthropic-version": "2023-06-01"}
            if api_key:
                headers["x-api-key"] = api_key
            last_err = ""
            for url in openai_models_urls(base):
                try:
                    resp = await cli.get(url, headers=headers)
                    if resp.status_code == 200:
                        data = resp.json().get("data") or []
                        models = [str(m.get("id")) for m in data if isinstance(m, dict) and m.get("id")]
                        saved = _persist_models(models)
                        return {"ok": True, "models": saved, "count": len(saved), "protocol": "anthropic"}
                    last_err = f"HTTP {resp.status_code}: {resp.text[:200]}"
                except httpx.HTTPError as exc:
                    last_err = f"{type(exc).__name__}: {exc}"
            # Fallback check: some Anthropic-compatible proxies only expose /messages
            msg_url = f"{base}/messages" if base.endswith("/v1") else f"{base}/v1/messages"
            try:
                model_hint = (initial_models or ["claude-sonnet-4-6"])[0]
                r = await cli.post(
                    msg_url,
                    headers={**headers, "content-type": "application/json"},
                    json={"model": model_hint, "max_tokens": 1, "messages": [{"role": "user", "content": "ok"}]},
                )
                if r.status_code == 200:
                    return {"ok": True, "models": initial_models, "count": len(initial_models), "protocol": "anthropic"}
                last_err = f"HTTP {r.status_code}: {r.text[:200]}"
            except httpx.HTTPError as exc:
                last_err = f"{type(exc).__name__}: {exc}"
            return {"ok": False, "error": last_err, "models": initial_models}

        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        last_err = ""
        for url in openai_models_urls(base):
            try:
                resp = await cli.get(url, headers=headers)
                if resp.status_code == 200:
                    data = resp.json().get("data") or []
                    models = [
                        str(m.get("id"))
                        for m in data
                        if isinstance(m, dict)
                        and m.get("id")
                        and str(m.get("type") or "").lower() not in ("embedding", "decision")
                    ]
                    saved = _persist_models(models)
                    return {"ok": True, "models": saved, "count": len(saved), "protocol": "openai"}
                last_err = f"HTTP {resp.status_code}: {resp.text[:200]}"
            except httpx.HTTPError as exc:
                last_err = f"{type(exc).__name__}: {exc}"
        return {"ok": False, "error": last_err, "models": initial_models}


def _to_blocks(content: Any) -> list[dict]:
    if isinstance(content, list):
        return [
            b for b in content
            if isinstance(b, dict) and not (b.get("type") == "text" and not str(b.get("text") or ""))
        ]
    txt = str(content or "")
    return [{"type": "text", "text": txt}] if txt else []


def _to_anthropic_payload(messages: list[dict], schema: list[dict]) -> tuple[str, list[dict], list[dict]]:
    sys_parts: list[str] = []
    out_msgs: list[dict] = []

    def _starts_with_thinking(content: Any) -> bool:
        return (
            isinstance(content, list)
            and bool(content)
            and isinstance(content[0], dict)
            and content[0].get("type") in ("thinking", "redacted_thinking")
        )

    def _is_empty_content(content: Any) -> bool:
        if isinstance(content, list):
            return len(content) == 0
        return not str(content or "")

    def _conv_content(content: Any) -> Any:
        if isinstance(content, str):
            return content
        if not isinstance(content, list):
            return str(content or "")
        blocks: list[dict] = []
        for p in content:
            if not isinstance(p, dict):
                continue
            if p.get("type") == "text":
                txt = str(p.get("text") or "")
                if txt:
                    blocks.append({"type": "text", "text": txt})
            elif p.get("type") == "image_url":
                url = str((p.get("image_url") or {}).get("url") or "")
                m = re.match(r"^data:(image/[a-zA-Z0-9.+-]+);base64,(.+)$", url, flags=re.DOTALL)
                if m:
                    blocks.append({
                        "type": "image",
                        "source": {"type": "base64", "media_type": m.group(1), "data": m.group(2).strip()},
                    })
        return blocks or ""

    def _append_msg(role: str, content: Any) -> None:
        if _is_empty_content(content):
            return
        if out_msgs and out_msgs[-1]["role"] == role:
            if role == "assistant" and _starts_with_thinking(content):
                # Keep signed thinking blocks at index 0 of their own assistant turn.
                out_msgs.append({"role": "user", "content": "[Continue]"})
                out_msgs.append({"role": role, "content": content})
                return
            merged = _to_blocks(out_msgs[-1]["content"]) + _to_blocks(content)
            out_msgs[-1]["content"] = merged or "(empty)"
        else:
            out_msgs.append({"role": role, "content": content})

    for msg in messages:
        role = msg.get("role")
        if role == "system":
            if msg.get("content"):
                sys_parts.append(str(msg["content"]))
            continue
        if role == "tool":
            block = {
                "type": "tool_result",
                "tool_use_id": str(msg.get("tool_call_id") or ""),
                "content": str(msg.get("content") or ""),
            }
            _append_msg("user", [block])
            continue
        if role == "assistant" and msg.get("tool_calls"):
            blocks: list[dict] = []
            for tb in (msg.get("thinking_blocks") or []):
                if not isinstance(tb, dict):
                    continue
                if tb.get("type") == "thinking" and tb.get("signature"):
                    blocks.append({
                        "type": "thinking",
                        "thinking": str(tb.get("thinking") or ""),
                        "signature": str(tb["signature"]),
                    })
                elif tb.get("type") == "redacted_thinking" and tb.get("data"):
                    blocks.append({
                        "type": "redacted_thinking",
                        "data": str(tb["data"]),
                    })
            if msg.get("content"):
                blocks.append({"type": "text", "text": str(msg["content"])})
            for tc in msg["tool_calls"]:
                fn = tc.get("function") or {}
                try:
                    parsed = json.loads(fn.get("arguments") or "{}")
                except ValueError:
                    parsed = {}
                blocks.append({
                    "type": "tool_use",
                    "id": str(tc.get("id") or "toolu_0"),
                    "name": str(fn.get("name") or ""),
                    "input": parsed if isinstance(parsed, dict) else {},
                })
            _append_msg("assistant", blocks)
            continue
        _append_msg(
            "assistant" if role == "assistant" else "user",
            _conv_content(msg.get("content")),
        )

    # Anthropic requires the conversation to begin with a user turn and rejects empty content.
    for m in out_msgs:
        if _is_empty_content(m.get("content")):
            m["content"] = "(empty)"
    if out_msgs and out_msgs[0]["role"] == "assistant":
        out_msgs.insert(0, {"role": "user", "content": "[Session resumed from compaction checkpoint]"})

    tools_out = []
    for entry in schema:
        fn = entry.get("function") or {}
        tools_out.append({
            "name": fn.get("name", ""),
            "description": fn.get("description", ""),
            "input_schema": fn.get("parameters") or {"type": "object", "properties": {}},
        })
    return "\n\n".join(sys_parts), out_msgs, tools_out


def _anthropic_history_supports_thinking(anth_msgs: list[dict]) -> bool:
    """Anthropic rejects thinking=enabled if a prior assistant tool_use turn lacks thinking blocks."""
    for m in anth_msgs:
        if m.get("role") != "assistant":
            continue
        content = m.get("content")
        if not isinstance(content, list):
            continue
        has_tool_use = any(isinstance(b, dict) and b.get("type") == "tool_use" for b in content)
        if has_tool_use:
            first_type = content[0].get("type") if content and isinstance(content[0], dict) else ""
            if first_type not in ("thinking", "redacted_thinking"):
                return False
    return True


async def stream_anthropic(
    messages: list[dict],
    schema: list[dict],
    base: str,
    remote_model: str,
    api_key: str,
    max_tokens: int,
    thinking: bool = False,
    effort: str = "medium",
    cancel_event: asyncio.Event | None = None,
    on_reasoning: Callable[[str], Awaitable[None]] | None = None,
    on_content: Callable[[str], Awaitable[None]] | None = None,
    on_tool_prepare: Callable[[str], Awaitable[None]] | None = None,
    session_id: str = "",
) -> tuple[str, str, list[dict], dict]:
    """Call Anthropic native /v1/messages SSE stream and return OpenAI-compatible 4-tuple."""
    if cancel_event is not None and cancel_event.is_set():
        raise asyncio.CancelledError()
    base = security.validate_provider_base_url(base)
    system_txt, anth_msgs, anth_tools = _to_anthropic_payload(messages, schema)
    url = f"{base.rstrip('/')}/messages" if base.rstrip("/").endswith("/v1") else f"{base.rstrip('/')}/v1/messages"
    body: dict[str, Any] = {
        "model": remote_model,
        "max_tokens": max(256, int(max_tokens)),
        "messages": anth_msgs,
        "stream": True,
    }
    if system_txt:
        body["system"] = system_txt
    if anth_tools:
        body["tools"] = anth_tools
    if thinking and int(max_tokens) >= 2048 and _anthropic_history_supports_thinking(anth_msgs):
        budget_map = {"low": 1024, "medium": 2048, "high": 6144, "max": 10240}
        b_tok = min(int(max_tokens) - 512, budget_map.get(effort, 2048))
        if b_tok >= 1024:
            body["thinking"] = {"type": "enabled", "budget_tokens": b_tok}

    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
        **extra_request_headers(url, session_id),
    }
    content: list[str] = []
    content_buf: list[str] = []
    content_buf_len = 0
    last_c_flush = time.perf_counter()
    reasoning: list[str] = []
    reasoning_buf: list[str] = []
    reasoning_buf_len = 0
    last_r_flush = time.perf_counter()
    tool_blocks: dict[int, dict] = {}
    tool_arg_chunks: dict[int, list[str]] = {}
    thinking_blocks_map: dict[int, dict] = {}
    thinking_chunks: dict[int, list[str]] = {}
    signature_chunks: dict[int, list[str]] = {}
    usage: dict[str, Any] = {}

    async with _http_client(base, "stream") as cli:
        async with cli.stream("POST", url, json=body, headers=headers) as resp:
            if resp.status_code != 200:
                raw = (await resp.aread())[:400].decode("utf-8", "replace")
                raise RuntimeError(f"anthropic HTTP {resp.status_code}: {raw}")
            async for line in resp.aiter_lines():
                if cancel_event is not None and cancel_event.is_set():
                    raise asyncio.CancelledError()
                if not line or not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if not data or data == "[DONE]":
                    continue
                try:
                    ev = json.loads(data)
                except ValueError:
                    continue
                etype = ev.get("type")
                if etype == "message_start":
                    u = (ev.get("message") or {}).get("usage") or {}
                    if "input_tokens" in u:
                        usage["prompt_tokens"] = int(u["input_tokens"])
                elif etype == "message_delta":
                    u = ev.get("usage") or {}
                    if "output_tokens" in u:
                        usage["completion_tokens"] = int(u["output_tokens"])
                elif etype == "content_block_start":
                    idx = int(ev.get("index", 0))
                    cb = ev.get("content_block") or {}
                    cb_type = cb.get("type")
                    if cb_type == "tool_use":
                        tool_name = str(cb.get("name") or "")
                        tool_blocks[idx] = {
                            "id": str(cb.get("id") or f"call_{idx}"),
                            "type": "function",
                            "function": {"name": tool_name, "arguments": ""},
                        }
                        tool_arg_chunks[idx] = []
                        if on_tool_prepare is not None and tool_name:
                            await on_tool_prepare(tool_name)
                    elif cb_type == "thinking":
                        init_thinking = str(cb.get("thinking") or "")
                        init_sig = str(cb.get("signature") or "")
                        thinking_blocks_map[idx] = {
                            "type": "thinking",
                            "thinking": "",
                            "signature": "",
                        }
                        thinking_chunks[idx] = [init_thinking] if init_thinking else []
                        signature_chunks[idx] = [init_sig] if init_sig else []
                    elif cb_type == "redacted_thinking":
                        thinking_chunks.pop(idx, None)
                        signature_chunks.pop(idx, None)
                        thinking_blocks_map[idx] = {
                            "type": "redacted_thinking",
                            "data": str(cb.get("data") or ""),
                        }
                elif etype == "content_block_delta":
                    idx = int(ev.get("index", 0))
                    delta = ev.get("delta") or {}
                    dtype = delta.get("type")
                    if dtype == "text_delta":
                        piece = str(delta.get("text") or "")
                        if piece:
                            content.append(piece)
                            if on_content is not None:
                                content_buf.append(piece)
                                content_buf_len += len(piece)
                                now_c = time.perf_counter()
                                if content_buf_len >= 24 or (now_c - last_c_flush) >= 0.035:
                                    await on_content("".join(content_buf))
                                    content_buf.clear()
                                    content_buf_len = 0
                                    last_c_flush = now_c
                    elif dtype == "thinking_delta":
                        tpiece = str(delta.get("thinking") or "")
                        if idx in thinking_chunks and tpiece:
                            thinking_chunks[idx].append(tpiece)
                        if tpiece:
                            reasoning.append(tpiece)
                            if on_reasoning is not None:
                                reasoning_buf.append(tpiece)
                                reasoning_buf_len += len(tpiece)
                                now_r = time.perf_counter()
                                if reasoning_buf_len >= 48 or (now_r - last_r_flush) >= 0.08:
                                    await on_reasoning("".join(reasoning_buf))
                                    reasoning_buf.clear()
                                    reasoning_buf_len = 0
                                    last_r_flush = now_r
                    elif dtype == "signature_delta" and idx in signature_chunks:
                        sig_piece = str(delta.get("signature") or "")
                        if sig_piece:
                            signature_chunks[idx].append(sig_piece)
                    elif dtype == "input_json_delta" and idx in tool_arg_chunks:
                        arg_piece = str(delta.get("partial_json") or "")
                        if arg_piece:
                            tool_arg_chunks[idx].append(arg_piece)

    if on_reasoning is not None and reasoning_buf:
        await on_reasoning("".join(reasoning_buf))
        reasoning_buf.clear()
    if on_content is not None and content_buf:
        await on_content("".join(content_buf))
        content_buf.clear()

    for k, chunks in tool_arg_chunks.items():
        if chunks:
            tool_blocks[k]["function"]["arguments"] = "".join(chunks)
    for k, chunks in thinking_chunks.items():
        if chunks:
            thinking_blocks_map[k]["thinking"] = "".join(chunks)
    for k, chunks in signature_chunks.items():
        if chunks:
            thinking_blocks_map[k]["signature"] = "".join(chunks)

    calls = [tool_blocks[k] for k in sorted(tool_blocks)]
    signed_thinking = [
        thinking_blocks_map[k]
        for k in sorted(thinking_blocks_map)
        if (
            (thinking_blocks_map[k].get("type") == "thinking" and thinking_blocks_map[k].get("signature"))
            or (thinking_blocks_map[k].get("type") == "redacted_thinking" and thinking_blocks_map[k].get("data"))
        )
    ]
    if calls and signed_thinking:
        calls[0]["_anthropic_thinking"] = signed_thinking
    if "prompt_tokens" in usage or "completion_tokens" in usage:
        usage["total_tokens"] = int(usage.get("prompt_tokens", 0)) + int(usage.get("completion_tokens", 0))
    return "".join(content), "".join(reasoning), calls, usage


def ask_external_sync(
    model_id: str,
    prompt: str,
    max_tokens: int = 1024,
    timeout: float = 120.0,
) -> dict[str, Any]:
    """Synchronously query a configured external API model (`api:<pid>/<model>`)."""
    try:
        info = resolve_model(model_id)
    except RuntimeError as exc:
        return {"ok": False, "error": str(exc)}
    if not info:
        return {"ok": False, "error": f"invalid API model id: {model_id}"}

    try:
        base = security.validate_provider_base_url(str(info.get("base") or ""))
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    protocol = str(info.get("protocol") or "openai")
    api_key = str(info.get("api_key") or "")
    remote_model = str(info.get("remote_model") or "")
    context_max = int(info.get("context_max") or 524288)
    prompt_text = str(prompt or "")
    prompt_tokens = max(1, len(prompt_text) // 3) + 32
    if prompt_tokens >= context_max or (context_max - prompt_tokens) < 64:
        return {
            "ok": False,
            "error": f"context_exceeds_model_limit: prompt ~{prompt_tokens} tokens, model {model_id} allows {context_max}",
        }
    safe_max = max(64, min(int(max_tokens), context_max - prompt_tokens))

    try:
        with httpx.Client(timeout=timeout, trust_env=not _is_local_url(base)) as cli:
            if protocol == "anthropic":
                url = f"{base}/messages" if base.endswith("/v1") else f"{base}/v1/messages"
                headers = {
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                    **extra_request_headers(url, "miyori-review"),
                }
                if api_key:
                    headers["x-api-key"] = api_key
                resp = cli.post(
                    url,
                    headers=headers,
                    json={
                        "model": remote_model,
                        "max_tokens": safe_max,
                        "messages": [{"role": "user", "content": prompt_text}],
                        "stream": False,
                    },
                )
                if resp.status_code >= 400:
                    return {"ok": False, "error": f"anthropic HTTP {resp.status_code}: {resp.text[:300]}"}
                data = resp.json()
                blocks = data.get("content") or []
                text = "\n".join(
                    str(b.get("text") or "")
                    for b in blocks
                    if isinstance(b, dict) and b.get("type") == "text"
                )
                raw_usage = data.get("usage") or {}
                pt = int(raw_usage.get("input_tokens") or 0)
                ct = int(raw_usage.get("output_tokens") or 0)
                usage = {"prompt_tokens": pt, "completion_tokens": ct, "total_tokens": pt + ct}
                return {"ok": True, "model": model_id, "content": text.strip(), "usage": usage}

            url = openai_chat_url(base)
            headers = {
                "content-type": "application/json",
                **extra_request_headers(url, "miyori-review"),
            }
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"
            req_body: dict[str, Any] = {
                "model": remote_model,
                "messages": [{"role": "user", "content": prompt_text}],
                "stream": False,
            }
            if is_openai_reasoning_model(remote_model) and not _is_local_url(base):
                req_body["max_completion_tokens"] = safe_max
            else:
                req_body["max_tokens"] = safe_max
            resp = cli.post(url, headers=headers, json=req_body)
            if resp.status_code >= 400:
                return {"ok": False, "error": f"model HTTP {resp.status_code}: {resp.text[:300]}"}
            data = resp.json()
            msg = (data.get("choices") or [{}])[0].get("message") or {}
            raw_content = msg.get("content")
            if isinstance(raw_content, list):
                text = "".join(
                    str(p.get("text") or "")
                    for p in raw_content
                    if isinstance(p, dict) and p.get("type") == "text"
                )
            else:
                text = str(raw_content or "")
            return {
                "ok": True,
                "model": model_id,
                "content": text.strip(),
                "usage": data.get("usage") or {},
            }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{model_id} did not answer: {type(exc).__name__}: {exc}"}
