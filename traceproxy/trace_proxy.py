"""An OpenAI-compatible proxy that appends a speed footer to every answer.

Sits between a chat UI and a backend (llama.cpp / vLLM / catalog). Every answer gets
a final line with real numbers: elapsed, decode tok/s, TTFT, tokens, stop reason.

One process = one port = one upstream:
  MIYORI_TP_UPSTREAM=http://127.0.0.1:8081 MIYORI_TP_LABEL="local-model" MIYORI_TP_PORT=9081
"""
from __future__ import annotations

import ipaddress
import json
import os
import time
from typing import Any, AsyncIterator
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

UPSTREAM = os.environ.get("MIYORI_TP_UPSTREAM", "http://127.0.0.1:8081").rstrip("/")
LABEL = os.environ.get("MIYORI_TP_LABEL", "")
TAIL = os.environ.get("MIYORI_TP_TAIL", "1") not in ("0", "false", "no", "")
TIMEOUT = httpx.Timeout(connect=10, read=1800, write=60, pool=10)

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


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
        return ip.is_loopback or ip.is_private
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
    try:
        async with httpx.AsyncClient(timeout=15, trust_env=not _is_local_url(UPSTREAM)) as cli:
            r = await cli.get(f"{UPSTREAM}/v1/models", headers=headers)
            try:
                payload = r.json()
            except ValueError:
                payload = {"detail": r.text[:400] or f"upstream HTTP {r.status_code}"}
            return JSONResponse(payload, status_code=r.status_code)
    except httpx.HTTPError as exc:
        return JSONResponse({"detail": str(exc)}, status_code=502)


@app.post("/v1/chat/completions")
async def chat(request: Request) -> Any:
    raw = await request.body()
    try:
        body = json.loads(raw or b"{}")
    except ValueError:
        body = {}
    stream = bool(body.get("stream"))
    started = time.perf_counter()
    model = str(body.get("model") or "")

    headers = {"Content-Type": "application/json"}
    auth = request.headers.get("authorization")
    if auth:
        headers["Authorization"] = auth

    if not stream:
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT, trust_env=not _is_local_url(UPSTREAM)) as cli:
                resp = await cli.post(f"{UPSTREAM}/v1/chat/completions", content=raw, headers=headers)
        except httpx.HTTPError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=502)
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
            finish = None
            for ch in data.get("choices", []):
                finish = ch.get("finish_reason") or finish
                msg = ch.get("message") or {}
                msg["content"] = (msg.get("content") or "") + _tail(
                    model, elapsed, None, tokens, usage, timings, finish)
        return JSONResponse(data)

    async def relay() -> AsyncIterator[bytes]:
        ttft: float | None = None
        tokens = 0
        usage: dict = {}
        timings: dict = {}
        finish: str | None = None
        tail_sent = False
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT, trust_env=not _is_local_url(UPSTREAM)) as cli:
                async with cli.stream("POST", f"{UPSTREAM}/v1/chat/completions",
                                      content=raw, headers=headers) as resp:
                    if resp.status_code != 200:
                        payload = (await resp.aread())[:400].decode("utf-8", "replace")
                        yield _sse({"error": {"message": payload}}).encode()
                        yield b"data: [DONE]\n\n"
                        return
                    async for line in resp.aiter_lines():
                        if not line:
                            continue
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            if TAIL and not tail_sent:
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
                        if obj.get("usage"):
                            usage = obj["usage"]
                        if obj.get("timings"):
                            timings = obj["timings"]
                        for ch in obj.get("choices", []):
                            delta = ch.get("delta") or {}
                            piece = (delta.get("content") or "") + (delta.get("reasoning_content") or "")
                            if piece:
                                tokens += 1
                                if ttft is None:
                                    ttft = time.perf_counter() - started
                            if ch.get("finish_reason"):
                                finish = ch["finish_reason"]
                        yield ("data: " + data + "\n\n").encode()
            if not tail_sent and TAIL:
                yield _sse({"choices": [{"index": 0,
                                         "delta": {"content": _tail(
                                             model, time.perf_counter() - started, ttft, tokens,
                                             usage, timings, finish)},
                                         "finish_reason": None}]}).encode()
        except httpx.HTTPError as exc:
            yield _sse({"error": {"message": str(exc)}}).encode()
            yield b"data: [DONE]\n\n"

    return StreamingResponse(relay(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store"})


@app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"])
async def passthrough(path: str, request: Request) -> Any:
    url = f"{UPSTREAM}/{path}"
    headers = {k: v for k, v in request.headers.items()
               if k.lower() not in ("host", "content-length", "connection")}
    raw = await request.body()
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT, trust_env=not _is_local_url(UPSTREAM)) as cli:
            resp = await cli.request(request.method, url, content=raw,
                                     headers=headers, params=request.query_params)
    except httpx.HTTPError as exc:
        return JSONResponse({"detail": str(exc)}, status_code=502)
    ctype = resp.headers.get("content-type", "")
    if ctype.startswith("application/json"):
        try:
            return JSONResponse(resp.json(), status_code=resp.status_code)
        except ValueError:
            pass
    return Response(content=resp.content, status_code=resp.status_code,
                    media_type=ctype or None)
