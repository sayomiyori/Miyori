"""HTTP front for the agent daemon: sessions, SSE chat, tool trace.

Two entry styles share one loop:
  * `/api/*`  - the bundled browser UI (Basic auth)
  * `/v1/*`   - an OpenAI-compatible endpoint so any chat client can use the
                agent as a model (Bearer or Basic auth)
"""
from __future__ import annotations

import asyncio
import base64
import hmac
import json
import logging
import os
import time
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel

from . import core, status_report, store
from .security import check_csrf

try:
    from models import api as models_api
except ImportError:  # no model catalog installed - run on env only
    models_api = None  # type: ignore[assignment]

HERE = Path(__file__).resolve().parent
USER = os.environ.get("MIYORI_USER", "miyori")
PASS = os.environ.get("MIYORI_PASS", "")


def default_model() -> str:
    return core.default_model()


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
security = HTTPBasic(auto_error=False)


def auth(request: Request, cred: HTTPBasicCredentials | None = Depends(security)) -> str:
    if not PASS:
        raise HTTPException(503, "password is not configured")
    if cred is None or not (hmac.compare_digest(cred.username.encode(), USER.encode())
                            and hmac.compare_digest(cred.password.encode(), PASS.encode())):
        raise HTTPException(401, "auth required", headers={"WWW-Authenticate": "Basic"})
    check_csrf(request)
    return cred.username


class ChatIn(BaseModel):
    text: str
    session_id: str | None = None
    model: str | None = None


def auth_openai(request: Request) -> str:
    """Bearer for API clients, Basic for the browser and curl users.

    Bearer is an explicit credential typed by the client, so it is not subject
    to CSRF. Basic is ambient: the browser replays it, so a state-changing
    request must also carry the CSRF header.
    """
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        token = header[7:].strip()
        if PASS and hmac.compare_digest(token.encode(), PASS.encode()):
            return "api"
        raise HTTPException(401, "bad token")
    basic = request.headers.get("authorization", "")
    if basic.lower().startswith("basic "):
        try:
            raw = base64.b64decode(basic[6:]).decode("utf-8", "replace")
            user, _, password = raw.partition(":")
        except (ValueError, TypeError):
            raise HTTPException(401, "bad basic") from None
        if (hmac.compare_digest(user.encode(), USER.encode())
                and hmac.compare_digest(password.encode(), PASS.encode())):
            check_csrf(request)
            return user
    raise HTTPException(401, "auth required", headers={"WWW-Authenticate": "Basic"})


AGENT_MODEL_ID = os.environ.get("MIYORI_AGENT_MODEL_ID", "miyori-agent")
log = logging.getLogger("agent")

# Show tool calls inline in the OpenAI stream (chat clients cannot render the
# native event feed). 0 hides them, 1 shows them.
TOOL_NOTES = os.environ.get("MIYORI_TOOL_NOTES", "0") not in ("0", "false", "no")


@app.get("/healthz")
async def healthz() -> dict:
    return {"ok": True, "model": core.default_model()}


@app.get("/v1/models")
async def v1_models(request: Request) -> JSONResponse:
    auth_openai(request)
    return JSONResponse({"object": "list", "data": [{
        "id": AGENT_MODEL_ID, "object": "model", "created": 0,
        "owned_by": "miyori", "name": "Miyori Agent"}, {
        "id": status_report.MODEL_ID, "object": "model", "created": 0,
        "owned_by": "miyori", "name": "Miyori Host Report"}]})


