#!/usr/bin/env python3
"""Transparent measuring proxy for the LibreChat leg of scenario C.

Sits between LibreChat and the Miyori agent, passes requests and the SSE stream
through unchanged, and appends one JSON line per request with timings only.
Bodies, prompts and answers are never logged.

    python tap.py --listen 127.0.0.1:9100 --upstream http://127.0.0.1:9444 \
                  --log tap.jsonl

LibreChat is then pointed at the tap instead of the agent. The difference between
the tap's numbers and the browser's own timings is the UI cost.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import Response, StreamingResponse

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

UPSTREAM = "http://127.0.0.1:9444"
LOG = Path("tap.jsonl")


def _log(record: dict[str, Any]) -> None:
    record["ts"] = round(time.time(), 3)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def is_loopback(host: str) -> bool:
    """Only loopback binds are allowed without an explicit opt-in."""
    return (host or "") in LOOPBACK


def _forward_headers(request: Request) -> dict[str, str]:
    skip = {"host", "content-length", "connection", "accept-encoding"}
    return {k: v for k, v in request.headers.items() if k.lower() not in skip}


@app.get("/healthz")
async def healthz() -> dict:
    return {"ok": True, "upstream": UPSTREAM}


@app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"])
async def passthrough(path: str, request: Request):
    url = f"{UPSTREAM.rstrip('/')}/{path}"
    body = await request.body()
    headers = _forward_headers(request)
    started = time.perf_counter()

    if not path.endswith("chat/completions"):
        async with httpx.AsyncClient(timeout=httpx.Timeout(30, read=1800)) as client:
            resp = await client.request(request.method, url, content=body,
                                        headers=headers, params=request.query_params)
        _log({"path": path, "status": resp.status_code,
              "total_ms": round((time.perf_counter() - started) * 1000, 1)})
        return Response(resp.content, status_code=resp.status_code,
                        media_type=resp.headers.get("content-type", "application/json"))

    model = ""
    stream = False
    try:
        payload = json.loads(body or b"{}")
        model = str(payload.get("model") or "")
        stream = bool(payload.get("stream"))
    except ValueError:
        payload = {}

    if not stream:
        async with httpx.AsyncClient(timeout=httpx.Timeout(30, read=1800)) as client:
            resp = await client.post(url, content=body, headers=headers)
        _log({"path": path, "model": model, "stream": False, "status": resp.status_code,
              "total_ms": round((time.perf_counter() - started) * 1000, 1)})
        return Response(resp.content, status_code=resp.status_code,
                        media_type=resp.headers.get("content-type", "application/json"))

    tokens = 0
    ttft_ms: float | None = None
    usage: dict[str, Any] = {}
    status = 0

    async def relay():
        nonlocal tokens, ttft_ms, usage, status
        async with httpx.AsyncClient(timeout=httpx.Timeout(30, read=1800)) as client:
            async with client.stream("POST", url, content=body, headers=headers) as resp:
                status = resp.status_code
                if resp.status_code != 200:
                    raw = (await resp.aread())[:400]
                    yield raw
                    return
                async for line in resp.aiter_lines():
                    if not line:
                        continue
                    if line.startswith("data:") and line[5:].strip() not in ("", "[DONE]"):
                        try:
                            obj = json.loads(line[5:].strip())
                        except ValueError:
                            obj = {}
                        if isinstance(obj.get("usage"), dict):
                            usage = obj["usage"]
                        for choice in obj.get("choices") or []:
                            delta = choice.get("delta") or {}
                            if delta.get("content"):
                                tokens += 1
                                if ttft_ms is None:
                                    ttft_ms = (time.perf_counter() - started) * 1000
                    yield (line + "\n\n").encode()

    async def logged():
        try:
            async for chunk in relay():
                yield chunk
        finally:
            total = (time.perf_counter() - started) * 1000
            _log({"path": path, "model": model, "stream": True, "status": status,
                  "ttft_ms": round(ttft_ms, 1) if ttft_ms is not None else None,
                  "total_ms": round(total, 1), "content_chunks": tokens,
                  "prompt_tokens": usage.get("prompt_tokens"),
                  "completion_tokens": usage.get("completion_tokens")})

    return StreamingResponse(logged(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store"})


def main() -> None:
    global UPSTREAM, LOG
    parser = argparse.ArgumentParser(description="Miyori measuring tap")
    parser.add_argument("--listen", default="127.0.0.1:9100")
    parser.add_argument("--allow-public", action="store_true",
                        help="bind a non-loopback address (refused by default)")
    parser.add_argument("--upstream", default="http://127.0.0.1:9444")
    parser.add_argument("--log", default="tap.jsonl")
    args = parser.parse_args()
    UPSTREAM = args.upstream.rstrip("/")
    LOG = Path(args.log)
    host, _, port = args.listen.rpartition(":")
    host = host or "127.0.0.1"
    if not is_loopback(host) and not args.allow_public:
        sys.exit("refusing to bind the tap to a non-loopback address; "
                 "pass --allow-public if that is really intended")
    import uvicorn
    uvicorn.run(app, host=host, port=int(port), log_level="warning")


if __name__ == "__main__":
    main()
