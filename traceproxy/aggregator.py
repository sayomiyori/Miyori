"""One OpenAI-compatible proxy with a speed footer in front of every model.

One port (9090 by default) pretends to be an OpenAI endpoint:
- GET  /v1/models            - collects models from every upstream
- POST /v1/chat/completions  - routes by model name and appends the footer

Routes refresh themselves: every 60 s (and on a miss) the proxy re-reads
/v1/models on every upstream, so a model added later shows up with the
footer without touching any config.

ENV:
  MIYORI_TA_UPSTREAMS      ';'-separated list of url|token (token optional)
  MIYORI_TA_AGENT_TOKEN    bearer token for the agent upstream
  MIYORI_TA_SKIP_TAIL      model ids that must not get a footer
  MIYORI_TA_LABEL_MAP      JSON {id: "display name"}
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, suppress
import hmac
import json
import os
import time
from typing import Any, AsyncIterator
import weakref

import anyio
import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.background import BackgroundTask

try:
    from .trace_proxy import (
        MAX_BODY_BYTES,
        _STRIPPED_HEADERS,
        _is_local_url,
        _read_body_capped,
        _should_skip_tail,
        _sse,
        _tail as _base_tail,
        _validate_passthrough_path,
    )
except ImportError:
    from trace_proxy import (
        MAX_BODY_BYTES,
        _STRIPPED_HEADERS,
        _is_local_url,
        _read_body_capped,
        _should_skip_tail,
        _sse,
        _tail as _base_tail,
        _validate_passthrough_path,
    )

TIMEOUT = httpx.Timeout(connect=10, read=3600, write=60, pool=10)

AGENT_TOKEN = os.environ.get("MIYORI_TA_AGENT_TOKEN", "")

DEFAULT_UPSTREAMS = ";".join([
    "http://127.0.0.1:8003",
    "http://127.0.0.1:9444|" + AGENT_TOKEN,
])
RAW_UPSTREAMS = os.environ.get("MIYORI_TA_UPSTREAMS", DEFAULT_UPSTREAMS)
UPSTREAMS: list[dict[str, str]] = []
for chunk in RAW_UPSTREAMS.split(";"):
    chunk = chunk.strip()
    if not chunk:
        continue
    base, _, token = chunk.partition("|")
    UPSTREAMS.append({"base": base.rstrip("/"), "token": token.strip()})

LABELS: dict[str, str] = {}
try:
    LABELS = json.loads(os.environ.get("MIYORI_TA_LABEL_MAP", "{}"))
except ValueError:
    LABELS = {}

_registry: dict[str, dict[str, str]] = {}
_registry_at = 0.0
_last_refresh_attempt_at = 0.0
_REFRESH_COOLDOWN_S = float(os.environ.get("MIYORI_TA_REFRESH_COOLDOWN", "2.0"))
_REFRESH_LOCKS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = weakref.WeakKeyDictionary()
_CLIENTS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[bool, httpx.AsyncClient]] = weakref.WeakKeyDictionary()
_skip_tail = os.environ.get("MIYORI_TA_SKIP_TAIL", "miyori-agent").split(",")
_skip_tail = {s.strip() for s in _skip_tail if s.strip()}


def _refresh_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _REFRESH_LOCKS.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _REFRESH_LOCKS[loop] = lock
    return lock


async def _close_client(cli: Any) -> None:
    if hasattr(cli, "aclose"):
        await cli.aclose()
    elif hasattr(cli, "__aexit__"):
        await cli.__aexit__(None, None, None)


def _shared_client(trust_env: bool) -> tuple[httpx.AsyncClient, bool]:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return httpx.AsyncClient(timeout=TIMEOUT, trust_env=trust_env), True
    pool = _CLIENTS.get(loop)
    cli = pool.get(trust_env) if pool is not None else None
    if cli is not None and not cli.is_closed:
        return cli, False
    return httpx.AsyncClient(timeout=TIMEOUT, trust_env=trust_env), True


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    loop = asyncio.get_running_loop()
    prev = _CLIENTS.pop(loop, None)
    if prev:
        for cli in prev.values():
            if not getattr(cli, "is_closed", False):
                await _close_client(cli)
    pool = {
        False: httpx.AsyncClient(timeout=TIMEOUT, trust_env=False),
        True: httpx.AsyncClient(timeout=TIMEOUT, trust_env=True),
    }
    _CLIENTS[loop] = pool
    task = asyncio.create_task(_loop())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        if _CLIENTS.get(loop) is pool:
            _CLIENTS.pop(loop, None)
        for cli in pool.values():
            if not getattr(cli, "is_closed", False):
                await _close_client(cli)


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=_lifespan)


def _headers(up: dict[str, str]) -> dict[str, str]:
    out = {"Content-Type": "application/json"}
    if up.get("token"):
        out["Authorization"] = f"Bearer {up['token']}"
    return out


async def refresh_registry(force: bool = False) -> dict[str, dict[str, str]]:
    global _registry, _registry_at, _last_refresh_attempt_at
    now = time.monotonic()
    if not force and _registry and (now - _registry_at) < 60:
        return _registry
    async with _refresh_lock():
        now = time.monotonic()
        if not force and _registry and (now - _registry_at) < 60:
            return _registry
        if _last_refresh_attempt_at > 0.0 and (now - _last_refresh_attempt_at) < _REFRESH_COOLDOWN_S:
            return _registry
        found: dict[str, dict[str, str]] = {}

        async def _probe_one(up: dict[str, str]) -> list[tuple[str, dict[str, str]]]:
            cli, owned = _shared_client(not _is_local_url(up["base"]))
            items: list[tuple[str, dict[str, str]]] = []
            try:
                r = await cli.get(f"{up['base']}/v1/models", headers=_headers(up), timeout=8.0)
                if r.status_code != 200:
                    return []
                for item in r.json().get("data", []) or []:
                    mid = item.get("id") or item.get("name")
                    if mid:
                        items.append((str(mid), up))
            except (httpx.HTTPError, ValueError):
                return []
            finally:
                if owned:
                    await _close_client(cli)
            return items

        try:
            results = await asyncio.gather(*(_probe_one(up) for up in UPSTREAMS))
        finally:
            _last_refresh_attempt_at = time.monotonic()
        for batch in results:
            for mid, up in batch:
                found[mid] = up
        if found or force:
            _registry = found
            _registry_at = time.monotonic()
        return _registry


def pick(model: str) -> dict[str, str]:
    if model in _registry:
        return _registry[model]
    raise HTTPException(404, f"unknown model: {model or '(empty)'}")


async def resolve_upstream(model: str) -> dict[str, str]:
    if model in _registry:
        return _registry[model]
    await refresh_registry(force=True)
    return pick(model)


def _tail(model: str, elapsed: float, ttft: float | None, tokens: int,
          usage: dict | None, timings: dict | None, finish: str | None) -> str:
    return _base_tail(
        model, elapsed, ttft, tokens, usage, timings, finish,
        label_override=LABELS.get(model, model),
    )


@app.get("/healthz")
async def healthz(force: bool = False) -> dict:
    reg = await refresh_registry(force=force)
    return {"ok": True, "models": len(reg),
            "upstreams": [u["base"] for u in UPSTREAMS]}


def _check_inbound_auth(request: Request, *, target_upstream: dict[str, str] | None = None) -> None:
    expected = (os.environ.get("MIYORI_TA_AUTH_TOKEN") or "").strip()
    has_static_token = bool(
        (target_upstream and target_upstream.get("token"))
        or any(u.get("token") for u in UPSTREAMS)
    )
    if expected:
        auth_val = (request.headers.get("authorization") or "").strip()
        if not auth_val.lower().startswith("bearer "):
            raise HTTPException(401, "unauthorized")
        supplied = auth_val[7:].strip()
        if not supplied or not hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")):
            raise HTTPException(401, "unauthorized")
        return
    if has_static_token:
        raise HTTPException(503, "MIYORI_TA_AUTH_TOKEN is required when upstreams use static tokens")


@app.get("/v1/models")
async def models(request: Request) -> JSONResponse:
    _check_inbound_auth(request)
    reg = await refresh_registry(force=True)
    data = []
    for mid, up in sorted(reg.items()):
        data.append({"id": mid, "object": "model", "created": 0,
                     "owned_by": "miyori", "name": LABELS.get(mid, mid),
                     "backend": up["base"]})
    if not data:
        return JSONResponse({"object": "list", "data": []})
    return JSONResponse({"object": "list", "data": data})


@app.post("/v1/chat/completions")
async def chat(request: Request) -> Any:
    _check_inbound_auth(request)
    raw = await _read_body_capped(request, MAX_BODY_BYTES)
    try:
        body = json.loads(raw or b"{}")
    except ValueError:
        body = {}
    if not isinstance(body, dict):
        body = {}
    model = str(body.get("model") or "")
    stream = bool(body.get("stream"))
    await refresh_registry()
    up = await resolve_upstream(model)
    _check_inbound_auth(request, target_upstream=up)
    started = time.perf_counter()
    tail_on = model not in _skip_tail
    trust_env = not _is_local_url(up["base"])

    if not stream:
        cli, owned = _shared_client(trust_env)
        try:
            resp = await cli.post(f"{up['base']}/v1/chat/completions", content=raw,
                                  headers=_headers(up))
        except httpx.HTTPError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=502)
        finally:
            if owned:
                await _close_client(cli)
        elapsed = time.perf_counter() - started
        if resp.status_code != 200:
            try:
                err_body = resp.json() if resp.content else {"detail": "upstream error"}
            except ValueError:
                err_body = {"detail": resp.text[:400] or "upstream error"}
            return JSONResponse(err_body, status_code=resp.status_code)
        try:
            data = resp.json()
        except ValueError:
            return JSONResponse({"detail": "invalid upstream JSON"}, status_code=502)
        if tail_on:
            usage = data.get("usage") or {}
            timings = data.get("timings") or {}
            tokens = int(usage.get("completion_tokens") or 0)
            for ch in data.get("choices", []):
                finish = ch.get("finish_reason")
                msg = ch.get("message") or {}
                if _should_skip_tail(body, has_tool_calls=bool(msg.get("tool_calls")), finish=finish):
                    continue
                msg["content"] = (msg.get("content") or "") + _tail(
                    model, elapsed, None, tokens, usage, timings, finish)
        return JSONResponse(data)

    cli, owned = _shared_client(trust_env)
    resp: Any = None
    try:
        req = cli.build_request(
            "POST",
            f"{up['base']}/v1/chat/completions",
            content=raw,
            headers=_headers(up),
        )
        resp = await cli.send(req, stream=True)
    except httpx.HTTPError as exc:
        if owned:
            with anyio.CancelScope(shield=True):
                await _close_client(cli)
        return JSONResponse({"detail": str(exc)}, status_code=502)
    except BaseException:
        with anyio.CancelScope(shield=True):
            try:
                if resp is not None:
                    await resp.aclose()
            finally:
                if owned:
                    await _close_client(cli)
        raise

    if resp.status_code != 200:
        try:
            err_raw = await resp.aread()
        except httpx.HTTPError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=502)
        finally:
            with anyio.CancelScope(shield=True):
                try:
                    await resp.aclose()
                finally:
                    if owned:
                        await _close_client(cli)
        try:
            err_body = json.loads(err_raw) if err_raw else {"detail": "upstream error"}
        except ValueError:
            err_body = {"detail": err_raw[:400].decode("utf-8", "replace") or "upstream error"}
        return JSONResponse(err_body, status_code=resp.status_code)

    closed = [False]

    async def _cleanup_stream() -> None:
        if closed[0]:
            return
        closed[0] = True
        with anyio.CancelScope(shield=True):
            try:
                await resp.aclose()
            finally:
                if owned:
                    await _close_client(cli)

    async def relay() -> AsyncIterator[bytes]:
        ttft: float | None = None
        tokens = 0
        usage: dict = {}
        timings: dict = {}
        finish: str | None = None
        saw_tool_calls = False
        sent = False
        saw_done = False
        try:
            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    saw_done = True
                    if tail_on and not sent and not _should_skip_tail(body, has_tool_calls=saw_tool_calls, finish=finish):
                        sent = True
                        yield _sse({"choices": [{"index": 0, "finish_reason": None,
                            "delta": {"content": _tail(model, time.perf_counter() - started,
                                                       ttft, tokens, usage, timings, finish)}}]}
                        ).encode()
                    yield b"data: [DONE]\n\n"
                    break
                try:
                    obj = json.loads(data)
                except ValueError:
                    yield ("data: " + data + "\n\n").encode()
                    continue
                if not isinstance(obj, dict):
                    yield ("data: " + data + "\n\n").encode()
                    continue
                if obj.get("usage"):
                    usage = obj["usage"]
                if obj.get("timings"):
                    timings = obj["timings"]
                for ch in obj.get("choices", []):
                    delta = ch.get("delta") or {}
                    if delta.get("tool_calls"):
                        saw_tool_calls = True
                    if (delta.get("content") or "") or (delta.get("reasoning_content") or ""):
                        tokens += 1
                        if ttft is None:
                            ttft = time.perf_counter() - started
                    if ch.get("finish_reason"):
                        finish = ch["finish_reason"]
                yield ("data: " + data + "\n\n").encode()
            if not saw_done:
                if tail_on and not sent and not _should_skip_tail(body, has_tool_calls=saw_tool_calls, finish=finish):
                    yield _sse({"choices": [{"index": 0, "finish_reason": None,
                        "delta": {"content": _tail(model, time.perf_counter() - started, ttft, tokens,
                                                   usage, timings, finish)}}]}).encode()
                yield b"data: [DONE]\n\n"
        except httpx.HTTPError as exc:
            yield _sse({"error": {"message": str(exc)}}).encode()
            yield b"data: [DONE]\n\n"
        finally:
            await _cleanup_stream()

    return StreamingResponse(relay(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store"},
                             background=BackgroundTask(_cleanup_stream))


@app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"])
async def passthrough(path: str, request: Request) -> Any:
    _check_inbound_auth(request)
    clean_path = _validate_passthrough_path(path)
    if not clean_path.lower().startswith("v1/"):
        raise HTTPException(404, "path not allowed")
    raw = await _read_body_capped(request, MAX_BODY_BYTES)
    model = ""
    try:
        payload = json.loads(raw or b"{}")
        if isinstance(payload, dict):
            model = str(payload.get("model") or "")
    except (ValueError, TypeError):
        pass
    await refresh_registry()
    if model:
        up = await resolve_upstream(model)
    elif UPSTREAMS:
        up = UPSTREAMS[0]
    else:
        raise HTTPException(503, "no upstream configured")
    _check_inbound_auth(request, target_upstream=up)
    headers = {k: v for k, v in request.headers.items()
               if k.lower() not in _STRIPPED_HEADERS and k.lower() != "authorization"}
    if up.get("token"):
        headers["Authorization"] = f"Bearer {up['token']}"
    elif (os.environ.get("MIYORI_TA_FORWARD_AUTH") or "").strip() == "1":
        caller_auth = (request.headers.get("authorization") or "").strip()
        if caller_auth and not (os.environ.get("MIYORI_TA_AUTH_TOKEN") or "").strip():
            headers["Authorization"] = caller_auth
    cli, owned = _shared_client(not _is_local_url(up["base"]))
    try:
        resp = await cli.request(request.method, f"{up['base']}/{clean_path}",
                                 content=raw, headers=headers,
                                 params=request.query_params)
    except httpx.HTTPError as exc:
        return JSONResponse({"detail": str(exc)}, status_code=502)
    finally:
        if owned:
            await _close_client(cli)
    ctype = resp.headers.get("content-type", "")
    if ctype.startswith("application/json"):
        try:
            return JSONResponse(resp.json(), status_code=resp.status_code)
        except ValueError:
            pass
    return Response(content=resp.content, status_code=resp.status_code,
                    media_type=ctype or None)


async def _loop() -> None:
    while True:
        await asyncio.sleep(60)
        try:
            await refresh_registry(force=True)
        except Exception:
            pass