@app.post("/v1/chat/completions")
async def v1_chat(request: Request) -> StreamingResponse:
    auth_openai(request)
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(400, "bad json") from None
    if body.get("model") == status_report.MODEL_ID:
        return await status_report.completion(bool(body.get("stream")))
    messages = body.get("messages") or []
    history: list[dict] = []
    text = ""
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        role = msg.get("role")
        content = msg.get("content")
        if isinstance(content, list):
            content = "\n".join(p.get("text", "") for p in content if isinstance(p, dict))
        if not isinstance(content, str):
            continue
        if role in ("user", "assistant"):
            if role == "user":
                text = content
                history.append({"role": "user", "content": content})
            else:
                history.append({"role": "assistant", "content": content})
    history = history[:-1] if history and history[-1].get("role") == "user" else history
    if not text.strip():
        raise HTTPException(400, "no user message")

    sid = store.new_session(default_model())
    stream = bool(body.get("stream"))
    queue: asyncio.Queue[dict | None] = asyncio.Queue()

    async def emit(event: dict) -> None:
        await queue.put(event)

    async def worker() -> None:
        try:
            await core.run_turn(sid, text, emit, default_model(), history)
        except Exception as exc:
            log.exception("agent turn failed (v1)")
            await queue.put({"type": "error", "text": f"{type(exc).__name__}: {exc}"})
        finally:
            await queue.put(None)

    asyncio.create_task(worker())
    created = int(time.time())
    cid = "chatcmpl-" + sid

    if not stream:
        final = ""
        while True:
            item = await queue.get()
            if item is None:
                break
            if item["type"] in ("assistant", "done"):
                final = item.get("text") or final
            elif item["type"] == "error":
                final = final or f"error: {item.get('text')}"
        return JSONResponse({"id": cid, "object": "chat.completion", "created": created,
                             "model": AGENT_MODEL_ID,
                             "choices": [{"index": 0, "finish_reason": "stop",
                                          "message": {"role": "assistant", "content": final}}]})

    async def events():
        def chunk(delta: dict, finish: str | None = None) -> str:
            payload = {"id": cid, "object": "chat.completion.chunk", "created": created,
                       "model": AGENT_MODEL_ID,
                       "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
            return "data: " + json.dumps(payload, ensure_ascii=False) + "\n\n"

        yield chunk({"role": "assistant", "content": ""})
        while True:
            item = await queue.get()
            if item is None:
                break
            kind = item["type"]
            if kind == "tool":
                if TOOL_NOTES:
                    note = f"\n⚙ {item['name']}: {json.dumps(item['args'], ensure_ascii=False)[:300]}\n"
                    yield chunk({"content": note})
            elif kind == "assistant":
                yield chunk({"content": item["text"]})
            elif kind == "error":
                yield chunk({"content": f"\nerror: {item['text']}"})
        yield chunk({}, "stop")
        yield "data: [DONE]\n\n"

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store"})


@app.get("/", response_class=HTMLResponse)
async def index(_: str = Depends(auth)) -> HTMLResponse:
    return HTMLResponse((HERE / "ui.html").read_text(encoding="utf-8"))


@app.get("/api/mcp")
async def api_mcp(_: str = Depends(auth)) -> JSONResponse:
    info = await core.init_mcp()
    names = sorted(n for n in core.tools.REGISTRY if n.startswith("mcp__"))
    return JSONResponse({**info, "tools": names})


@app.get("/api/sessions")
async def api_sessions(_: str = Depends(auth)) -> JSONResponse:
    return JSONResponse({"sessions": store.sessions()})


@app.post("/api/sessions")
async def api_new(_: str = Depends(auth), model: str = "") -> JSONResponse:
    return JSONResponse({"id": store.new_session(model or default_model())})


@app.delete("/api/sessions/{sid}")
async def api_drop(sid: str, _: str = Depends(auth)) -> JSONResponse:
    store.drop(sid)
    return JSONResponse({"ok": True})


@app.get("/api/sessions/{sid}/messages")
async def api_msgs(sid: str, _: str = Depends(auth)) -> JSONResponse:
    return JSONResponse({"messages": store.messages(sid)})


@app.post("/api/chat")
async def api_chat(body: ChatIn, _: str = Depends(auth)) -> StreamingResponse:
    sid = body.session_id or store.new_session(body.model or default_model())
    if not body.text.strip():
        raise HTTPException(400, "empty request")
    queue: asyncio.Queue[dict | None] = asyncio.Queue()

    async def emit(event: dict) -> None:
        await queue.put(event)

    async def worker() -> None:
        try:
            await core.run_turn(sid, body.text, emit, body.model)
        except Exception as exc:  # the daemon must stay up
            log.exception("agent turn failed (native)")
            await queue.put({"type": "error", "text": f"{type(exc).__name__}: {exc}"})
        finally:
            await queue.put(None)

    task = asyncio.create_task(worker())

    async def events():
        yield "data: " + json.dumps({"type": "session", "id": sid}, ensure_ascii=False) + "\n\n"
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                yield "data: " + json.dumps(item, ensure_ascii=False) + "\n\n"
        finally:
            if not task.done():
                task.cancel()
        yield "data: " + json.dumps({"type": "eof"}) + "\n\n"

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store",
                                      "X-Accel-Buffering": "no"})


if models_api is not None:
    app.include_router(models_api.router, dependencies=[Depends(auth)])
