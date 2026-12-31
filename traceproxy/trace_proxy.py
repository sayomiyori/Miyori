"""An OpenAI-compatible proxy that appends a speed footer to every answer.

Sits between a chat UI and a backend (llama.cpp / vLLM / catalog). Every answer gets
a final line with real numbers: elapsed, decode tok/s, TTFT, tokens, stop reason.

One process = one port = one upstream:
  MIYORI_TP_UPSTREAM=http://127.0.0.1:8081 MIYORI_TP_LABEL="local-model" MIYORI_TP_PORT=9081
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import ipaddress
import json
import os
import time
from typing import Any, AsyncIterator
from urllib.parse import unquote, urlsplit
import weakref

import anyio
import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.background import BackgroundTask

UPSTREAM = os.environ.get("MIYORI_TP_UPSTREAM", "http://127.0.0.1:8003").rstrip("/")
LABEL = os.environ.get("MIYORI_TP_LABEL", "")
TAIL = os.environ.get("MIYORI_TP_TAIL", "1") not in ("0", "false", "no", "")
TIMEOUT = httpx.Timeout(connect=10, read=1800, write=60, pool=10)
MAX_BODY_BYTES = int(os.environ.get("MIYORI_TP_MAX_BODY_BYTES", str(32 * 1024 * 1024)))
_ALLOWED_PASSTHROUGH_PREFIXES = (
    "v1/",
    "health",
    "props",
    "tokenize",
    "detokenize",
    "embedding",
    "embeddings",
    "rerank",
    "metrics",
    "slots",
)
_STRIPPED_HEADERS = frozenset({
    "host",
    "content-length",
    "connection",
    "transfer-encoding",
    "keep-alive",
    "proxy-connection",
    "proxy-authorization",
    "cookie",
    "te",
    "trailer",
    "upgrade",
    "x-forwarded-for",
    "x-real-ip",
    "x-forwarded-host",
    "x-forwarded-proto",
})

_CLIENTS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[bool, httpx.AsyncClient]] = weakref.WeakKeyDictionary()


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
    try:
        yield
    finally:
        if _CLIENTS.get(loop) is pool:
            _CLIENTS.pop(loop, None)
        for cli in pool.values():
            if not getattr(cli, "is_closed", False):
                await _close_client(cli)


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=_lifespan)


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


async def _read_body_capped(request: Request, limit: int = MAX_BODY_BYTES) -> bytes:
    cl_raw = request.headers.get("content-length")
    if cl_raw is not None:
        try:
            cl = int(cl_raw.strip())
        except ValueError as exc:
            raise HTTPException(400, "invalid content-length") from exc
        if cl < 0:
            raise HTTPException(400, "invalid content-length")
        if cl > limit:
            raise HTTPException(413, "payload too large")
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        if not chunk:
            continue
        total += len(chunk)
        if total > limit:
            raise HTTPException(413, "payload too large")
        chunks.append(chunk)
    return b"".join(chunks)


def _should_skip_tail(body: dict[str, Any], *, has_tool_calls: bool = False, finish: str | None = None) -> bool:
    if has_tool_calls or finish == "tool_calls":
        return True
    rf = body.get("response_format")
    if isinstance(rf, dict) and str(rf.get("type") or "").strip().lower() in ("json_object", "json_schema"):
        return True
    return False


def _has_forbidden_path_chars(s: str) -> bool:
    if any(ord(c) < 32 or ord(c) == 127 for c in s):
        return True
    if any(ch in s for ch in ("#", "?", "\\")):
        return True
    return ".." in s.split("/")


def _validate_passthrough_path(path: str) -> str:
    raw = path or ""
    if _has_forbidden_path_chars(raw):
        raise HTTPException(404, "path not allowed")
    cur = raw
    for _ in range(3):
        dec = unquote(cur)
        if _has_forbidden_path_chars(dec):
            raise HTTPException(404, "path not allowed")
        if dec == cur:
            break
        cur = dec
    clean = raw.lstrip("/")
    if not clean:
        raise HTTPException(404, "path not allowed")
    low = clean.lower()
    for p in _ALLOWED_PASSTHROUGH_PREFIXES:
        clean_p = p.rstrip("/")
        if low == clean_p or low.startswith(clean_p + "/"):
            return clean
    raise HTTPException(404, "path not allowed")


def _is_local_url(url: str) -> bool:
    try:
        host = (urlsplit(url).hostname or "").strip().lower()
    except ValueError:
        return False
    if not host:
        return False
    if host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(host)
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        return bool(ip.is_loopback or (ip.is_private and not ip.is_link_local))
    except ValueError:
        return False


def _fmt(value: Any, digits: int = 1) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return str(value)


def _tail(model: str, elapsed: float, ttft: float | None, tokens: int,
          usage: dict | None, timings: dict | None, finish: str | None,
          label_override: str = "") -> str:
    usage = usage or {}
    eff_tokens = int(usage.get("completion_tokens") or tokens or 0)
    decode_s = (elapsed - ttft) if (ttft is not None and (elapsed - ttft) > 0.005) else elapsed
    speed = (eff_tokens / decode_s) if (eff_tokens and decode_s > 0) else None
    head = ["⚙ **trace**", f"`{label_override or LABEL or model}`", f"**{_fmt(elapsed, 2)} s**"]
    if speed:
        head.append(f"**{_fmt(speed)} tok/s**")
    if eff_tokens:
        head.append(f"{eff_tokens} tok")
    if ttft is not None:
        head.append(f"TTFT {_fmt(ttft * 1000, 0)} ms")
    parts: list[str] = []
    if usage.get("prompt_tokens") or usage.get("completion_tokens"):
        parts += [f"prompt {usage.get('prompt_tokens', '—')}",
                  f"completion {usage.get('completion_tokens', '—')}",
                  f"total {usage.get('total_tokens', '—')}"]
    timings = timings or {}
    if timings.get("prompt_per_second"):
        parts.append(f"prompt {_fmt(timings['prompt_per_second'])} tok/s")
    if timings.get("predicted_per_second"):
        parts.append(f"decode {_fmt(timings['predicted_per_second'])} tok/s")
    if finish:
        parts.append(f"stop `{finish}`")
    out = "\n\n---\n" + " · ".join(head)
    if parts:
        out += "\n\n" + " · ".join(parts)
    return out + "\n"


def _sse(payload: dict) -> str:
    return "data: " + json.dumps(payload, ensure_ascii=False) + "\n\n"


@app.get("/healthz")
async def healthz() -> dict:
    return {"ok": True, "upstream": UPSTREAM, "label": LABEL}


@app.get("/v1/models")
async def models(request: Request) -> JSONResponse:
    headers = {}
    auth = request.headers.get("authorization")
    if auth:
        headers["Authorization"] = auth
    cli, owned = _shared_client(not _is_local_url(UPSTREAM))
    try:
        r = await cli.get(f"{UPSTREAM}/v1/models", headers=headers, timeout=15)
        try:
            payload = r.json()
        except ValueError:
            payload = {"detail": r.text[:400] or f"upstream HTTP {r.status_code}"}
        return JSONResponse(payload, status_code=r.status_code)
    except httpx.HTTPError as exc:
        return JSONResponse({"detail": str(exc)}, status_code=502)
    finally:
        if owned:
            await _close_client(cli)


@app.post("/v1/chat/completions")
async def chat(request: Request) -> Any:
    raw = await _read_body_capped(request, MAX_BODY_BYTES)
    try:
        body = json.loads(raw or b"{}")
    except ValueError:
        body = {}
    if not isinstance(body, dict):
        body = {}
    stream = bool(body.get("stream"))
    started = time.perf_counter()
    model = str(body.get("model") or "")

    headers = {"Content-Type": "application/json"}
    auth = request.headers.get("authorization")
    if auth:
        headers["Authorization"] = auth

    if not stream:
        cli, owned = _shared_client(not _is_local_url(UPSTREAM))
        try:
            resp = await cli.post(f"{UPSTREAM}/v1/chat/completions", content=raw, headers=headers)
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
        if TAIL:
            usage = data.get("usage") or {}
            timings = data.get("timings") or {}
            tokens = int(usage.get("completion_tokens") or 0)
            for ch in data.get("choices", []):
                if not isinstance(ch, dict):
                    continue
                ch_finish = ch.get("finish_reason")
                msg = ch.get("message") or {}
                if _should_skip_tail(body, has_tool_calls=bool(msg.get("tool_calls")), finish=ch_finish):
                    continue
                msg["content"] = (msg.get("content") or "") + _tail(
                    model, elapsed, None, tokens, usage, timings, ch_finish)
        return JSONResponse(data)

    cli, owned = _shared_client(not _is_local_url(UPSTREAM))
    resp: Any = None
    try:
        req = cli.build_request(
            "POST",
            f"{UPSTREAM}/v1/chat/completions",
            content=raw,
            headers=headers,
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
        tail_sent = False
        saw_done = False
        try:
            async for line in resp.aiter_lines():
                if not line:
                    continue
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    saw_done = True
                    if TAIL and not tail_sent and not _should_skip_tail(body, has_tool_calls=saw_tool_calls, finish=finish):
                        tail_sent = True
                        elapsed = time.perf_counter() - started
                        yield _sse({"choices": [{"index": 0,
                                                 "delta": {"content": _tail(
                                                     model, elapsed, ttft, tokens,
                                                     usage, timings, finish)},
                                                 "finish_reason": None}]}).encode()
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
                    piece = (delta.get("content") or "") + (delta.get("reasoning_content") or "")
                    if piece:
                        tokens += 1
                        if ttft is None:
                            ttft = time.perf_counter() - started
                    if ch.get("finish_reason"):
                        finish = ch["finish_reason"]
                yield ("data: " + data + "\n\n").encode()
            if not saw_done:
                if not tail_sent and TAIL and not _should_skip_tail(body, has_tool_calls=saw_tool_calls, finish=finish):
                    yield _sse({"choices": [{"index": 0,
                                             "delta": {"content": _tail(
                                                 model, time.perf_counter() - started, ttft, tokens,
                                                 usage, timings, finish)},
                                             "finish_reason": None}]}).encode()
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
    clean_path = _validate_passthrough_path(path)
    url = f"{UPSTREAM}/{clean_path}"
    headers = {k: v for k, v in request.headers.items()
               if k.lower() not in _STRIPPED_HEADERS}
    raw = await _read_body_capped(request, MAX_BODY_BYTES)
    cli, owned = _shared_client(not _is_local_url(UPSTREAM))
    try:
        resp = await cli.request(request.method, url, content=raw,
                                 headers=headers, params=request.query_params)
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
