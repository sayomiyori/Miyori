"""HTTP front for the agent daemon: sessions, SSE chat, accounts, project workspaces & orchestrator APIs.

Two entry styles share one loop:
  * `/api/*`  - the bundled / Next.js PWA UI (HttpOnly cookie or HTTP Basic auth)
  * `/v1/*`   - an OpenAI-compatible endpoint so any chat client can use the
                agent as a model (Bearer or Basic auth)
"""
from __future__ import annotations

import asyncio
import base64
import binascii
from collections import Counter
from contextlib import asynccontextmanager, suppress
import hashlib
import hmac
import inspect
import json
import logging
import math
import mimetypes
import os
import re
import shutil
import threading
import time
import uuid
import weakref
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

import anyio
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, Field

from . import core, ctx_index as ctx_index_mod, devices as devices_mod, doc_ingest as doc_ingest_mod, mcp as mcp_mod, memory_graph as memory_graph_mod, observability, office_preview, prompts as prompts_mod, providers as providers_mod, security as security_mod, status_report, store, telemetry as telemetry_mod, temporal_bridge, voice as voice_mod, workflows as workflows_mod
from . import eis_catalog
from .security import auth_limiter, check_csrf

try:
    from models import api as models_api
except ImportError:  # no model catalog installed - run on env only
    models_api = None  # type: ignore[assignment]

HERE = Path(__file__).resolve().parent
USER = os.environ.get("MIYORI_USER", "miyori")
PASS = os.environ.get("MIYORI_PASS", "")
COOKIE_NAME = "miyori_session"
_EPHEMERAL_PREVIEW_SECRET = os.urandom(24).hex()
SSE_KEEPALIVE_S = 15.0


def default_model() -> str:
    return core.default_model()


log = logging.getLogger("miyori.agent")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    recovered = store.recover_interrupted_turns()
    if recovered:
        log.warning("recovered %d stale in-flight turns as interrupted", recovered)
    recovered_wf = workflows_mod.recover_interrupted_workflows()
    if recovered_wf:
        log.warning("recovered %d stale running workflows/steps as paused", recovered_wf)
    try:
        pruned = await asyncio.to_thread(store.prune_old_records)
        if any(pruned.values()):
            log.info("pruned expired service records: %s", pruned)
    except Exception as exc:
        log.warning("startup retention prune failed: %s", exc)

    async def _retention_loop() -> None:
        while True:
            await asyncio.sleep(6 * 3600)
            try:
                pruned_bg = await asyncio.to_thread(store.prune_old_records)
                if any(pruned_bg.values()):
                    log.info("periodic retention prune removed: %s", pruned_bg)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("periodic retention prune failed: %s", exc)

    retention_task = asyncio.create_task(_retention_loop())
    try:
        yield
    finally:
        retention_task.cancel()
        with suppress(asyncio.CancelledError):
            await retention_task
        await core.cancel_all_active_turns()
        await core.shutdown_http_clients()
        await providers_mod.shutdown_http_clients()
        ctx_index_mod.shutdown_http_clients()
        core.shutdown_mcp()
        core._shutdown_tool_pool()


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
security = HTTPBasic(auto_error=False)


@app.middleware("http")
async def _traceparent_middleware(request: Request, call_next):
    tok, ctx = observability.set_trace_context(request.headers.get("traceparent"))
    try:
        response = await call_next(request)
    finally:
        observability.reset_trace_context(tok)
    response.headers.setdefault("traceparent", ctx["traceparent"])
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault(
        "Permissions-Policy",
        "camera=(), geolocation=(), payment=(), usb=(), microphone=(self)",
    )
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    if "content-security-policy" not in response.headers:
        response.headers.setdefault("Content-Security-Policy", "frame-ancestors 'self'")
    path = request.url.path or ""
    if path.startswith("/api/") or path.startswith("/v1/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


def _is_https(request: Request) -> bool:
    override = os.environ.get("MIYORI_COOKIE_SECURE", "").strip().lower()
    if override in ("1", "true", "yes", "on"):
        return True
    if override in ("0", "false", "no", "off"):
        return False
    if request.url.scheme == "https":
        return True
    client = getattr(request, "client", None)
    host = (getattr(client, "host", None) or "").strip().lower()
    if security_mod._is_loopback_host(host):
        raw_vals = security_mod._header_values(request.headers, "x-forwarded-proto")
        parts = ",".join(raw_vals).split(",") if raw_vals else []
        for part in reversed(parts):
            val = part.strip().lower()
            if val in ("https", "http"):
                return val == "https"
    return False


def _unauthorized(request: Request) -> HTTPException:
    # Browser SPA XHR requests send X-Miyori-Request so our custom Russian login screen handles 401
    # cleanly instead of triggering the OS native HTTP Basic popup.
    if request.headers.get("x-miyori-request"):
        return HTTPException(401, "auth required")
    return HTTPException(401, "auth required", headers={"WWW-Authenticate": "Basic"})


def auth_info(request: Request, cred: HTTPBasicCredentials | None = Depends(security)) -> dict[str, Any]:
    if not PASS:
        raise HTTPException(503, "password is not configured")
    tok = request.cookies.get(COOKIE_NAME) or ""
    if tok:
        user_obj = store.resolve_auth_user(tok, admin_user=USER, include_prefs=False)
        if user_obj is not None:
            check_csrf(request)
            return user_obj
    if cred is not None:
        auth_limiter.check(request, cred.username)
        user_obj = store.verify_user_credentials(cred.username, cred.password, admin_user=USER, admin_pass=PASS)
        if user_obj is not None:
            auth_limiter.record_success(request, cred.username)
            check_csrf(request)
            return user_obj
        auth_limiter.record_failure(request, cred.username)
    raise _unauthorized(request)


def _require_reader(user: str) -> None:
    if eis_catalog.enabled() and not eis_catalog.reader_token(user):
        raise HTTPException(403, "EIS employee authorization required")


def auth_info_checked(info: dict[str, Any] = Depends(auth_info)) -> dict[str, Any]:
    _require_reader(str(info["username"]))
    return info


def auth(info: dict[str, Any] = Depends(auth_info)) -> str:
    user = str(info["username"])
    _require_reader(user)
    return user


def _is_admin(info: dict[str, Any]) -> bool:
    return info.get("role") == "admin" or info.get("username") == USER


def _require_admin(info: dict[str, Any]) -> None:
    if not _is_admin(info):
        raise HTTPException(403, "admin permission required")


def _allow_legacy(user: str) -> bool:
    return user == USER


class LoginIn(BaseModel):
    username: str
    password: str


class PasswordChangeIn(BaseModel):
    current_password: str
    new_password: str


class UserCreateIn(BaseModel):
    username: str
    password: str
    display_name: str = ""
    role: str = "member"


class UserPrefsIn(BaseModel):
    prefs: dict[str, Any] = Field(default_factory=dict)


class ChatIn(BaseModel):
    text: str
    session_id: str | None = None
    model: str | None = None
    project_id: str | None = None
    tone: str | None = None
    custom_tone: str | None = None
    images: list[str] = Field(default_factory=list)
    attachments: list[dict[str, Any]] = Field(default_factory=list)
    auto_compact: bool = True
    thinking: bool | None = None
    effort: str | None = None
    traits: dict[str, str] | None = None
    use_orchestrator: bool = False
    orchestrator_model: str | None = None
    agent_mode: str = ""
    worker_model: str | None = None
    review_model: str | None = None
    auto_review_trigger: str = "after_edits"
    auto_review_max_rounds: int = 2
    ephemeral: bool = False
    cancel_on_disconnect: bool = False
    history: list[dict[str, Any]] | None = None
    about_user: str = ""
    memory_enabled: bool = True
    auto_extract_memory: bool = True
    temperature: float | None = None
    top_p: float | None = None
    max_steps: int | None = None
    cache_prompt: bool = True
    auto_compact_threshold: float | None = None
    ctx_externalize_chars: int | None = None
    permission_mode: str = "auto"
    disabled_tools: list[str] = Field(default_factory=list)
    account_profile: str = "auto"
    model_prompts: dict[str, str] = Field(default_factory=dict)


class PromptDefaultsIn(BaseModel):
    account_prompts: dict[str, str] | None = None
    model_prompts: dict[str, str] | None = None


class ToggleIn(BaseModel):
    enabled: bool = True


class SkillIn(BaseModel):
    name: str
    description: str = ""
    body: str


class SkillRollbackIn(BaseModel):
    rev: str


class ProjectIn(BaseModel):
    name: str
    description: str = ""
    instructions: str = ""
    tone: str = "balanced"
    kind: str = "local"
    workspace_path: str = ""
    ssh_host: str = ""
    create_dir: bool = True
    skip_workspace: bool = False


class ProjectPatch(BaseModel):
    name: str | None = None
    description: str | None = None
    instructions: str | None = None
    tone: str | None = None
    kind: str | None = None
    workspace_path: str | None = None
    ssh_host: str | None = None


class MkdirIn(BaseModel):
    path: str
    kind: str = "local"
    ssh_host: str = ""


class WorkspaceFileSaveIn(BaseModel):
    path: str
    content: str


class MemoryIn(BaseModel):
    content: str
    scope: str = "global"
    category: str = "general"


class MemoryPatch(BaseModel):
    content: str | None = None
    enabled: bool | None = None
    scope: str | None = None
    category: str | None = None


class MemoryGraphFactIn(BaseModel):
    subject: str
    predicate: str
    object_value: str
    citation: str = ""
    subject_kind: str = "concept"
    confidence: float = 1.0
    valid_from: float | None = None
    supersede: bool = True


class SessionPatch(BaseModel):
    title: str | None = None
    project_id: str | None = None
    tone: str | None = None


class ApprovalDecisionIn(BaseModel):
    decision: str
    reason: str = ""


class MediaGenIn(BaseModel):
    mode: str = "image"  # image | edit | video | upscale
    prompt: str = ""
    negative_prompt: str = ""
    width: int = 1024
    height: int = 1024
    steps: int = 0
    seed: int = -1
    source_image: str = ""
    model: str = ""
    frames: int = 39
    scale: int = 2
    variants: int = 1
    restore_blurry: bool = False


class StudioFlowIn(BaseModel):
    source_images: list[str]
    track: str = "dat2_iclight_studio"
    target_size: int = 2048
    matting: str = "birefnet"
    auto_level: bool = True
    light_mix: float = 0.45
    occupancy: float = 0.82
    add_contact_shadow: bool = True
    creativity: int = 2


class ProviderIn(BaseModel):
    id: str = ""
    kind: str = "custom"
    label: str = ""
    base: str | None = None
    protocol: str | None = None
    api_key: str | None = None
    clear_key: bool = False
    models: list[str] | str | None = None
    enabled: bool | None = None
    context_max: int | None = None


class OrchestratorIn(BaseModel):
    model: str = ""
    enabled: bool = False


class ReviewModelIn(BaseModel):
    model: str = ""


class DevicePairStartIn(BaseModel):
    name_hint: str = ""
    ttl_s: int = 600


class DevicePairCompleteIn(BaseModel):
    code: str
    name: str = ""
    platform: str = ""
    root_path: str = ""
    capabilities: list[str] = Field(default_factory=list)


class DeviceReplyIn(BaseModel):
    ok: bool = True
    result: Any = None
    error: str = ""


class WorkflowCreateIn(BaseModel):
    title: str = "Workflow"
    session_id: str = ""
    max_concurrency: int = 3
    steps: list[dict[str, Any]] = Field(default_factory=list)
    state: dict[str, Any] = Field(default_factory=dict)


def _token_rate_key(prefix: str, raw_token: str) -> str:
    clean = (raw_token or "").strip()
    if not clean:
        return f"tok:{prefix}:missing"
    return f"tok:{prefix}:{hashlib.sha256(clean.encode('utf-8')).hexdigest()[:12]}"


def _verify_env_bearer_pass(token: str) -> bool:
    if not PASS or not token:
        return False
    if store.user_has_password_hash(USER):
        return False
    return hmac.compare_digest(token.encode(), PASS.encode())


def auth_openai(request: Request) -> str:
    """Bearer for API clients, Basic for the browser and curl users."""
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        token = header[7:].strip()
        rate_key = _token_rate_key("api", token)
        auth_limiter.check(request, rate_key)
        if _verify_env_bearer_pass(token):
            auth_limiter.record_success(request, rate_key)
            return "api"
        auth_limiter.record_failure(request, rate_key)
        raise HTTPException(401, "bad token")
    basic = request.headers.get("authorization", "")
    if basic.lower().startswith("basic "):
        try:
            raw = base64.b64decode(basic[6:]).decode("utf-8", "replace")
            user, _, password = raw.partition(":")
        except (ValueError, TypeError):
            auth_limiter.check(request, "tok:basic:malformed")
            auth_limiter.record_failure(request, "tok:basic:malformed")
            raise HTTPException(401, "bad basic") from None
        auth_limiter.check(request, user)
        verified = store.verify_user_credentials(user, password, admin_user=USER, admin_pass=PASS)
        if verified is not None:
            auth_limiter.record_success(request, user)
            check_csrf(request)
            return str(verified["username"])
        auth_limiter.record_failure(request, user)
    raise HTTPException(401, "auth required", headers={"WWW-Authenticate": "Basic"})


AGENT_MODEL_ID = os.environ.get("MIYORI_AGENT_MODEL_ID", "miyori-agent")
TOOL_NOTES = os.environ.get("MIYORI_TOOL_NOTES", "0") not in ("0", "false", "no")


def _preview_secret() -> bytes:
    seed = PASS or _EPHEMERAL_PREVIEW_SECRET
    return hashlib.sha256(f"{seed}:miyori-preview-v1".encode("utf-8")).digest()


def _sign_preview_token(scope_key: str, ttl_seconds: int = 3600) -> str:
    exp = int(time.time()) + ttl_seconds
    sig = hmac.new(_preview_secret(), f"{scope_key}:{exp}".encode("utf-8"), hashlib.sha256).hexdigest()[:28]
    return f"{exp}.{sig}"


def _verify_preview_token(scope_key: str, token: str) -> bool:
    exp_s, sep, sig = (token or "").partition(".")
    if not sep or not exp_s.isdigit() or not sig:
        return False
    if int(exp_s) < int(time.time()):
        return False
    expected = hmac.new(_preview_secret(), f"{scope_key}:{exp_s}".encode("utf-8"), hashlib.sha256).hexdigest()[:28]
    return hmac.compare_digest(sig, expected)


def _user_media_dir(user: str) -> Path:
    if user == USER or not user or (store.get_user_public(user, admin_user=USER) or {}).get("role") == "admin":
        return (core.WORKSPACE / "media").resolve()
    return (core.WORKSPACE / "users" / user / "media").resolve()


async def _read_body_capped(request: Request, max_bytes: int, label: str = "payload") -> bytes:
    """Read request body incrementally with early Content-Length and streaming size caps."""
    raw_cl = (request.headers.get("content-length") or "").strip()
    if raw_cl.isascii() and raw_cl.isdigit() and int(raw_cl) > max_bytes:
        raise HTTPException(413, f"{label} exceeds {max_bytes // (1024 * 1024)} MB limit")
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        if not chunk:
            continue
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(413, f"{label} exceeds {max_bytes // (1024 * 1024)} MB limit")
        chunks.append(chunk)
    return b"".join(chunks)


def _attachment_disposition(fname: str) -> str:
    clean = (fname or "file.bin").replace("\r", "").replace("\n", "").replace('"', "_")
    stem, dot, ext = clean.rpartition(".")
    ascii_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem if dot else clean).strip("_.") or "file"
    ascii_ext = re.sub(r"[^A-Za-z0-9]+", "", ext) if dot else ""
    ascii_fallback = f"{ascii_stem}.{ascii_ext}" if ascii_ext else ascii_stem
    return f'attachment; filename="{ascii_fallback}"; filename*=UTF-8\'\'{quote(clean, safe="")}'


def _user_default_workspace(user: str) -> Path:
    if user == USER or not user or store.get_user_public(user, admin_user=USER).get("role") == "admin":
        return core.WORKSPACE.resolve()
    ws = (core.WORKSPACE / "users" / user / "scratch").resolve()
    ws.mkdir(parents=True, exist_ok=True)
    return ws


@app.get("/healthz")
async def healthz() -> dict:
    return {"ok": True, "model": core.default_model()}


def _bg_worker_base() -> str:
    return (os.environ.get("MIYORI_BG_WORKER_URL") or "http://127.0.0.1:8189").strip().rstrip("/")


@app.get("/api/eis/status")
async def api_eis_status(model: str = "", _user: str = Depends(auth)) -> JSONResponse:
    """Read-only readiness for the selected local model and the photo worker."""
    model_ok, photo = await asyncio.gather(
        eis_catalog.model_ready(model), eis_catalog.probe(_bg_worker_base(), "/health"),
    )
    # The worker loads weights on demand. A cold worker can still accept work.
    return JSONResponse({"model": model_ok, "photos": None if photo is None else photo.get("ok") is True},
                        headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------- auth & users

def _web_user(info: dict[str, Any]) -> dict[str, Any]:
    if eis_catalog.enabled() and eis_catalog.reader_token(info["username"]):
        return {**info, "eis_catalog": eis_catalog.catalog_url()}
    return info


@app.post("/api/auth/login")
async def api_login(body: LoginIn, request: Request, response: Response) -> JSONResponse:
    if not PASS:
        raise HTTPException(503, "password is not configured")
    check_csrf(request)
    auth_limiter.check(request, body.username)
    user_obj = await asyncio.to_thread(
        store.verify_user_credentials,
        body.username,
        body.password,
        admin_user=USER,
        admin_pass=PASS,
    )
    if user_obj is None:
        auth_limiter.record_failure(request, body.username)
        raise HTTPException(401, "invalid username or password")
    auth_limiter.record_success(request, body.username)
    tok = store.issue_auth_token(str(user_obj["username"]))
    resp = JSONResponse({"ok": True, "user": _web_user(user_obj)})
    resp.set_cookie(
        key=COOKIE_NAME,
        value=tok,
        httponly=True,
        samesite="lax",
        secure=_is_https(request),
        path="/",
        max_age=30 * 86400,
    )
    return resp


@app.post("/api/auth/logout")
async def api_logout(request: Request) -> JSONResponse:
    check_csrf(request)
    tok = request.cookies.get(COOKIE_NAME) or ""
    if tok:
        store.revoke_auth_token(tok)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE_NAME, path="/")
    return resp


@app.get("/api/auth/me")
async def api_me(request: Request, info: dict[str, Any] = Depends(auth_info)) -> JSONResponse:
    if request.cookies.get(COOKIE_NAME) and not info.get("prefs"):
        prefs = await asyncio.to_thread(store.get_user_prefs, str(info["username"]))
        info = {**info, "prefs": prefs}
    return JSONResponse({"user": _web_user(info)})


@app.put("/api/auth/prefs")
async def api_save_prefs(body: UserPrefsIn, info: dict[str, Any] = Depends(auth_info)) -> JSONResponse:
    saved = store.set_user_prefs(str(info["username"]), body.prefs, role_hint=str(info.get("role") or "member"))
    return JSONResponse({"ok": True, "prefs": saved})


@app.post("/api/auth/password")
async def api_change_password(
    request: Request,
    body: PasswordChangeIn,
    info: dict[str, Any] = Depends(auth_info),
) -> JSONResponse:
    uname = str(info["username"])
    if uname == USER and not store.user_has_password_hash(USER):
        raise HTTPException(400, "env bootstrap admin password is changed in config/miyori.env")
    auth_limiter.check(request, uname)
    verified = await asyncio.to_thread(
        store.verify_user_credentials,
        uname,
        body.current_password,
        admin_user=USER,
        admin_pass=PASS,
    )
    if verified is None:
        auth_limiter.record_failure(request, uname)
        raise HTTPException(400, "current password is incorrect")
    auth_limiter.record_success(request, uname)
    if len(body.new_password or "") < 8:
        raise HTTPException(400, "password must be at least 8 characters")
    try:
        ok = await asyncio.to_thread(store.update_user_password, uname, body.new_password)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    resp = JSONResponse({"ok": ok})
    if ok and request.cookies.get(COOKIE_NAME):
        fresh_tok = store.issue_auth_token(uname)
        resp.set_cookie(
            key=COOKIE_NAME,
            value=fresh_tok,
            httponly=True,
            samesite="lax",
            secure=_is_https(request),
            path="/",
            max_age=30 * 86400,
        )
    return resp


@app.get("/api/users")
async def api_users(info: dict[str, Any] = Depends(auth_info)) -> JSONResponse:
    _require_admin(info)
    db_users = store.list_users()
    if not any(u["username"] == USER for u in db_users):
        db_users.insert(0, {"username": USER, "role": "admin", "display_name": USER, "created": 0, "updated": 0})
    return JSONResponse({"users": db_users})


@app.post("/api/users")
async def api_create_user(body: UserCreateIn, info: dict[str, Any] = Depends(auth_info)) -> JSONResponse:
    _require_admin(info)
    if body.username.strip() == USER:
        raise HTTPException(400, "cannot overwrite bootstrap admin")
    if len(body.password or "") < 8:
        raise HTTPException(400, "password must be at least 8 characters")
    try:
        created = await asyncio.to_thread(
            store.create_user,
            body.username,
            body.password,
            role=body.role,
            display_name=body.display_name,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return JSONResponse({"user": created})


@app.delete("/api/users/{username}")
async def api_delete_user(username: str, info: dict[str, Any] = Depends(auth_info)) -> JSONResponse:
    _require_admin(info)
    if username == USER:
        raise HTTPException(400, "cannot delete bootstrap admin")
    # 1. Atomically revoke credentials, auth sessions, and pairing codes first so no new
    # turns or device pairings can start while active turns drain.
    revoked = await asyncio.to_thread(store.revoke_user_account, username)
    if not revoked:
        raise HTTPException(404, "user not found")
    await asyncio.to_thread(devices_mod.purge_owner_devices, username)
    # 2. Cooperatively cancel and wait for in-flight turns before purging data/files.
    await core.cancel_owner_turns_and_wait(owner=username, allow_legacy=False, timeout=5.0)

    # 3. Purge remaining SQLite rows, devices, Context Vault chunks, and workspace dirs.
    def _purge_deleted_user() -> None:
        store.purge_owner_data(username)
        devices_mod.purge_owner_devices(username)
        ctx_index_mod.purge(username)
        if store._VALID_USER_RE.fullmatch(username):
            ws_root = core.WORKSPACE.resolve()
            for rel_parent in ("users", "projects"):
                target_dir = (ws_root / rel_parent / username).resolve()
                if ws_root in target_dir.parents and target_dir.is_dir():
                    shutil.rmtree(target_dir, ignore_errors=True)

    await asyncio.to_thread(_purge_deleted_user)
    return JSONResponse({"ok": True})


# ---------------------------------------------------------------- OpenAI v1 front

@app.get("/v1/models")
async def v1_models(request: Request) -> JSONResponse:
    caller = await asyncio.to_thread(auth_openai, request)
    owner = USER if caller == "api" else caller
    _require_reader(owner)
    return JSONResponse({"object": "list", "data": [{
        "id": AGENT_MODEL_ID, "object": "model", "created": 0,
        "owned_by": "miyori", "name": "Miyori Agent"}, {
        "id": status_report.MODEL_ID, "object": "model", "created": 0,
        "owned_by": "miyori", "name": "Miyori Host Report"}]})


_MAX_V1_IMAGES = 16


def _normalize_content(
    content: object,
    user: str = "",
    *,
    image_counter: list[int] | None = None,
) -> tuple[str, str | list[dict] | None]:
    """Extract plain text for storage while preserving and validating multimodal image_url blocks."""
    if isinstance(content, str):
        return content, content
    if isinstance(content, list):
        texts: list[str] = []
        parts: list[dict] = []
        has_image = False
        for part in content:
            if not isinstance(part, dict):
                continue
            ptype = part.get("type")
            if ptype == "image_url" and isinstance(part.get("image_url"), dict):
                url = part["image_url"].get("url")
                if isinstance(url, str) and url:
                    if image_counter is not None:
                        image_counter[0] += 1
                        if image_counter[0] > _MAX_V1_IMAGES:
                            raise HTTPException(400, f"request cannot exceed {_MAX_V1_IMAGES} images")
                    hydrated = _hydrate_chat_image_url(url, user)
                    has_image = True
                    img = {"url": hydrated}
                    if part["image_url"].get("detail"):
                        img["detail"] = str(part["image_url"]["detail"])
                    parts.append({"type": "image_url", "image_url": img})
            elif isinstance(part.get("text"), str):
                texts.append(part["text"])
                parts.append({"type": "text", "text": part["text"]})
        plain = "\n".join(texts)
        return plain, (parts if has_image else plain)
    return "", None


_MAX_V1_CHAT_BYTES = 24 * 1024 * 1024
_MAX_V1_MESSAGES = 500
_MAX_CHAT_TEXT_CHARS = 2_500_000


@app.post("/v1/chat/completions")
async def v1_chat(request: Request) -> StreamingResponse:
    caller = await asyncio.to_thread(auth_openai, request)
    raw_body = await _read_body_capped(request, _MAX_V1_CHAT_BYTES, label="chat payload")
    try:
        body = json.loads(raw_body or b"{}")
    except ValueError:
        raise HTTPException(400, "bad json") from None
    if not isinstance(body, dict):
        raise HTTPException(400, "bad json")
    if body.get("model") == status_report.MODEL_ID:
        return await status_report.completion(bool(body.get("stream")))
    owner = USER if caller == "api" else caller
    _require_reader(owner)
    allow_leg = _allow_legacy(owner)
    messages = body.get("messages") or []
    if not isinstance(messages, list):
        raise HTTPException(400, "messages must be a list")
    if len(messages) > _MAX_V1_MESSAGES:
        raise HTTPException(400, f"messages cannot exceed {_MAX_V1_MESSAGES} items")
    history: list[dict] = []
    text = ""
    last_user_content: str | list[dict] | None = None
    img_counter = [0]
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        role = msg.get("role")
        plain, normalized = await asyncio.to_thread(
            _normalize_content, msg.get("content"), user=owner, image_counter=img_counter
        )
        if normalized is None:
            continue
        if role in ("user", "assistant"):
            if role == "user":
                text = plain
                last_user_content = normalized
                history.append({"role": "user", "content": normalized})
            else:
                history.append({"role": "assistant", "content": normalized})
    history = history[:-1] if history and history[-1].get("role") == "user" else history
    has_images = isinstance(last_user_content, list) and any(
        p.get("type") == "image_url" for p in last_user_content
    )
    if not text.strip() and not has_images:
        raise HTTPException(400, "no user message")

    req_sid = (request.headers.get("x-miyori-session-id") or str(body.get("session_id") or "")).strip()
    if req_sid:
        try:
            sid = store.ensure_session(req_sid, default_model(), owner=owner, allow_legacy=allow_leg)
        except PermissionError:
            raise HTTPException(404, "session not found") from None
    else:
        sid = store.new_session(default_model(), owner=owner)
    store_text = text if text.strip() else "[image]"
    stream = bool(body.get("stream"))
    stream_opts = body.get("stream_options")
    include_usage = bool(isinstance(stream_opts, dict) and stream_opts.get("include_usage"))
    queue: asyncio.Queue[dict | None] = asyncio.Queue()
    stream_open = True

    async def emit(event: dict) -> None:
        if stream_open:
            await queue.put(event)

    tid = "turn_" + os.urandom(6).hex()
    turn_owner = owner
    cancel_ev = core.register_turn(tid, sid, owner=turn_owner, allow_legacy=allow_leg)

    async def worker() -> None:
        try:
            sig_params = inspect.signature(core.run_turn).parameters
            has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig_params.values())
            extra_kw: dict[str, Any] = {}
            if "owner" in sig_params or has_varkw:
                extra_kw["owner"] = owner
                extra_kw["admin_user"] = USER
            if "turn_id" in sig_params or has_varkw:
                extra_kw["turn_id"] = tid
                extra_kw["cancel_event"] = cancel_ev
            await core.run_turn(
                sid, store_text, emit, default_model(), history, user_content=last_user_content,
                **extra_kw,
            )
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            log.exception("agent turn failed (v1)")
            await queue.put({"type": "error", "text": f"{type(exc).__name__}: {exc}"})
        finally:
            core.unregister_turn(tid)
            await queue.put(None)

    task = asyncio.create_task(worker())
    task.add_done_callback(lambda _t: (core.unregister_turn(tid), queue.put_nowait(None)))
    core.bind_turn_task(tid, task)
    created = int(time.time())
    cid = "chatcmpl-" + sid

    async def _cleanup_stream_task() -> None:
        await _cleanup_turn_task(task, cancel_ev)

    def _norm_usage(raw_u: dict[str, Any]) -> dict[str, int]:
        pt = int(raw_u.get("prompt_tokens") or 0)
        ct = int(raw_u.get("completion_tokens") or 0)
        tt = int(raw_u.get("total_tokens") or (pt + ct))
        return {"prompt_tokens": pt, "completion_tokens": ct, "total_tokens": tt}

    def _turn_error(item: dict) -> tuple[int, dict]:
        # Provider exception text can contain raw response bodies.
        if item["type"] == "cancelled":
            return 409, {"error": {"code": "turn_cancelled", "type": "invalid_request_error",
                                   "message": "The turn was cancelled before completion."}}
        if str(item.get("text", "")).startswith("context_exceeds_model_limit"):
            return 400, {"error": {"code": "context_exceeds_model_limit", "type": "invalid_request_error",
                                   "message": "The request exceeds the model context limit."}}
        return 502, {"error": {"code": "turn_failed", "type": "server_error",
                               "message": "The agent could not complete this turn."}}

    if not stream:
        final = ""
        failure = None
        final_usage: dict[str, Any] = {}
        try:
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=0.5)
                except asyncio.TimeoutError:
                    if await request.is_disconnected():
                        cancel_ev.set()
                        break
                    continue
                if item is None:
                    break
                if item["type"] in ("assistant", "done"):
                    final = item.get("text") or final
                    if isinstance(item.get("usage"), dict) and item["usage"]:
                        final_usage = item["usage"]
                elif item["type"] in ("error", "cancelled") and failure is None:
                    failure = _turn_error(item)
        finally:
            await _cleanup_stream_task()
        if failure is not None:
            status, payload = failure
            return JSONResponse(payload, status_code=status)
        return JSONResponse({"id": cid, "object": "chat.completion", "created": created,
                             "model": AGENT_MODEL_ID,
                             "choices": [{"index": 0, "finish_reason": "stop",
                                          "message": {"role": "assistant", "content": final}}],
                             "usage": _norm_usage(final_usage)})

    async def events():
        nonlocal stream_open
        def chunk(delta: dict, finish: str | None = None) -> str:
            payload = {"id": cid, "object": "chat.completion.chunk", "created": created,
                       "model": AGENT_MODEL_ID,
                       "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
            return "data: " + json.dumps(payload, ensure_ascii=False) + "\n\n"

        disconnected = False
        failure = None
        final_usage: dict[str, Any] = {}
        poll_s = min(0.5, max(0.01, float(SSE_KEEPALIVE_S))) if SSE_KEEPALIVE_S > 0 else 0.5
        yield chunk({"role": "assistant", "content": ""})
        last_emit = time.monotonic()
        try:
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=poll_s)
                except asyncio.TimeoutError:
                    if await request.is_disconnected():
                        disconnected = True
                        break
                    now = time.monotonic()
                    if SSE_KEEPALIVE_S > 0 and now - last_emit >= SSE_KEEPALIVE_S:
                        last_emit = now
                        yield ": keepalive\n\n"
                    continue
                if item is None:
                    break
                if failure is not None:
                    continue
                kind = item["type"]
                if kind == "tool":
                    if TOOL_NOTES:
                        note = f"\n⚙ {item['name']}: {json.dumps(item['args'], ensure_ascii=False)[:300]}\n"
                        yield chunk({"content": note})
                        last_emit = time.monotonic()
                elif kind == "assistant":
                    yield chunk({"content": item["text"]})
                    last_emit = time.monotonic()
                    if isinstance(item.get("usage"), dict) and item["usage"]:
                        final_usage = item["usage"]
                elif kind == "done":
                    if isinstance(item.get("usage"), dict) and item["usage"]:
                        final_usage = item["usage"]
                elif kind in ("error", "cancelled"):
                    # Let the worker persist its terminal state before cleanup.
                    _, failure = _turn_error(item)
        except asyncio.CancelledError:
            disconnected = True
            raise
        finally:
            stream_open = False
            await _cleanup_stream_task()
        if not disconnected:
            if failure is not None:
                yield "data: " + json.dumps(failure) + "\n\n"
                yield "data: [DONE]\n\n"
                return
            yield chunk({}, "stop")
            if include_usage:
                usage_payload = {
                    "id": cid,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": AGENT_MODEL_ID,
                    "choices": [],
                    "usage": _norm_usage(final_usage),
                }
                yield "data: " + json.dumps(usage_payload, ensure_ascii=False) + "\n\n"
            yield "data: [DONE]\n\n"

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store",
                                      "X-Accel-Buffering": "no"})


@app.get("/", response_class=HTMLResponse)
async def index(_: str = Depends(auth)) -> HTMLResponse:
    return HTMLResponse((HERE / "ui.html").read_text(encoding="utf-8"))


@app.get("/api/mcp")
async def api_mcp(_: str = Depends(auth)) -> JSONResponse:
    info = await core.init_mcp()
    names = sorted(n for n in core.tools.REGISTRY if n.startswith("mcp__"))
    return JSONResponse({**info, "tools": names})


@app.get("/api/mcp/status")
async def api_mcp_status(probe: bool = False, info: dict[str, Any] = Depends(auth_info_checked)) -> JSONResponse:
    if probe:
        _require_admin(info)
    return JSONResponse(await core.mcp_status(probe=bool(probe)))


@app.get("/api/mcp/sandbox")
async def api_mcp_sandbox(_: str = Depends(auth)) -> JSONResponse:
    return JSONResponse(await asyncio.to_thread(mcp_mod.mcp_sandbox_capabilities))


@app.get("/api/mcp/logs")
async def api_mcp_logs(
    server: str | None = None,
    limit: int = 50,
    info: dict[str, Any] = Depends(auth_info_checked),
) -> JSONResponse:
    _require_admin(info)
    return JSONResponse({"logs": core.mcp_logs(server=server, limit=limit)})


@app.post("/api/mcp/{name}/reset")
async def api_mcp_reset(name: str, info: dict[str, Any] = Depends(auth_info_checked)) -> JSONResponse:
    _require_admin(info)
    res = await core.mcp_reset(name)
    if res is None:
        raise HTTPException(404, "mcp server not found")
    return JSONResponse(res)


def _tool_category(name: str) -> str:
    if name.startswith("mcp__"):
        return "mcp"
    if name == "shell":
        return "exec"
    if name in ("write_file", "edit_file"):
        return "write"
    if name in ("read_file", "list_dir", "grep"):
        return "read"
    if name in ("http_fetch", "web_search"):
        return "web"
    if name.startswith("ctx_"):
        return "context"
    if name.startswith("skill_"):
        return "skills"
    return "models"


@app.get("/api/tools")
async def api_tools_catalog(_: str = Depends(auth)) -> JSONResponse:
    core.skills_mod.ensure()
    core.tools.register_skills(core.skills_mod)
    if core.model_registry is not None:
        core.tools.register_models(core.model_registry)
    mcp_info = await core.init_mcp()
    configured = [s.name for s in mcp_mod.load_servers(core.MCP_CONFIG)]
    items = []
    for entry in core.tools.schemas():
        fn = entry.get("function") or {}
        tname = str(fn.get("name") or "")
        if not tname:
            continue
        source = "builtin"
        if tname.startswith("mcp__"):
            parts = tname.split("__", 2)
            source = parts[1] if len(parts) > 1 else "mcp"
        items.append({
            "name": tname,
            "description": str(fn.get("description") or "")[:300],
            "category": _tool_category(tname),
            "source": source,
        })
    return JSONResponse({
        "tools": items,
        "mcp": {**mcp_info, "configured": configured},
        "mcp_health": [s.snapshot() for s in core._mcp_servers],
    })


@app.get("/api/skills")
async def api_skills_list(_: str = Depends(auth)) -> JSONResponse:
    items = await asyncio.to_thread(core.skills_mod.list_detailed)
    return JSONResponse({"skills": items})


@app.get("/api/skills/history")
async def api_skills_history(
    name: str = "",
    limit: int = 20,
    _: str = Depends(auth),
) -> JSONResponse:
    try:
        entries = await asyncio.to_thread(core.skills_mod.skill_history, name, limit)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return JSONResponse({"ok": True, "history": entries})


@app.post("/api/skills/{name}/rollback")
async def api_skills_rollback(
    name: str,
    body: SkillRollbackIn,
    info: dict[str, Any] = Depends(auth_info_checked),
) -> JSONResponse:
    _require_admin(info)
    try:
        restored = await asyncio.to_thread(core.skills_mod.rollback_skill, name, body.rev)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(500, str(exc)) from exc
    core.tools.register_skills(core.skills_mod)
    return JSONResponse({"ok": True, "skill": restored})


# ---------------------------------------------------------------- device agents (T-5.1)

async def _auth_device(request: Request) -> dict[str, Any]:
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        rate_key = _token_rate_key("dev", "")
        auth_limiter.check(request, rate_key)
        auth_limiter.record_failure(request, rate_key)
        raise HTTPException(401, "device token required")
    tok = header[7:].strip()
    rate_key = _token_rate_key("dev", tok)
    auth_limiter.check(request, rate_key)
    dev = await asyncio.to_thread(devices_mod.authenticate_token, tok)
    if not dev:
        auth_limiter.record_failure(request, rate_key)
        raise HTTPException(401, "invalid or revoked device token")
    auth_limiter.record_success(request, rate_key)
    return dev


@app.post("/api/devices/pair/start")
async def api_devices_pair_start(body: DevicePairStartIn, user: str = Depends(auth)) -> JSONResponse:
    return JSONResponse(devices_mod.create_pairing(user, name_hint=body.name_hint, ttl_s=body.ttl_s))


@app.post("/api/devices/pair")
async def api_devices_pair_complete(request: Request, body: DevicePairCompleteIn) -> JSONResponse:
    rate_key = _token_rate_key("pair", body.code)
    auth_limiter.check(request, rate_key)
    try:
        dev = devices_mod.complete_pairing(
            body.code,
            name=body.name,
            platform=body.platform,
            root_path=body.root_path,
            capabilities=body.capabilities,
        )
    except ValueError as exc:
        auth_limiter.record_failure(request, rate_key)
        raise HTTPException(400, str(exc)) from exc
    except PermissionError as exc:
        auth_limiter.record_failure(request, rate_key)
        raise HTTPException(401, str(exc)) from exc
    auth_limiter.record_success(request, rate_key)
    return JSONResponse(dev)


@app.get("/api/devices")
async def api_devices_list(user: str = Depends(auth)) -> JSONResponse:
    return JSONResponse({"devices": devices_mod.list_devices(owner=user, allow_legacy=_allow_legacy(user))})


@app.delete("/api/devices/{device_id}")
async def api_devices_revoke(device_id: str, user: str = Depends(auth)) -> JSONResponse:
    if not devices_mod.revoke_device(device_id, owner=user, allow_legacy=_allow_legacy(user)):
        raise HTTPException(404, "device not found")
    return JSONResponse({"ok": True})


@app.get("/api/devices/poll")
async def api_devices_poll(request: Request, timeout: float = 25.0) -> JSONResponse:
    dev = await _auth_device(request)
    cmd = await devices_mod.poll_command(dev["id"], timeout=timeout)
    return JSONResponse({"command": cmd})


@app.post("/api/devices/reply/{req_id}")
async def api_devices_reply(request: Request, req_id: str, body: DeviceReplyIn) -> JSONResponse:
    dev = await _auth_device(request)
    if not devices_mod.deliver_reply(dev["id"], req_id, body.model_dump()):
        raise HTTPException(404, "pending request not found")
    return JSONResponse({"ok": True})


@app.post("/api/skills")
async def api_skills_save(body: SkillIn, info: dict[str, Any] = Depends(auth_info_checked)) -> JSONResponse:
    _require_admin(info)
    try:
        saved = await asyncio.to_thread(core.skills_mod.save_skill, body.name, body.description, body.body)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    core.tools.register_skills(core.skills_mod)
    return JSONResponse({"skill": saved})


@app.delete("/api/skills/{name}")
async def api_skills_delete(name: str, info: dict[str, Any] = Depends(auth_info_checked)) -> JSONResponse:
    _require_admin(info)
    if not await asyncio.to_thread(core.skills_mod.delete_skill, name):
        raise HTTPException(404, "skill not found")
    core.tools.register_skills(core.skills_mod)
    return JSONResponse({"ok": True})


def _all_known_model_ids() -> list[str]:
    ids: list[str] = []
    if core.model_registry is not None:
        try:
            for mid, prof in core.model_registry.profiles().items():
                if prof.get("backend") == "external" and (prof.get("context") or {}).get("max") == 0:
                    continue
                ids.append(str(mid))
        except Exception:
            pass
    try:
        for card in providers_mod.as_model_cards():
            cid = str(card.get("id") or "").strip()
            if cid and cid not in ids:
                ids.append(cid)
    except Exception:
        pass
    return ids


def _extended_tool_path() -> str:
    ws_bin = str((core.WORKSPACE / "mcp" / "node_modules" / ".bin").resolve())
    local_bin = str((Path.home() / ".local" / "bin").resolve())
    hp_node = str((Path.home() / "hardpro" / "tools" / "node" / "bin").resolve())
    cur = os.environ.get("PATH", "")
    return os.pathsep.join([ws_bin, local_bin, hp_node, cur])


def _mcp_catalog_source() -> Path:
    ws_cfg = core.WORKSPACE / "mcp" / "servers.json"
    if ws_cfg.is_file():
        return ws_cfg
    return core.ROOT / "config" / "mcp" / "servers.json"


_MCP_CATALOG_THREAD_LOCK = threading.Lock()
_MCP_CATALOG_ASYNC_LOCKS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = weakref.WeakKeyDictionary()


def _mcp_catalog_async_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _MCP_CATALOG_ASYNC_LOCKS.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _MCP_CATALOG_ASYNC_LOCKS[loop] = lock
    return lock


def _sync_mcp_config_from_catalog(catalog_path: Path, dst_path: Path) -> list[str]:
    try:
        servers = (json.loads(catalog_path.read_text(encoding="utf-8")).get("servers") or {})
    except (OSError, ValueError):
        servers = {}
    out: dict[str, Any] = {"servers": {}}
    ext_path = _extended_tool_path()
    ws_str = str(core.WORKSPACE)
    for name, spec in servers.items():
        if not isinstance(spec, dict) or spec.get("disabled") or spec.get("unsupported_platform"):
            continue
        url = spec.get("url")
        if url:
            entry: dict[str, Any] = {"transport": spec.get("transport") or "streamable-http", "url": url}
            for key in ("auth", "headers", "timeout_ms", "env", "sandbox", "image", "network"):
                if spec.get(key):
                    entry[key] = spec[key]
            out["servers"][name] = entry
            continue
        cmd = str(spec.get("command") or "").strip()
        if not cmd:
            continue
        resolved = shutil.which(cmd, path=ext_path)
        if not resolved and not Path(cmd).is_file():
            continue
        raw_args = [ws_str if str(a) == "/workspace" else str(a) for a in (spec.get("args") or [])]
        entry = {"command": resolved or cmd, "args": raw_args, "env": spec.get("env") or {}}
        for key in ("timeout_ms", "cwd", "sandbox", "image", "network"):
            if spec.get(key):
                entry[key] = spec[key]
        out["servers"][name] = entry
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst_path.with_name(f".{dst_path.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp")
    try:
        tmp.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if os.name != "nt":
            os.chmod(tmp, 0o600)
        os.replace(tmp, dst_path)
    except BaseException:
        with suppress(OSError):
            tmp.unlink(missing_ok=True)
        raise
    return list(out["servers"].keys())


@app.get("/api/prompts")
async def api_prompts_catalog(
    model: str = "",
    account_profile: str = "auto",
    user: str = Depends(auth),
) -> JSONResponse:
    cat = prompts_mod.list_prompt_catalog(_all_known_model_ids())
    if model or account_profile != "auto":
        user_pub = store.get_user_public(user, admin_user=USER)
        stored_prefs = store.get_user_prefs(user)
        user_mp = stored_prefs.get("modelPrompts") if isinstance(stored_prefs.get("modelPrompts"), dict) else None
        eff_prof = (
            account_profile
            if account_profile != "auto"
            else str(stored_prefs.get("accountProfile") or "auto")
        )
        cat["preview"] = core._system_prompt(
            model_id=model,
            owner=user,
            user_role=str(user_pub.get("role") or ""),
            admin_user=USER,
            account_profile=eff_prof,
            model_prompts=user_mp,
        )
    return JSONResponse(cat)


@app.post("/api/prompts/defaults")
async def api_prompts_defaults_save(
    body: PromptDefaultsIn,
    info: dict[str, Any] = Depends(auth_info_checked),
) -> JSONResponse:
    _require_admin(info)
    saved = prompts_mod.save_server_prompts(body.account_prompts, body.model_prompts)
    return JSONResponse({"ok": True, "server_defaults": saved})


@app.get("/api/plugins")
async def api_plugins_list(_: str = Depends(auth)) -> JSONResponse:
    items = await asyncio.to_thread(core.skills_mod.list_plugins)
    return JSONResponse({"ok": True, "plugins": items})


@app.post("/api/plugins/{plugin_id}/toggle")
async def api_plugins_toggle(
    plugin_id: str,
    body: ToggleIn,
    info: dict[str, Any] = Depends(auth_info_checked),
) -> JSONResponse:
    _require_admin(info)
    try:
        res = core.skills_mod.set_plugin_enabled(plugin_id, body.enabled)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    core.tools.register_skills(core.skills_mod)
    return JSONResponse(res)


@app.get("/api/mcp/catalog")
async def api_mcp_catalog(_: str = Depends(auth)) -> JSONResponse:
    async with core._mcp_lock():
        snaps = {s.name: s.snapshot() for s in list(core._mcp_servers)}

    def _build_catalog() -> dict[str, Any]:
        with _MCP_CATALOG_THREAD_LOCK:
            src = _mcp_catalog_source()
            try:
                servers = (json.loads(src.read_text(encoding="utf-8")).get("servers") or {}) if src.is_file() else {}
            except (OSError, ValueError):
                servers = {}
        ext_path = _extended_tool_path()
        items: list[dict[str, Any]] = []
        for name, spec in servers.items():
            if not isinstance(spec, dict):
                continue
            url = str(spec.get("url") or "").strip()
            cmd = str(spec.get("command") or "").strip()
            unsupported = str(spec.get("unsupported_platform") or "").strip()
            bin_ok = bool(url) or bool(cmd and (shutil.which(cmd, path=ext_path) or Path(cmd).is_file()))
            snap = snaps.get(name)
            items.append({
                "name": name,
                "transport": spec.get("transport") or ("streamable-http" if url else "stdio"),
                "purpose": str(spec.get("purpose") or spec.get("reason") or ""),
                "plugin": str(spec.get("plugin") or ""),
                "enabled": not bool(spec.get("disabled")),
                "available": bin_ok and not unsupported,
                "unsupported_platform": unsupported,
                "env_required": list(spec.get("env_required") or []),
                "active": snap is not None and bool(snap.get("initialized")),
                "tools_count": int(snap.get("tools_count") or 0) if snap else 0,
                "circuit_state": str(snap.get("circuit_state") or "") if snap else "",
            })
        return {"ok": True, "source": str(src), "servers": items}

    return JSONResponse(await asyncio.to_thread(_build_catalog))


@app.post("/api/mcp/catalog/{name}/toggle")
async def api_mcp_catalog_toggle(
    name: str,
    body: ToggleIn,
    info: dict[str, Any] = Depends(auth_info_checked),
) -> JSONResponse:
    _require_admin(info)

    def _toggle_catalog_file() -> list[str]:
        with _MCP_CATALOG_THREAD_LOCK:
            ws_cfg = core.WORKSPACE / "mcp" / "servers.json"
            src = _mcp_catalog_source()
            if not src.is_file():
                raise HTTPException(404, "mcp catalog not found")
            try:
                data = json.loads(src.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise HTTPException(500, f"failed to read mcp catalog: {exc}") from exc
            servers = data.get("servers") or {}
            spec = servers.get(name)
            if not isinstance(spec, dict):
                raise HTTPException(404, f"unknown mcp server: {name}")
            if body.enabled and spec.get("unsupported_platform"):
                raise HTTPException(400, f"{name} requires {spec['unsupported_platform']} (not supported on this host)")
            spec["disabled"] = not body.enabled
            ws_cfg.parent.mkdir(parents=True, exist_ok=True)
            tmp = ws_cfg.with_name(f".{ws_cfg.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp")
            try:
                tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                if os.name != "nt":
                    os.chmod(tmp, 0o600)
                os.replace(tmp, ws_cfg)
            except BaseException:
                with suppress(OSError):
                    tmp.unlink(missing_ok=True)
                raise
            return _sync_mcp_config_from_catalog(ws_cfg, core.MCP_CONFIG)

    async with _mcp_catalog_async_lock():
        enabled_names = await asyncio.to_thread(_toggle_catalog_file)
        mcp_info = await core.reload_mcp()
    return JSONResponse({"ok": True, "name": name, "enabled": body.enabled, "configured": enabled_names, "mcp": mcp_info})


@app.get("/api/brand")
async def api_brand() -> JSONResponse:
    return JSONResponse(core.brand_info())


@app.get("/api/telemetry")
async def api_telemetry(user: str = Depends(auth)) -> JSONResponse:
    snap = await asyncio.to_thread(telemetry_mod.collect_telemetry, user, _allow_legacy(user))
    return JSONResponse(snap)


def _auth_telemetry_prom(request: Request, cred: HTTPBasicCredentials | None = Depends(security)) -> str:
    if not PASS:
        raise HTTPException(503, "password is not configured")
    tok = request.cookies.get(COOKIE_NAME) or ""
    if tok:
        uname = store.resolve_auth_token(tok)
        if uname:
            _require_reader(uname)
            return uname
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        raw_tok = header[7:].strip()
        rate_key = _token_rate_key("prom", raw_tok)
        auth_limiter.check(request, rate_key)
        if _verify_env_bearer_pass(raw_tok):
            auth_limiter.record_success(request, rate_key)
            _require_reader(USER)
            return USER
        auth_limiter.record_failure(request, rate_key)
        raise HTTPException(401, "bad token")
    if cred is not None:
        auth_limiter.check(request, cred.username)
        user_obj = store.verify_user_credentials(cred.username, cred.password, admin_user=USER, admin_pass=PASS)
        if user_obj is not None:
            auth_limiter.record_success(request, cred.username)
            uname = str(user_obj["username"])
            _require_reader(uname)
            return uname
        auth_limiter.record_failure(request, cred.username)
    raise _unauthorized(request)


@app.get("/api/telemetry/prometheus")
async def api_telemetry_prometheus(user: str = Depends(_auth_telemetry_prom)) -> Response:
    snap = await asyncio.to_thread(telemetry_mod.collect_telemetry, user, _allow_legacy(user))
    return Response(
        content=telemetry_mod.format_prometheus(snap),
        media_type="text/plain; version=0.0.4; charset=utf-8",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/observability/langfuse")
async def api_langfuse_status(user: str = Depends(auth)) -> JSONResponse:
    return JSONResponse(observability.langfuse_status())


@app.post("/api/observability/langfuse/score")
async def api_langfuse_score(request: Request, info: dict[str, Any] = Depends(auth_info_checked)) -> JSONResponse:
    check_csrf(request)
    try:
        body = await request.json()
    except (json.JSONDecodeError, ValueError):
        raise HTTPException(400, "invalid json body") from None
    if not isinstance(body, dict):
        raise HTTPException(400, "json object required")
    trace_id = str(body.get("trace_id") or "").strip()
    if info.get("role") != "admin":
        if not trace_id:
            raise HTTPException(400, "trace_id and name are required")
        owns_trace = await asyncio.to_thread(
            store.turn_exists_for_trace,
            trace_id,
            owner=info["username"],
            allow_legacy=_allow_legacy(info["username"]),
        )
        if not owns_trace:
            raise HTTPException(403, "trace does not belong to current user")
    try:
        raw_val = body.get("value")
        score_val = float(raw_val if raw_val is not None else 0.0)
    except (ValueError, TypeError):
        raise HTTPException(400, "value must be a number") from None
    if not math.isfinite(score_val):
        raise HTTPException(400, "value must be finite")
    res = await asyncio.to_thread(
        observability.langfuse_score,
        trace_id,
        str(body.get("name") or ""),
        score_val,
        comment=str(body.get("comment") or ""),
    )
    if not res.get("ok"):
        err = str(res.get("error") or "score failed")
        raise HTTPException(503 if "not configured" in err else 400, err)
    return JSONResponse(res)


@app.get("/api/observability/langfuse/prompt/{name}")
async def api_langfuse_prompt(name: str, label: str = "production", info: dict[str, Any] = Depends(auth_info_checked)) -> JSONResponse:
    _require_admin(info)
    res = await asyncio.to_thread(observability.langfuse_get_prompt, name, label=label)
    if not res.get("ok"):
        err = str(res.get("error") or "prompt lookup failed")
        if "not configured" in err:
            code = 503
        elif "invalid" in err.lower() or "required" in err.lower():
            code = 400
        else:
            code = 404
        raise HTTPException(code, err)
    return JSONResponse(res)


@app.get("/api/ctx-stats")
async def api_ctx_stats_account(user: str = Depends(auth)) -> JSONResponse:
    res = await asyncio.to_thread(ctx_index_mod.stats, owner=user, allow_legacy=_allow_legacy(user))
    return JSONResponse(res)


@app.delete("/api/ctx-index")
async def api_ctx_purge(user: str = Depends(auth)) -> JSONResponse:
    purged = await asyncio.to_thread(ctx_index_mod.purge, owner=user, allow_legacy=_allow_legacy(user))
    return JSONResponse({"ok": True, "purged": purged})


@app.post("/api/docs/ingest")
async def api_docs_ingest(request: Request, user: str = Depends(auth)) -> JSONResponse:
    check_csrf(request)
    body = await _parse_json_dict(request)
    rel_path = str(body.get("path") or "").strip()
    if not rel_path:
        raise HTTPException(400, "path is required")
    req_sid = str(body.get("session_id") or "").strip()
    if req_sid and not store.get_session(req_sid, owner=user, allow_legacy=_allow_legacy(user)):
        raise HTTPException(404, "session not found")
    try:
        raw_ps = body.get("page_start")
        raw_pe = body.get("page_end")
        if isinstance(raw_ps, bool) or isinstance(raw_pe, bool):
            raise ValueError("bool page index")
        page_start = 1 if raw_ps is None or raw_ps == "" else int(raw_ps)
        page_end = 0 if raw_pe is None or raw_pe == "" else int(raw_pe)
    except (TypeError, ValueError):
        raise HTTPException(400, "invalid page_start or page_end") from None
    project_id = str(body.get("project_id") or "").strip()
    if project_id:
        proj = store.get_project(project_id, owner=user, allow_legacy=_allow_legacy(user))
        if not proj:
            raise HTTPException(404, "project not found")
        if proj.get("kind") == "remote":
            raise HTTPException(400, "remote project ingestion is not supported")
        wpath = (proj.get("workspace_path") or "").strip()
        root = Path(wpath).expanduser().resolve() if wpath else _user_default_workspace(user)
    else:
        root = _user_default_workspace(user)
    candidate = Path(rel_path)
    target = (candidate if candidate.is_absolute() else (root / candidate)).resolve()
    try:
        target.relative_to(root.resolve())
    except ValueError:
        raise HTTPException(403, "path escapes workspace") from None
    res = await asyncio.to_thread(
        doc_ingest_mod.ingest_and_index,
        target,
        label=str(body.get("label") or ""),
        ocr=str(body.get("ocr") or "auto"),
        page_start=page_start,
        page_end=page_end,
        session_id=req_sid,
        owner=user,
    )
    if not res.get("ok"):
        raise HTTPException(400, str(res.get("error") or "ingest failed"))
    return JSONResponse(res)


# ---------------------------------------------------------------- voice (T-9.1)

@app.get("/api/voice/status")
async def api_voice_status(user: str = Depends(auth)) -> JSONResponse:
    return JSONResponse(voice_mod.voice_status())


_MAX_VOICE_AUDIO_BYTES = 25 * 1024 * 1024
_MAX_VOICE_AUDIO_B64_CHARS = 34 * 1024 * 1024


def _voice_err_code(err: str) -> int:
    low = (err or "").lower()
    if "not configured" in low or "unavailable" in low:
        return 503
    if "http 5" in low:
        return 502
    return 400


async def _parse_json_dict(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(400, "invalid JSON body") from None
    if not isinstance(body, dict):
        raise HTTPException(400, "JSON object body is required")
    return body


def _decode_voice_b64(raw_val: Any) -> bytes:
    raw_b64 = str(raw_val or "")
    if len(raw_b64) > _MAX_VOICE_AUDIO_B64_CHARS:
        raise HTTPException(413, "audio exceeds 25 MB limit")
    try:
        blob = base64.b64decode(raw_b64, validate=True)
    except Exception:
        raise HTTPException(400, "invalid audio_b64") from None
    if len(blob) > _MAX_VOICE_AUDIO_BYTES:
        raise HTTPException(413, "audio exceeds 25 MB limit")
    return blob


@app.post("/api/voice/transcribe")
async def api_voice_transcribe(
    request: Request,
    filename: str = "audio.webm",
    language: str = "",
    user: str = Depends(auth),
) -> JSONResponse:
    check_csrf(request)
    ctype = (request.headers.get("content-type") or "").lower()
    if "application/json" in ctype:
        raw_json = await _read_body_capped(request, _MAX_VOICE_AUDIO_B64_CHARS + 1024 * 1024, label="audio JSON")
        try:
            body = json.loads(raw_json.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise HTTPException(400, "invalid JSON body") from None
        if not isinstance(body, dict):
            raise HTTPException(400, "JSON object body is required")
        raw = _decode_voice_b64(body.get("audio_b64"))
        filename = str(body.get("filename") or filename or "audio.webm")
        language = str(body.get("language") or language or "")
    else:
        raw = await _read_body_capped(request, _MAX_VOICE_AUDIO_BYTES, label="audio")
    res = await asyncio.to_thread(
        voice_mod.transcribe_audio,
        raw,
        filename or "audio.webm",
        language=language,
    )
    if not res.get("ok"):
        err = str(res.get("error") or "transcription failed")
        raise HTTPException(_voice_err_code(err), err)
    return JSONResponse(res)


@app.post("/api/voice/speak")
async def api_voice_speak(request: Request, user: str = Depends(auth)) -> Response:
    check_csrf(request)
    body = await _parse_json_dict(request)
    raw_speed = body.get("speed")
    if isinstance(raw_speed, bool):
        raise HTTPException(400, "invalid speed")
    try:
        speed = 1.0 if raw_speed is None else float(raw_speed)
    except (TypeError, ValueError):
        raise HTTPException(400, "invalid speed") from None
    if not math.isfinite(speed):
        raise HTTPException(400, "invalid speed")
    res = await asyncio.to_thread(
        voice_mod.synthesize_speech,
        str(body.get("text") or ""),
        voice=str(body.get("voice") or ""),
        response_format=str(body.get("format") or "mp3"),
        speed=speed,
    )
    if not res.get("ok"):
        err = str(res.get("error") or "speech synthesis failed")
        raise HTTPException(_voice_err_code(err), err)
    return Response(
        content=res["audio"],
        media_type=res["media_type"],
        headers={"X-Miyori-TTS-Ms": str(res["tts_ms"]), "Cache-Control": "no-store"},
    )


@app.post("/api/voice/turn")
async def api_voice_turn(request: Request, user: str = Depends(auth)) -> JSONResponse:
    check_csrf(request)
    raw_json = await _read_body_capped(request, _MAX_VOICE_AUDIO_B64_CHARS + 2 * 1024 * 1024, label="voice turn")
    try:
        body = json.loads(raw_json.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(400, "invalid JSON body") from None
    if not isinstance(body, dict):
        raise HTTPException(400, "JSON object body is required")
    t_total = time.perf_counter()
    asr_ms = 0.0
    transcript = str(body.get("text") or "").strip()
    if not transcript and body.get("audio_b64"):
        blob = _decode_voice_b64(body.get("audio_b64"))
        asr_res = await asyncio.to_thread(
            voice_mod.transcribe_audio,
            blob,
            str(body.get("filename") or "audio.webm"),
            language=str(body.get("language") or ""),
        )
        if not asr_res.get("ok"):
            err = str(asr_res.get("error") or "transcription failed")
            raise HTTPException(_voice_err_code(err), err)
        transcript = str(asr_res.get("text") or "").strip()
        asr_ms = float(asr_res.get("asr_ms") or 0.0)
    if not transcript:
        raise HTTPException(400, "text or audio_b64 is required")

    sid = str(body.get("session_id") or "").strip()
    if not sid:
        sid = store.new_session(default_model(), title=transcript[:60], owner=user)
    else:
        sess = store.get_session(sid, owner=user, allow_legacy=_allow_legacy(user))
        if not sess:
            raise HTTPException(404, "session not found")

    chunks: list[str] = []
    done_reply = ""
    fallback_reply = ""
    err_text = ""

    async def _emit(ev: dict[str, Any]) -> None:
        nonlocal err_text, done_reply, fallback_reply
        et = ev.get("type")
        if et in ("assistant_delta", "delta") and ev.get("text"):
            chunks.append(str(ev["text"]))
        elif et == "tool":
            chunks.clear()
        elif et == "done" and ev.get("text"):
            done_reply = str(ev["text"])
        elif et == "assistant" and ev.get("text"):
            fallback_reply = str(ev["text"])
        elif et == "error" and ev.get("text"):
            err_text = str(ev["text"])

    t_agent = time.perf_counter()
    tok = ctx_index_mod.set_ctx_scope(session_id=sid, owner=user, allow_legacy=_allow_legacy(user))
    try:
        await core.run_turn(sid, transcript, _emit, owner=user, admin_user=USER)
    finally:
        ctx_index_mod.reset_ctx_scope(tok)
    agent_ms = round((time.perf_counter() - t_agent) * 1000.0, 2)
    if err_text:
        raise HTTPException(502, err_text)
    reply = (done_reply or "".join(chunks) or fallback_reply).strip()

    tts_ms = 0.0
    audio_b64 = ""
    media_type = ""
    if body.get("speak") and reply and voice_mod.voice_status()["tts_configured"]:
        spoken_text = " ".join(voice_mod.split_sentences(reply)) or reply
        tts_res = await asyncio.to_thread(
            voice_mod.synthesize_speech,
            spoken_text,
            voice=str(body.get("voice") or ""),
        )
        if tts_res.get("ok"):
            tts_ms = float(tts_res.get("tts_ms") or 0.0)
            audio_b64 = base64.b64encode(tts_res["audio"]).decode("ascii")
            media_type = str(tts_res.get("media_type") or "audio/mpeg")

    total_ms = round((time.perf_counter() - t_total) * 1000.0, 2)
    ttfa_ms = round(asr_ms + agent_ms + tts_ms, 2) if tts_ms > 0 else round(asr_ms + agent_ms, 2)
    out: dict[str, Any] = {
        "ok": True,
        "session_id": sid,
        "transcript": transcript,
        "reply": reply,
        "metrics": {
            "asr_ms": asr_ms,
            "agent_ms": agent_ms,
            "tts_ms": tts_ms,
            "ttfa_ms": ttfa_ms,
            "total_ms": total_ms,
        },
    }
    if audio_b64:
        out["audio_b64"] = audio_b64
        out["media_type"] = media_type
    return JSONResponse(out)


@app.get("/api/account/export")
async def api_account_export(user: str = Depends(auth)) -> Response:
    data = await asyncio.to_thread(store.export_account_data, user, _allow_legacy(user))
    safe_user = re.sub(r"[^a-zA-Z0-9_-]+", "-", user).strip("-") or "user"
    return Response(
        content=json.dumps(data, ensure_ascii=False, indent=2),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="miyori-export-{safe_user}.json"', "Cache-Control": "no-store"},
    )


# ---------------------------------------------------------------- sessions

@app.get("/api/sessions")
async def api_sessions(project_id: str | None = None, user: str = Depends(auth)) -> JSONResponse:
    return JSONResponse({
        "sessions": store.sessions(project_id=project_id, owner=user, allow_legacy=_allow_legacy(user))
    })


@app.delete("/api/sessions")
async def api_drop_all_sessions(confirm: int = 0, user: str = Depends(auth)) -> JSONResponse:
    if confirm != 1:
        raise HTTPException(400, "confirm=1 required")
    allow_leg = _allow_legacy(user)
    core.cancel_owner_turns(owner=user, allow_legacy=allow_leg)
    deleted_sids = await asyncio.to_thread(store.drop_all_sessions_ids, owner=user, allow_legacy=allow_leg)
    if deleted_sids:
        await asyncio.to_thread(ctx_index_mod.purge_sessions, deleted_sids, owner=user, allow_legacy=allow_leg)
    return JSONResponse({"ok": True, "deleted": len(deleted_sids)})


@app.post("/api/sessions")
async def api_new(user: str = Depends(auth), model: str = "",
                  project_id: str = "", tone: str = "balanced") -> JSONResponse:
    pid = (project_id or "").strip()
    if pid and not store.get_project(pid, owner=user, allow_legacy=_allow_legacy(user)):
        raise HTTPException(404, "project not found")
    return JSONResponse({
        "id": store.new_session(model or default_model(), project_id=pid, tone=tone, owner=user)
    })


@app.patch("/api/sessions/{sid}")
async def api_patch_session(sid: str, body: SessionPatch, user: str = Depends(auth)) -> JSONResponse:
    if body.project_id:
        if not store.get_project(body.project_id, owner=user, allow_legacy=_allow_legacy(user)):
            raise HTTPException(404, "project not found")
    updated = store.update_session(
        sid, title=body.title, project_id=body.project_id, tone=body.tone,
        owner=user, allow_legacy=_allow_legacy(user),
    )
    if not updated:
        raise HTTPException(404, "session not found")
    return JSONResponse({"session": updated})


@app.post("/api/sessions/{sid}/compact")
async def api_compact_session(sid: str, model: str | None = None, user: str = Depends(auth)) -> JSONResponse:
    if not store.get_session(sid, owner=user, allow_legacy=_allow_legacy(user)):
        raise HTTPException(404, "session not found")
    if core.has_active_turn_for_session(sid):
        raise HTTPException(409, "cannot compact session while a turn is active")
    if core.has_active_compaction_for_session(sid):
        raise HTTPException(409, "compaction is already in progress for this session")
    try:
        res = await core.compact_session(sid, model=model)
    except RuntimeError as exc:
        low = str(exc).lower()
        if "turn is active" in low or "already in progress" in low:
            raise HTTPException(409, str(exc)) from exc
        raise HTTPException(502, f"compact failed: {exc}") from exc
    except Exception as exc:
        raise HTTPException(502, f"compact failed: {exc}") from exc
    return JSONResponse(res)


@app.get("/api/sessions/{sid}/compactions")
async def api_compactions(sid: str, user: str = Depends(auth)) -> JSONResponse:
    if not store.get_session(sid, owner=user, allow_legacy=_allow_legacy(user)):
        raise HTTPException(404, "session not found")
    return JSONResponse({"compactions": store.list_compactions(sid)})


@app.get("/api/sessions/{sid}/state")
async def api_session_state(sid: str, user: str = Depends(auth)) -> JSONResponse:
    if not store.get_session(sid, owner=user, allow_legacy=_allow_legacy(user)):
        raise HTTPException(404, "session not found")
    return JSONResponse({"state": store.get_session_state(sid)})


@app.get("/api/sessions/{sid}/ctx-stats")
async def api_session_ctx_stats(sid: str, user: str = Depends(auth)) -> JSONResponse:
    if not store.get_session(sid, owner=user, allow_legacy=_allow_legacy(user)):
        raise HTTPException(404, "session not found")
    res = await asyncio.to_thread(ctx_index_mod.stats, session_id=sid, owner=user, allow_legacy=_allow_legacy(user))
    return JSONResponse(res)


@app.delete("/api/sessions/{sid}")
async def api_drop(sid: str, user: str = Depends(auth)) -> JSONResponse:
    allow_leg = _allow_legacy(user)
    core.cancel_session_turns(sid, owner=user, allow_legacy=allow_leg)
    if not await asyncio.to_thread(store.drop, sid, owner=user, allow_legacy=allow_leg):
        raise HTTPException(404, "session not found")
    await asyncio.to_thread(ctx_index_mod.purge, owner=user, session_id=sid, allow_legacy=allow_leg)
    return JSONResponse({"ok": True})


@app.get("/api/sessions/{sid}/messages")
async def api_msgs(
    sid: str,
    limit: int = 500,
    before_id: int | None = None,
    user: str = Depends(auth),
) -> JSONResponse:
    allow_leg = _allow_legacy(user)
    if not store.get_session(sid, owner=user, allow_legacy=allow_leg):
        raise HTTPException(404, "session not found")
    active_turn = None
    for row in store.list_turns(session_id=sid, owner=user, allow_legacy=allow_leg, limit=5):
        if row.get("status") in ("working", "running") and row.get("id") in core._active_turns:
            active_turn = row
            stage = core._active_turns[row["id"]].get("catalog_stage")
            if stage:
                active_turn["stage"] = stage
            break
    return JSONResponse({"messages": store.messages(sid, limit=limit, before_id=before_id), "active_turn": active_turn})


# ---------------------------------------------------------------- projects & filesystem

def _member_allowed_roots(user: str) -> list[Path]:
    p_root = (core.WORKSPACE / "projects" / user).resolve()
    u_root = (core.WORKSPACE / "users" / user).resolve()
    p_root.mkdir(parents=True, exist_ok=True)
    return [p_root, u_root]


def _enforce_member_fs_scope(
    info: dict[str, Any],
    kind: str,
    raw_path: str,
    *,
    default_if_empty: bool = False,
) -> str:
    if _is_admin(info):
        return raw_path
    if kind == "remote":
        raise HTTPException(403, "remote SSH projects require admin permission")
    roots = _member_allowed_roots(str(info["username"]))
    clean = (raw_path or "").strip()
    if not clean:
        return str(roots[0]) if default_if_empty else ""
    target = Path(clean).expanduser().resolve()
    if not any(target == r or r in target.parents for r in roots):
        raise HTTPException(403, "workspace path outside member sandbox")
    return str(target)


@app.get("/api/fs/dirs")
async def api_fs_dirs(
    path: str = "",
    kind: str = "local",
    ssh_host: str = "",
    info: dict[str, Any] = Depends(auth_info_checked),
) -> JSONResponse:
    eff_kind = "remote" if kind == "remote" else "local"
    eff_path = _enforce_member_fs_scope(info, eff_kind, path, default_if_empty=True)
    try:
        res = await asyncio.to_thread(core.tools.browse_dirs, eff_path, eff_kind, ssh_host)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not res.get("ok"):
        raise HTTPException(400, str(res.get("error") or "browse failed"))
    if not _is_admin(info) and res.get("parent"):
        roots = _member_allowed_roots(str(info["username"]))
        p_res = Path(str(res["parent"])).resolve()
        if not any(p_res == r or r in p_res.parents for r in roots):
            res["parent"] = ""
    return JSONResponse(res)


@app.post("/api/fs/mkdir")
async def api_fs_mkdir(body: MkdirIn, info: dict[str, Any] = Depends(auth_info_checked)) -> JSONResponse:
    eff_kind = "remote" if body.kind == "remote" else "local"
    eff_path = _enforce_member_fs_scope(info, eff_kind, body.path)
    try:
        res = await asyncio.to_thread(core.tools.make_project_dir, eff_path, eff_kind, body.ssh_host)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(502, str(exc)) from exc
    return JSONResponse(res)


@app.get("/api/projects")
async def api_projects(user: str = Depends(auth)) -> JSONResponse:
    return JSONResponse({"projects": store.list_projects(owner=user, allow_legacy=_allow_legacy(user))})


@app.post("/api/projects")
async def api_create_project(body: ProjectIn, info: dict[str, Any] = Depends(auth_info_checked)) -> JSONResponse:
    user = str(info["username"])
    kind = "remote" if body.kind == "remote" else "local"
    ssh_host = body.ssh_host.strip()
    wpath = _enforce_member_fs_scope(info, kind, body.workspace_path.strip())

    if kind == "remote":
        try:
            ssh_host = core.tools.validate_ssh_host(ssh_host or "hardpro-llm")
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if not wpath:
            slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", body.name.strip().lower()).strip("-")[:36] or "project"
            wpath = f"/home/hp_local_llm/miyori-workspaces/{slug}"
        if body.create_dir:
            try:
                created = await asyncio.to_thread(core.tools.make_project_dir, wpath, "remote", ssh_host)
                wpath = created["path"]
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            except RuntimeError as exc:
                raise HTTPException(502, str(exc)) from exc
    else:
        ssh_host = ""
        if wpath and body.create_dir:
            try:
                created = await asyncio.to_thread(core.tools.make_project_dir, wpath, "local", "")
                wpath = created["path"]
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
        elif not wpath and not body.skip_workspace:
            wpath = str(core.tools.default_project_workspace(body.name, owner=user, admin_user=USER))

    proj = store.create_project(
        body.name,
        body.description,
        body.instructions,
        body.tone,
        kind=kind,
        workspace_path=wpath,
        ssh_host=ssh_host,
        owner=user,
    )
    return JSONResponse({"project": proj})


@app.patch("/api/projects/{pid}")
async def api_update_project(pid: str, body: ProjectPatch, info: dict[str, Any] = Depends(auth_info_checked)) -> JSONResponse:
    user = str(info["username"])
    existing = store.get_project(pid, owner=user, allow_legacy=_allow_legacy(user))
    if not existing:
        raise HTTPException(404, "project not found")
    eff_kind = ("remote" if body.kind == "remote" else "local") if body.kind is not None else str(existing.get("kind") or "local")
    workspace_path = body.workspace_path
    if not _is_admin(info):
        if eff_kind == "remote" or body.ssh_host:
            raise HTTPException(403, "remote SSH projects require admin permission")
        if workspace_path is not None and workspace_path.strip():
            workspace_path = str(_enforce_member_fs_scope(info, "local", workspace_path))
    if body.ssh_host:
        try:
            core.tools.validate_ssh_host(body.ssh_host)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    proj = store.update_project(
        pid,
        name=body.name,
        description=body.description,
        instructions=body.instructions,
        tone=body.tone,
        kind=body.kind,
        workspace_path=workspace_path,
        ssh_host=body.ssh_host,
        owner=user,
        allow_legacy=_allow_legacy(user),
    )
    if not proj:
        raise HTTPException(404, "project not found")
    return JSONResponse({"project": proj})


@app.delete("/api/projects/{pid}")
async def api_delete_project(pid: str, user: str = Depends(auth)) -> JSONResponse:
    if not store.delete_project(pid, owner=user, allow_legacy=_allow_legacy(user)):
        raise HTTPException(404, "project not found")
    return JSONResponse({"ok": True})


# ---------------------------------------------------------------- project & workspace files / preview / zip

def _project_root_for_user(pid: str, user: str) -> tuple[dict[str, Any], Path | str, str, str]:
    proj = store.get_project(pid, owner=user, allow_legacy=_allow_legacy(user))
    if not proj:
        raise HTTPException(404, "project not found")
    wpath = (proj.get("workspace_path") or "").strip()
    if not wpath:
        wpath = str(core.tools.default_project_workspace(proj["name"], owner=user, admin_user=USER))
        store.update_project(pid, workspace_path=wpath, owner=user, allow_legacy=_allow_legacy(user))
    kind = "remote" if proj.get("kind") == "remote" else "local"
    host = (proj.get("ssh_host") or "").strip()
    return proj, (wpath if kind == "remote" else Path(wpath)), kind, host


@app.get("/api/projects/{pid}/files")
async def api_project_files(pid: str, user: str = Depends(auth)) -> JSONResponse:
    proj, root, kind, host = _project_root_for_user(pid, user)
    res = await asyncio.to_thread(core.tools.list_workspace_files, root, kind, host)
    ptok = _sign_preview_token(f"proj:{pid}:{proj.get('owner', '')}")
    return JSONResponse({**res, "preview_token": ptok, "project_id": pid})


def _raw_file_response(raw: bytes, path: str, *, download: int = 0, inline: int = 0) -> Response:
    fname = Path(path).name or "file.txt"
    mime = mimetypes.guess_type(fname)[0] or "application/octet-stream"
    if fname.lower().endswith(".pdf"):
        mime = "application/pdf"
    if download:
        return Response(
            content=raw,
            media_type=mime,
            headers={"Content-Disposition": _attachment_disposition(fname), "Cache-Control": "no-store"},
        )
    if inline:
        headers = {
            "Content-Disposition": "inline",
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        }
        if not mime.startswith("application/pdf"):
            headers["Content-Security-Policy"] = (
                "sandbox allow-scripts allow-forms; frame-ancestors 'self'; "
                "default-src 'self' 'unsafe-inline' 'unsafe-eval' data: blob:; "
                "connect-src 'self' data: blob:; "
                "form-action 'none';"
            )
        return Response(content=raw, media_type=mime, headers=headers)
    return JSONResponse({"ok": True, "path": path, "content": raw.decode("utf-8", errors="replace"), "size": len(raw)})


@app.get("/api/projects/{pid}/file")
async def api_project_file_read(pid: str, path: str, download: int = 0, inline: int = 0, user: str = Depends(auth)) -> Response:
    _, root, kind, host = _project_root_for_user(pid, user)
    try:
        raw = await asyncio.to_thread(core.tools.read_workspace_bytes, root, path, kind, host)
    except FileNotFoundError:
        raise HTTPException(404, "file not found") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _raw_file_response(raw, path, download=download, inline=inline)


@app.put("/api/projects/{pid}/file")
async def api_project_file_save(pid: str, body: WorkspaceFileSaveIn, user: str = Depends(auth)) -> JSONResponse:
    _, root, kind, host = _project_root_for_user(pid, user)
    try:
        res = await asyncio.to_thread(core.tools.write_workspace_text, root, body.path, body.content, kind, host)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(502, str(exc)) from exc
    return JSONResponse(res)


@app.get("/api/projects/{pid}/archive.zip")
async def api_project_zip(pid: str, user: str = Depends(auth)) -> Response:
    proj, root, kind, host = _project_root_for_user(pid, user)
    try:
        blob = await asyncio.to_thread(core.tools.zip_workspace_bytes, root, kind, host)
    except FileNotFoundError:
        raise HTTPException(404, "workspace directory not found") from None
    except RuntimeError as exc:
        raise HTTPException(502, str(exc)) from exc
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", proj.get("name") or pid).strip("-") or pid
    return Response(
        content=blob,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{slug}.zip"', "Cache-Control": "no-store"},
    )


def _preview_response(raw: bytes, relpath: str) -> Response:
    mime = mimetypes.guess_type(relpath)[0] or "application/octet-stream"
    if relpath.lower().endswith(".pdf"):
        mime = "application/pdf"
    elif relpath.lower().endswith((".html", ".htm")):
        mime = "text/html; charset=utf-8"
    elif mime.startswith("text/") or relpath.lower().endswith((".js", ".mjs", ".css", ".json", ".svg")):
        mime = f"{mime}; charset=utf-8" if ";" not in mime else mime
    headers = {
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
    }
    if mime == "application/pdf":
        headers["Content-Disposition"] = "inline"
    else:
        headers["Content-Security-Policy"] = (
            "sandbox allow-scripts allow-forms; frame-ancestors 'self'; "
            "default-src 'self' 'unsafe-inline' 'unsafe-eval' data: blob:; "
            "connect-src 'self' data: blob:; "
            "form-action 'none';"
        )
    return Response(
        content=raw,
        media_type=mime,
        headers=headers,
    )


@app.get("/api/projects/{pid}/preview/{ptok}/{relpath:path}")
async def api_project_preview(pid: str, ptok: str, relpath: str) -> Response:
    proj = store.get_project(pid)
    if not proj:
        raise HTTPException(404, "project not found")
    if not _verify_preview_token(f"proj:{pid}:{proj.get('owner', '')}", ptok):
        raise HTTPException(403, "invalid or expired preview token")
    wpath = (proj.get("workspace_path") or "").strip()
    if not wpath:
        raise HTTPException(404, "project has no workspace")
    kind = "remote" if proj.get("kind") == "remote" else "local"
    host = (proj.get("ssh_host") or "").strip()
    target_rel = relpath.strip("/") or "index.html"
    try:
        raw = await asyncio.to_thread(core.tools.read_workspace_bytes, wpath if kind == "remote" else Path(wpath), target_rel, kind, host)
    except ValueError:
        raise HTTPException(404, "not found") from None
    except FileNotFoundError:
        raise HTTPException(404, "not found") from None
    return _preview_response(raw, target_rel)


@app.get("/api/workspace/files")
async def api_ws_files(user: str = Depends(auth)) -> JSONResponse:
    root = _user_default_workspace(user)
    res = await asyncio.to_thread(core.tools.list_workspace_files, root, "local", "")
    ptok = _sign_preview_token(f"ws:{user}")
    return JSONResponse({**res, "preview_token": ptok, "preview_user": user})


def _resolve_user_ws_read(user: str, raw_path: str) -> tuple[Path, str]:
    """Resolve user-scoped `users/<user>/media/<file>` reads into `_user_media_dir(user)`."""
    clean = (raw_path or "").replace("\\", "/").lstrip("/")
    prefix = f"users/{user}/media/"
    if user and clean.startswith(prefix):
        sub = clean[len(prefix):]
        if sub and "/" not in sub and sub not in (".", ".."):
            return _user_media_dir(user), sub
    return _user_default_workspace(user), raw_path


@app.get("/api/workspace/file")
async def api_ws_file_read(path: str, download: int = 0, inline: int = 0, user: str = Depends(auth)) -> Response:
    root, eff_path = _resolve_user_ws_read(user, path)
    try:
        raw = await asyncio.to_thread(core.tools.read_workspace_bytes, root, eff_path, "local", "")
    except FileNotFoundError:
        raise HTTPException(404, "file not found") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _raw_file_response(raw, eff_path, download=download, inline=inline)


@app.put("/api/workspace/file")
async def api_ws_file_save(body: WorkspaceFileSaveIn, user: str = Depends(auth)) -> JSONResponse:
    root = _user_default_workspace(user)
    try:
        res = await asyncio.to_thread(core.tools.write_workspace_text, root, body.path, body.content, "local", "")
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return JSONResponse(res)


@app.get("/api/workspace/archive.zip")
async def api_ws_zip(user: str = Depends(auth)) -> Response:
    root = _user_default_workspace(user)
    blob = await asyncio.to_thread(core.tools.zip_workspace_bytes, root, "local", "")
    return Response(
        content=blob,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="miyori-workspace.zip"', "Cache-Control": "no-store"},
    )


@app.get("/api/workspace/preview/{owner}/{ptok}/{relpath:path}")
async def api_ws_preview(owner: str, ptok: str, relpath: str) -> Response:
    if not _verify_preview_token(f"ws:{owner}", ptok):
        raise HTTPException(403, "invalid or expired preview token")
    target_rel = relpath.strip("/") or "index.html"
    root, eff_rel = _resolve_user_ws_read(owner, target_rel)
    try:
        raw = await asyncio.to_thread(core.tools.read_workspace_bytes, root, eff_rel, "local", "")
    except (ValueError, FileNotFoundError):
        raise HTTPException(404, "not found") from None
    return _preview_response(raw, eff_rel)


@app.get("/api/workspace/office-preview")
async def api_ws_office_preview(path: str, user: str = Depends(auth)) -> JSONResponse:
    root, eff_path = _resolve_user_ws_read(user, path)
    try:
        raw = await asyncio.to_thread(core.tools.read_workspace_bytes, root, eff_path, "local", "")
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(404, str(exc)) from None
    payload = await asyncio.to_thread(office_preview.parse_preview, raw, path)
    return JSONResponse({"path": path, **payload})


@app.get("/api/projects/{pid}/office-preview")
async def api_project_office_preview(pid: str, path: str, user: str = Depends(auth)) -> JSONResponse:
    proj = store.get_project(pid, owner=user, allow_legacy=_allow_legacy(user))
    if not proj:
        raise HTTPException(404, "project not found")
    wpath = (proj.get("workspace_path") or "").strip()
    if not wpath:
        raise HTTPException(404, "project has no workspace")
    kind = "remote" if proj.get("kind") == "remote" else "local"
    host = (proj.get("ssh_host") or "").strip()
    try:
        raw = await asyncio.to_thread(
            core.tools.read_workspace_bytes,
            wpath if kind == "remote" else Path(wpath),
            path,
            kind,
            host,
        )
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(404, str(exc)) from None
    payload = await asyncio.to_thread(office_preview.parse_preview, raw, path)
    return JSONResponse({"path": path, **payload})


# ---------------------------------------------------------------- memories

@app.get("/api/memories")
async def api_memories(
    scope: str | None = None,
    category: str | None = None,
    user: str = Depends(auth),
) -> JSONResponse:
    return JSONResponse({
        "memories": store.list_memories(
            scope=scope, category=category, owner=user, allow_legacy=_allow_legacy(user)
        )
    })


@app.post("/api/memories")
async def api_add_memory(body: MemoryIn, user: str = Depends(auth)) -> JSONResponse:
    if not body.content.strip():
        raise HTTPException(400, "empty memory content")
    return JSONResponse({
        "memory": store.add_memory(body.content, scope=body.scope, owner=user, category=body.category)
    })


@app.patch("/api/memories/{mid}")
async def api_update_memory(mid: str, body: MemoryPatch, user: str = Depends(auth)) -> JSONResponse:
    mem = store.update_memory(
        mid, content=body.content, enabled=body.enabled, scope=body.scope,
        category=body.category, owner=user, allow_legacy=_allow_legacy(user),
    )
    if not mem:
        raise HTTPException(404, "memory not found")
    return JSONResponse({"memory": mem})


@app.delete("/api/memories/{mid}")
async def api_delete_memory(mid: str, user: str = Depends(auth)) -> JSONResponse:
    if not store.delete_memory(mid, owner=user, allow_legacy=_allow_legacy(user)):
        raise HTTPException(404, "memory not found")
    return JSONResponse({"ok": True})


@app.get("/api/memory/graph")
async def api_memory_graph_query(
    q: str = "",
    subject: str = "",
    predicate: str = "",
    as_of: float | None = None,
    include_history: int = 0,
    limit: int = 30,
    user: str = Depends(auth),
) -> JSONResponse:
    res = await asyncio.to_thread(
        memory_graph_mod.query_graph,
        user,
        query=q,
        subject=subject,
        predicate=predicate,
        as_of=as_of,
        include_history=bool(include_history),
        allow_legacy=_allow_legacy(user),
        limit=limit,
    )
    stats = await asyncio.to_thread(
        memory_graph_mod.graph_stats,
        user,
        allow_legacy=_allow_legacy(user),
    )
    return JSONResponse({**res, "stats": stats})


@app.post("/api/memory/graph/facts")
async def api_memory_graph_add(body: MemoryGraphFactIn, user: str = Depends(auth)) -> JSONResponse:
    try:
        fact = await asyncio.to_thread(
            memory_graph_mod.assert_fact,
            user,
            body.subject,
            body.predicate,
            body.object_value,
            citation=body.citation,
            valid_from=body.valid_from,
            subject_kind=body.subject_kind,
            confidence=body.confidence,
            supersede=body.supersede,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return JSONResponse({"ok": True, "fact": fact})


@app.delete("/api/memory/graph/facts/{fact_id}")
async def api_memory_graph_delete(fact_id: str, user: str = Depends(auth)) -> JSONResponse:
    ok_del = await asyncio.to_thread(
        memory_graph_mod.invalidate_fact,
        user,
        fact_id,
        allow_legacy=_allow_legacy(user),
    )
    if not ok_del:
        raise HTTPException(404, "fact not found")
    return JSONResponse({"ok": True})


# ---------------------------------------------------------------- providers & orchestrator

@app.get("/api/providers")
async def api_providers(_: str = Depends(auth)) -> JSONResponse:
    return JSONResponse(providers_mod.list_providers_public())


@app.post("/api/providers")
async def api_save_provider(body: ProviderIn, info: dict[str, Any] = Depends(auth_info_checked)) -> JSONResponse:
    _require_admin(info)
    try:
        saved = await asyncio.to_thread(providers_mod.upsert_provider, body.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return JSONResponse({"provider": saved})


@app.delete("/api/providers/{pid}")
async def api_delete_provider(pid: str, info: dict[str, Any] = Depends(auth_info_checked)) -> JSONResponse:
    _require_admin(info)
    if not await asyncio.to_thread(providers_mod.delete_provider, pid):
        raise HTTPException(404, "provider not found")
    return JSONResponse({"ok": True})


@app.post("/api/providers/{pid}/test")
async def api_test_provider(pid: str, info: dict[str, Any] = Depends(auth_info_checked)) -> JSONResponse:
    _require_admin(info)
    try:
        res = await providers_mod.test_provider_connection(pid)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(404, str(exc)) from exc
    return JSONResponse(res)


@app.post("/api/providers/orchestrator")
async def api_set_orchestrator(body: OrchestratorIn, info: dict[str, Any] = Depends(auth_info_checked)) -> JSONResponse:
    _require_admin(info)
    try:
        res = providers_mod.set_orchestrator(body.model, body.enabled)
    except RuntimeError as exc:
        raise HTTPException(400, str(exc)) from exc
    return JSONResponse(res)


@app.post("/api/providers/review")
async def api_set_review_model(body: ReviewModelIn, info: dict[str, Any] = Depends(auth_info_checked)) -> JSONResponse:
    _require_admin(info)
    try:
        res = providers_mod.set_review_model(body.model)
    except RuntimeError as exc:
        raise HTTPException(400, str(exc)) from exc
    return JSONResponse(res)


# ---------------------------------------------------------------- media & chat

_ALLOWED_MEDIA_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".mp4", ".webm", ".mov", ".m4v", ".mkv", ".avi", ".mp3", ".wav", ".ogg", ".m4a")
_MAX_UPLOAD_FILE_BYTES = 60 * 1024 * 1024
_VIDEO_UPLOAD_EXTS = frozenset({".mp4", ".webm", ".mov", ".m4v", ".mkv", ".avi"})
_AUDIO_UPLOAD_EXTS = frozenset({".mp3", ".wav", ".ogg", ".m4a"})
_IMAGE_UPLOAD_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"})
_DOC_UPLOAD_EXTS = frozenset({
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".ods", ".rtf",
    ".csv", ".tsv", ".txt", ".md", ".json", ".xml", ".yaml", ".yml", ".log",
    ".py", ".js", ".ts", ".tsx", ".jsx", ".html", ".htm", ".css", ".sql", ".sh", ".rs", ".go", ".zip",
})
_ALLOWED_UPLOAD_EXTS = _VIDEO_UPLOAD_EXTS | _AUDIO_UPLOAD_EXTS | _IMAGE_UPLOAD_EXTS | _DOC_UPLOAD_EXTS


def _sanitize_upload_filename(raw_name: str) -> tuple[str, str]:
    base = Path(str(raw_name or "").replace("\\", "/").split("/")[-1]).name.strip()
    if not base:
        raise HTTPException(400, "filename required")
    ext = Path(base).suffix.lower()
    if ext not in _ALLOWED_UPLOAD_EXTS:
        raise HTTPException(400, f"unsupported file extension: {ext or '(none)'}")
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(base).stem).strip("._-") or "file"
    safe = f"{stem[:64]}{ext}"
    return base[:120], safe


def _upload_kind(ext: str) -> str:
    if ext in _VIDEO_UPLOAD_EXTS:
        return "video"
    if ext in _IMAGE_UPLOAD_EXTS:
        return "image"
    if ext in _AUDIO_UPLOAD_EXTS:
        return "audio"
    return "document"


@app.post("/api/workspace/upload")
async def api_ws_upload(
    request: Request,
    name: str = "",
    project_id: str = "",
    user: str = Depends(auth),
) -> JSONResponse:
    display_name, safe_name = _sanitize_upload_filename(name or request.headers.get("x-file-name", ""))
    blob = await _read_body_capped(request, _MAX_UPLOAD_FILE_BYTES, label="upload")
    if not blob:
        raise HTTPException(400, "empty upload")

    ext = Path(safe_name).suffix.lower()
    kind = _upload_kind(ext)
    pid = (project_id or "").strip()
    ws_root = core.WORKSPACE.resolve()

    if pid:
        proj = store.get_project(pid, owner=user, allow_legacy=_allow_legacy(user))
        if not proj:
            raise HTTPException(404, "project not found")
        if proj.get("kind") == "remote":
            raise HTTPException(400, "direct upload to remote SSH projects is not supported; clear project or use local workspace")
        target_root = Path(str(proj.get("workspace_path") or _user_default_workspace(user))).expanduser().resolve()
        dest_dir = target_root / ("media" if kind in ("video", "image", "audio") else "uploads")
    else:
        target_root = _user_default_workspace(user)
        dest_dir = _user_media_dir(user) if kind in ("video", "image", "audio") else (target_root / "uploads")

    dest_dir.mkdir(parents=True, exist_ok=True)
    saved_name = f"{int(time.time())}_{os.urandom(3).hex()}_{safe_name}"
    target = (dest_dir / saved_name).resolve()
    if dest_dir.resolve() not in target.parents:
        raise HTTPException(400, "invalid upload destination")
    await asyncio.to_thread(target.write_bytes, blob)

    try:
        ws_path = target.relative_to(ws_root).as_posix()
    except ValueError:
        ws_path = target.relative_to(target_root.resolve()).as_posix()
    try:
        rel_path = target.relative_to(target_root.resolve()).as_posix()
    except ValueError:
        rel_path = ws_path

    preview_url = ""
    if not pid and kind in ("video", "image", "audio") and ext in _ALLOWED_MEDIA_EXTS:
        preview_url = f"/agent/api/media/file/{saved_name}"

    mime = mimetypes.guess_type(safe_name)[0] or "application/octet-stream"
    return JSONResponse({
        "ok": True,
        "name": display_name,
        "saved_name": saved_name,
        "kind": kind,
        "workspace_path": ws_path,
        "rel_path": rel_path,
        "mime": mime,
        "size": len(blob),
        "preview_url": preview_url,
    })


def _studio_result_type(path: Path) -> str | None:
    stem = path.stem.lower()
    if stem.startswith("studio2k_") or re.search(
        r"_sf2k_(?:dat2_iclight_studio|dat2_bf16|realplksr|kandinsky_hybrid)_[a-f0-9]{6}$", stem
    ):
        return "studio2k"
    if stem.startswith("mcp_comfy_upscale_") or re.search(
        r"_(?:pulse2x|realplksr|dat2(?:-bf16)?|kandinsky-sr|artegra-dehalo|artegra-v6)_x[24]$", stem
    ):
        return "upscale"
    if path.suffix.lower() in _VIDEO_UPLOAD_EXTS:
        if stem.startswith(("studio_video_", "minimax-h3", "wan2_2-", "wan_", "comfyui_")):
            return "video"
    elif path.suffix.lower() in _IMAGE_UPLOAD_EXTS:
        if stem.startswith("mcp_comfy_gen_image_"):
            return "image"
        if stem.startswith(("mcp_comfy_", "comfyui_")):
            return "legacy"
    return None


def _list_user_media(media_dir: Path, results_only: bool) -> list[dict[str, Any]]:
    candidates: list[tuple[Path, dict[str, Any]]] = []
    if media_dir.is_dir():
        for p in media_dir.iterdir():
            if p.is_symlink() or not p.is_file():
                continue
            ext = p.suffix.lower()
            if ext not in _ALLOWED_MEDIA_EXTS:
                continue
            result_type = _studio_result_type(p) if results_only else None
            if results_only and result_type is None:
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            item = {
                "name": p.name,
                "kind": "video" if ext in _VIDEO_UPLOAD_EXTS else ("audio" if ext in _AUDIO_UPLOAD_EXTS else "image"),
                "size": st.st_size,
                "mtime": st.st_mtime,
                "url": f"api/media/file/{quote(p.name, safe='')}",
            }
            if result_type is not None:
                item["result_type"] = result_type
            candidates.append((p, item))

    if not results_only:
        return sorted((item for _, item in candidates), key=lambda item: (item["mtime"], item["name"]), reverse=True)[:100]

    # Older upscales may have a named copy and a legacy MCP copy of identical bytes.
    # Prefer the classified result and hash only size collisions in the gallery window.
    candidates.sort(key=lambda pair: (pair[1]["result_type"] != "legacy", pair[1]["mtime"]), reverse=True)
    sizes = Counter(item["size"] for _, item in candidates if item["kind"] == "image")
    seen: set[bytes] = set()
    items = []
    for path, item in candidates:
        if item["kind"] == "image" and sizes[item["size"]] > 1:
            try:
                with path.open("rb") as source:
                    digest = hashlib.file_digest(source, "sha256").digest()
            except OSError:
                continue
            if digest in seen:
                continue
            seen.add(digest)
        items.append(item)
        if len(items) == 100:
            break
    return sorted(items, key=lambda item: (item["mtime"], item["name"]), reverse=True)[:100]


@app.get("/api/media")
async def api_media_list(results_only: bool = False, user: str = Depends(auth)) -> JSONResponse:
    return JSONResponse({"items": await asyncio.to_thread(_list_user_media, _user_media_dir(user), results_only)})


@app.get("/api/media/file/{name}")
async def api_media_file(name: str, user: str = Depends(auth)) -> FileResponse:
    media_dir = _user_media_dir(user)
    target = (media_dir / name).resolve()
    if media_dir not in target.parents or not target.is_file() or target.suffix.lower() not in _ALLOWED_MEDIA_EXTS:
        raise HTTPException(404, "media file not found")
    return FileResponse(
        target,
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-cache"},
    )


def _normalize_mcp_media_result(res: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(res, dict):
        return {"ok": False, "error": "invalid MCP response"}
    if res.get("ok") is True and isinstance(res.get("content"), str):
        txt = res["content"].strip()
        if txt.startswith("{"):
            try:
                parsed = json.loads(txt)
                if isinstance(parsed, dict) and parsed.get("ok") is False:
                    return {**parsed, "ok": False, "content": res["content"]}
            except ValueError:
                pass
    return res


def _resolve_media_path_for_mcp(raw: str, user: str, *, is_admin: bool = True) -> str:
    clean = (raw or "").strip()
    if not clean:
        return ""
    if clean.startswith("data:image/"):
        saved = _persist_user_images([clean], user)
        if not saved:
            raise HTTPException(400, "invalid uploaded image")
        clean = saved[0]
    for prefix in ("/agent/api/media/file/", "api/media/file/"):
        if clean.startswith(prefix):
            fname = unquote(clean[len(prefix):].split("?", 1)[0]).strip("/")
            media_dir = _user_media_dir(user)
            target = (media_dir / fname).resolve()
            if media_dir not in target.parents or not target.is_file():
                raise HTTPException(404, "media file not found")
            ws_root = core.WORKSPACE.resolve()
            try:
                return target.relative_to(ws_root).as_posix()
            except ValueError:
                return str(target)
    if not is_admin:
        raise HTTPException(403, "member media source must belong to your media gallery")
    return clean


async def _call_tool_scoped(user: str, tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        tok = ctx_index_mod.set_ctx_scope(owner=user, allow_legacy=_allow_legacy(user))
        try:
            return core.tools.call(tool_name, args)
        finally:
            ctx_index_mod.reset_ctx_scope(tok)

    return await core._run_in_tool_pool(_run)


def _worker_auth_headers(specific_env: str) -> dict[str, str]:
    tok = (os.environ.get(specific_env) or os.environ.get("MIYORI_WORKER_TOKEN") or "").strip()
    return {"Authorization": f"Bearer {tok}"} if tok else {}


@app.post("/api/media/generate")
async def api_media_generate(body: MediaGenIn, info: dict[str, Any] = Depends(auth_info_checked)) -> JSONResponse:
    user = str(info["username"])
    admin = _is_admin(info)
    if not (64 <= int(body.width) <= 2048 and 64 <= int(body.height) <= 2048):
        raise HTTPException(400, "width and height must be between 64 and 2048")
    if body.mode == "video" and (
        int(body.width) > 1920 or int(body.height) > 1920 or int(body.width) * int(body.height) > 1920 * 1080
    ):
        raise HTTPException(400, "video width/height must fit within 1920x1080")
    if not (0 <= int(body.steps) <= 100):
        raise HTTPException(400, "steps must be between 0 and 100")
    if not (0 <= int(body.frames) <= 161):
        raise HTTPException(400, "frames must be between 0 and 161")
    if not (1 <= int(body.variants) <= 4):
        raise HTTPException(400, "variants must be between 1 and 4")
    if not (1 <= int(body.scale) <= 4):
        raise HTTPException(400, "scale must be between 1 and 4")
    if body.mode == "upscale":
        src = (body.source_image or body.prompt).strip()
        if not src:
            raise HTTPException(400, "empty upscale source")
        resolved_src = await asyncio.to_thread(_resolve_media_path_for_mcp, src, user, is_admin=admin)
        await core.init_mcp()
        if "mcp__comfy__upscale_image" in core.tools.REGISTRY:
            res = await _call_tool_scoped(
                user,
                "mcp__comfy__upscale_image",
                {
                    "path": resolved_src,
                    "model": body.model,
                    "scale": body.scale,
                    **({"restore_blurry": True} if body.restore_blurry else {}),
                },
            )
            norm = _normalize_mcp_media_result(res)
            return JSONResponse(norm, status_code=200 if norm.get("ok", True) else 502)
        raise HTTPException(
            503,
            "GPU 2 media MCP server (mcp__comfy__upscale_image) is not connected; "
            "ensure mcp-comfy (:9102) and GPU 2 media router (:8180) are running.",
        )
    if not body.prompt.strip():
        raise HTTPException(400, "empty prompt")
    await core.init_mcp()
    tool_name = "mcp__comfy__gen_video" if body.mode == "video" else "mcp__comfy__gen_image"
    if tool_name in core.tools.REGISTRY:
        args: dict[str, Any] = {
            "prompt": body.prompt,
            "negative_prompt": body.negative_prompt,
            "width": body.width,
            "height": body.height,
            "steps": body.steps,
            "seed": body.seed,
        }
        if body.model:
            args["model"] = body.model
        if body.mode == "video":
            args["frames"] = body.frames
        else:
            args["variants"] = max(1, min(int(body.variants or 1), 4))
        if body.source_image:
            args["image_path"] = await asyncio.to_thread(
                _resolve_media_path_for_mcp, body.source_image, user, is_admin=admin
            )
        res = await _call_tool_scoped(user, tool_name, args)
        norm = _normalize_mcp_media_result(res)
        return JSONResponse(norm, status_code=200 if norm.get("ok", True) else 502)
    raise HTTPException(
        503,
        "GPU 2 media MCP server (mcp__comfy__gen_image / gen_video) is not connected; "
        "ensure mcp-comfy (:9102) and GPU 2 media router (:8180) are running.",
    )


@app.post("/api/media/remove-bg")
async def api_media_remove_bg(
    request: Request,
    pad: int = 1,
    pad_ratio: float = 0.07,
    _info: dict[str, Any] = Depends(auth_info_checked),
) -> Response:
    import httpx

    raw = await _read_body_capped(request, _MAX_UPLOAD_BYTES, label="image")
    if not raw:
        raise HTTPException(400, "empty image body")

    worker_base = _bg_worker_base()
    clamped_ratio = max(0.0, min(float(pad_ratio), 0.25))
    target = f"{worker_base}/remove-bg?pad={1 if pad else 0}&pad_ratio={clamped_ratio:.4f}"
    bg_headers = {
        "Content-Type": request.headers.get("content-type") or "application/octet-stream",
        **_worker_auth_headers("MIYORI_BG_TOKEN"),
    }
    try:
        async with httpx.AsyncClient(timeout=60.0, trust_env=False) as client:
            resp = await client.post(
                target,
                content=raw,
                headers=bg_headers,
            )
    except httpx.HTTPError as exc:
        raise HTTPException(503, f"Background removal worker unavailable: {type(exc).__name__}") from exc

    if resp.status_code >= 400:
        raise HTTPException(502, f"Background removal worker returned HTTP {resp.status_code}")

    return Response(
        content=resp.content,
        media_type="image/png",
        headers={
            "X-BG-Removed": resp.headers.get("X-BG-Removed", "1"),
            "X-BG-Device": resp.headers.get("X-BG-Device", ""),
        },
    )


_STUDIOFLOW_TRACKS = {"realplksr", "dat2_bf16", "dat2_iclight_studio", "kandinsky_hybrid"}
_STUDIOFLOW_MATTINGS = {"birefnet", "floodfill"}


def _studioflow_worker_url() -> str:
    return (os.environ.get("MIYORI_STUDIOFLOW_WORKER_URL") or "http://127.0.0.1:8190").strip().rstrip("/")


def _resolve_user_media_file(raw: str, user: str) -> Path:
    clean = (raw or "").strip()
    if not clean:
        raise HTTPException(400, "empty media source")
    if clean.startswith("data:image/"):
        saved = _persist_user_images([clean], user)
        if not saved:
            raise HTTPException(400, "invalid uploaded image")
        clean = saved[0]
    media_dir = _user_media_dir(user)
    for prefix in ("/agent/api/media/file/", "api/media/file/"):
        if clean.startswith(prefix):
            fname = unquote(clean[len(prefix):].split("?", 1)[0]).strip("/")
            target = (media_dir / fname).resolve()
            if media_dir not in target.parents or not target.is_file():
                raise HTTPException(404, "media file not found")
            return target
    raise HTTPException(400, "invalid media source")


@app.get("/api/media/studioflow/status")
async def api_media_studioflow_status(_info: dict[str, Any] = Depends(auth_info_checked)) -> JSONResponse:
    import httpx

    worker_base = _studioflow_worker_url()
    try:
        async with httpx.AsyncClient(timeout=5.0, trust_env=False) as client:
            resp = await client.get(f"{worker_base}/health")
        if resp.status_code == 200:
            body = resp.json()
            if isinstance(body, dict):
                return JSONResponse({"ok": True, "online": True, "worker_url": worker_base, **body})
        return JSONResponse({
            "ok": True,
            "online": False,
            "worker_url": worker_base,
            "error": f"HTTP {resp.status_code}",
        })
    except Exception as exc:
        return JSONResponse({
            "ok": True,
            "online": False,
            "worker_url": worker_base,
            "error": f"{type(exc).__name__}: {exc}",
        })


@app.post("/api/media/studioflow")
async def api_media_studioflow(body: StudioFlowIn, info: dict[str, Any] = Depends(auth_info_checked)) -> JSONResponse:
    import httpx

    user = str(info["username"])
    if not body.source_images or len(body.source_images) > 20:
        raise HTTPException(400, "source_images must contain between 1 and 20 items")
    track = body.track.strip()
    if track not in _STUDIOFLOW_TRACKS:
        raise HTTPException(400, f"unsupported StudioFlow track: {track}")
    matting = body.matting.strip()
    if matting not in _STUDIOFLOW_MATTINGS:
        raise HTTPException(400, f"unsupported StudioFlow matting: {matting}")

    target_size = max(512, min(4096, int(body.target_size)))
    light_mix = max(0.0, min(1.0, float(body.light_mix)))
    occupancy = max(0.5, min(0.95, float(body.occupancy)))
    creativity = max(1, min(5, int(body.creativity)))

    def _load_studioflow_sources() -> list[tuple[str, Path, str]]:
        loaded: list[tuple[str, Path, str]] = []
        for raw in body.source_images:
            src_path = _resolve_user_media_file(raw, user)
            try:
                if src_path.stat().st_size > _MAX_UPLOAD_BYTES:
                    raise HTTPException(413, f"image {src_path.name} exceeds 15 MB limit")
                with src_path.open("rb") as fh:
                    raw_bytes = fh.read(_MAX_UPLOAD_BYTES + 1)
            except (FileNotFoundError, OSError):
                raise HTTPException(404, "media file not found") from None
            if len(raw_bytes) > _MAX_UPLOAD_BYTES:
                raise HTTPException(413, f"image {src_path.name} exceeds 15 MB limit")
            loaded.append((raw, src_path, base64.b64encode(raw_bytes).decode("ascii")))
        return loaded

    resolved_sources = await asyncio.to_thread(_load_studioflow_sources)

    worker_base = _studioflow_worker_url()
    media_dir = _user_media_dir(user)
    media_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []

    async with httpx.AsyncClient(timeout=300.0, trust_env=False) as client:
        for raw_ref, src_path, image_b64 in resolved_sources:
            payload = {
                "image_b64": image_b64,
                "filename": src_path.name,
                "track": track,
                "target_size": target_size,
                "matting": matting,
                "auto_level": bool(body.auto_level),
                "light_mix": light_mix,
                "occupancy": occupancy,
                "add_contact_shadow": bool(body.add_contact_shadow),
                "creativity": creativity,
            }
            try:
                resp = await client.post(
                    f"{worker_base}/process",
                    json=payload,
                    headers=_worker_auth_headers("MIYORI_STUDIOFLOW_TOKEN"),
                )
            except httpx.HTTPError as exc:
                raise HTTPException(
                    503,
                    f"StudioFlow-2K worker unavailable ({worker_base}): {type(exc).__name__}",
                ) from exc

            if resp.status_code >= 400:
                detail = resp.text[:400]
                raise HTTPException(502, f"StudioFlow-2K worker returned HTTP {resp.status_code}: {detail}")

            data = resp.json()
            if not isinstance(data, dict) or not data.get("ok") or not data.get("b64_png"):
                err = data.get("error") if isinstance(data, dict) else "invalid response"
                raise HTTPException(502, f"StudioFlow-2K processing failed: {err}")

            out_name = f"studio2k_{src_path.stem}_{track}_{uuid.uuid4().hex[:6]}.png"
            out_path = media_dir / out_name

            def _decode_and_write(b64_text: str, dst: Path) -> int:
                raw_out = base64.b64decode(b64_text, validate=True)
                dst.write_bytes(raw_out)
                return len(raw_out)

            try:
                out_len = await asyncio.to_thread(_decode_and_write, str(data["b64_png"]), out_path)
            except (binascii.Error, ValueError) as exc:
                raise HTTPException(502, "StudioFlow-2K worker returned invalid base64 PNG") from exc
            results.append({
                "source": raw_ref,
                "name": out_name,
                "url": f"api/media/file/{out_name}",
                "src_size": data.get("src_size"),
                "out_size": data.get("out_size"),
                "elapsed_sec": data.get("elapsed_sec"),
                "mean_delta_e": data.get("mean_delta_e"),
                "max_delta_e": data.get("max_delta_e"),
                "deskew_angle_deg": data.get("deskew_angle_deg"),
                "bytes": out_len,
                "device": data.get("device"),
            })

    return JSONResponse({"ok": True, "track": track, "items": results})


_DATA_IMAGE_RE = re.compile(r"^data:image/(png|jpeg|jpg|webp|gif);base64,(.+)$", re.IGNORECASE | re.DOTALL)
_MAX_UPLOAD_BYTES = 15 * 1024 * 1024


def _persist_user_images(images: list[str], user: str) -> list[str]:
    """Save uploaded base64 images to user's workspace/media/ instead of bloating SQLite messages."""
    saved: list[str] = []
    media_dir = _user_media_dir(user)
    for raw in images:
        if not isinstance(raw, str):
            continue
        item = raw.strip()
        if not item:
            continue
        if item.startswith("/agent/api/media/file/"):
            saved.append(item[len("/agent/"):])
            continue
        if item.startswith("api/media/file/"):
            saved.append(item)
            continue
        m = _DATA_IMAGE_RE.match(item)
        if not m:
            continue
        ext = "jpg" if m.group(1).lower() == "jpeg" else m.group(1).lower()
        try:
            blob = base64.b64decode(m.group(2).strip(), validate=True)
        except (binascii.Error, ValueError):
            continue
        if not blob or len(blob) > _MAX_UPLOAD_BYTES:
            continue
        try:
            media_dir.mkdir(parents=True, exist_ok=True)
            fname = f"upload_{int(time.time() * 1000)}_{os.urandom(3).hex()}.{ext}"
            (media_dir / fname).write_bytes(blob)
            saved.append(f"api/media/file/{fname}")
        except OSError:
            continue
    return saved


@app.get("/api/turns")
async def api_turns_list(
    session_id: str | None = None,
    limit: int = 50,
    user: str = Depends(auth),
) -> JSONResponse:
    rows = await asyncio.to_thread(
        store.list_turns,
        session_id=session_id,
        owner=user,
        allow_legacy=_allow_legacy(user),
        limit=limit,
    )
    return JSONResponse({"turns": rows})


@app.get("/api/turns/{turn_id}")
async def api_turn_get(turn_id: str, user: str = Depends(auth)) -> JSONResponse:
    row = await asyncio.to_thread(store.get_turn, turn_id, owner=user, allow_legacy=_allow_legacy(user))
    if row is None:
        raise HTTPException(404, "turn not found")
    return JSONResponse({"turn": row})


@app.post("/api/turns/{turn_id}/cancel")
async def api_turn_cancel(turn_id: str, user: str = Depends(auth)) -> JSONResponse:
    res = core.cancel_turn(turn_id, owner=user, allow_legacy=_allow_legacy(user))
    if res is None:
        raise HTTPException(404, "turn not found")
    return JSONResponse(res)


@app.get("/api/workflows")
async def api_workflows_list(limit: int = 50, user: str = Depends(auth)) -> JSONResponse:
    rows = await asyncio.to_thread(
        workflows_mod.list_workflows,
        user,
        limit=limit,
        allow_legacy=_allow_legacy(user),
    )
    return JSONResponse({
        "ok": True,
        "workflows": rows,
        "subagent_pool": workflows_mod.SUBAGENT_POOL.snapshot(),
    })


@app.post("/api/workflows")
async def api_workflows_create(body: WorkflowCreateIn, user: str = Depends(auth)) -> JSONResponse:
    req_sid = (body.session_id or "").strip()
    if req_sid and not store.get_session(req_sid, owner=user, allow_legacy=_allow_legacy(user)):
        raise HTTPException(404, "session not found")
    try:
        wf = await asyncio.to_thread(
            workflows_mod.create_workflow,
            user,
            body.title,
            body.steps,
            session_id=req_sid,
            max_concurrency=body.max_concurrency,
            state=body.state,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return JSONResponse({"ok": True, "workflow": wf})


@app.get("/api/workflows/{wf_id}")
async def api_workflow_get(wf_id: str, user: str = Depends(auth)) -> JSONResponse:
    wf = await asyncio.to_thread(
        workflows_mod.get_workflow,
        wf_id,
        user,
        allow_legacy=_allow_legacy(user),
    )
    if wf is None:
        raise HTTPException(404, "workflow not found")
    return JSONResponse({"ok": True, "workflow": wf})


@app.post("/api/workflows/{wf_id}/cancel")
async def api_workflow_cancel(wf_id: str, user: str = Depends(auth)) -> JSONResponse:
    wf = await asyncio.to_thread(
        workflows_mod.cancel_workflow,
        wf_id,
        user,
        allow_legacy=_allow_legacy(user),
    )
    if wf is None:
        raise HTTPException(404, "workflow not found")
    return JSONResponse({"ok": True, "workflow": wf})


@app.post("/api/workflows/{wf_id}/resume")
async def api_workflow_resume(wf_id: str, wait: bool = True, user: str = Depends(auth)) -> JSONResponse:
    allow_leg = _allow_legacy(user)
    existing = await asyncio.to_thread(
        workflows_mod.get_workflow,
        wf_id,
        user,
        allow_legacy=allow_leg,
    )
    if existing is None:
        raise HTTPException(404, "workflow not found")
    executor = workflows_mod.make_default_executor(
        owner=user,
        admin_user=USER,
        session_id=str(existing.get("session_id") or ""),
        allow_legacy=allow_leg,
        workflow_id=wf_id,
    )
    task = workflows_mod.start_or_attach_resume(
        wf_id,
        executor=executor,
        owner=user,
        allow_legacy=allow_leg,
    )
    if not wait:
        await asyncio.sleep(0)
        cur = await asyncio.to_thread(workflows_mod.get_workflow, wf_id, user, allow_legacy=allow_leg)
        return JSONResponse({"ok": True, "workflow": cur or existing})
    try:
        wf = await asyncio.shield(task)
    except asyncio.CancelledError:
        if task.cancelled():
            cur = await asyncio.to_thread(workflows_mod.get_workflow, wf_id, user, allow_legacy=allow_leg)
            if cur is None:
                raise HTTPException(404, "workflow not found") from None
            return JSONResponse({"ok": True, "workflow": cur})
        raise
    if wf is None:
        raise HTTPException(404, "workflow not found")
    return JSONResponse({"ok": True, "workflow": wf})


@app.get("/api/workflows/temporal/status")
async def api_temporal_status(user: str = Depends(auth)) -> JSONResponse:
    return JSONResponse(temporal_bridge.temporal_status())


@app.post("/api/workflows/{wf_id}/temporal/start")
async def api_temporal_start(wf_id: str, request: Request, user: str = Depends(auth)) -> JSONResponse:
    check_csrf(request)
    wf = await asyncio.to_thread(
        workflows_mod.get_workflow,
        wf_id,
        owner=user,
        allow_legacy=_allow_legacy(user),
    )
    if wf is None:
        raise HTTPException(404, "workflow not found")
    if wf.get("status") in workflows_mod.TERMINAL_WORKFLOW_STATES:
        raise HTTPException(409, f"workflow is already {wf.get('status')}")
    pending_steps = [s for s in (wf.get("steps") or []) if s.get("status") != "completed"]
    res = await temporal_bridge.start_temporal_workflow(
        wf_id,
        str(wf.get("title") or "Workflow"),
        pending_steps,
        owner=user,
        session_id=str(wf.get("session_id") or ""),
    )
    if not res.get("ok"):
        err = str(res.get("error") or "temporal start failed")
        raise HTTPException(503 if "not configured" in err or "not installed" in err else 502, err)
    return JSONResponse(res)


@app.get("/api/workflows/{wf_id}/temporal/status")
async def api_temporal_describe(wf_id: str, user: str = Depends(auth)) -> JSONResponse:
    wf = await asyncio.to_thread(
        workflows_mod.get_workflow,
        wf_id,
        owner=user,
        allow_legacy=_allow_legacy(user),
    )
    if wf is None:
        raise HTTPException(404, "workflow not found")
    res = await temporal_bridge.describe_temporal_workflow(wf_id)
    if not res.get("ok"):
        err = str(res.get("error") or "temporal status failed")
        raise HTTPException(503 if "not configured" in err or "not installed" in err else 502, err)
    return JSONResponse(res)


@app.post("/api/workflows/{wf_id}/temporal/cancel")
async def api_temporal_cancel(wf_id: str, request: Request, user: str = Depends(auth)) -> JSONResponse:
    check_csrf(request)
    wf = await asyncio.to_thread(
        workflows_mod.get_workflow,
        wf_id,
        owner=user,
        allow_legacy=_allow_legacy(user),
    )
    if wf is None:
        raise HTTPException(404, "workflow not found")
    res = await temporal_bridge.cancel_temporal_workflow(wf_id)
    if not res.get("ok"):
        err = str(res.get("error") or "temporal cancel failed")
        raise HTTPException(503 if "not configured" in err or "not installed" in err else 502, err)
    return JSONResponse(res)


@app.get("/api/approvals")
async def api_approvals_list(session_id: str | None = None, user: str = Depends(auth)) -> JSONResponse:
    return JSONResponse({
        "approvals": core.list_pending_approvals(
            owner=user,
            allow_legacy=_allow_legacy(user),
            session_id=session_id,
        )
    })


@app.post("/api/approvals/{approval_id}")
async def api_approval_resolve(
    approval_id: str,
    body: ApprovalDecisionIn,
    user: str = Depends(auth),
) -> JSONResponse:
    code, payload = core.resolve_approval(
        approval_id,
        body.decision,
        owner=user,
        allow_legacy=_allow_legacy(user),
        reason=body.reason,
    )
    if code != 200:
        raise HTTPException(code, str(payload.get("error") or "approval error"))
    return JSONResponse(payload)


async def _cleanup_turn_task(task: asyncio.Task[Any], cancel_ev: asyncio.Event) -> None:
    """Cooperatively cancel an in-flight turn task on stream exit or client disconnect."""
    cancel_ev.set()
    if not task.done():
        if not getattr(task, "cancelling", lambda: 0)():
            task.cancel()
        with anyio.CancelScope(shield=True):
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=2.0)
            except (asyncio.TimeoutError, asyncio.CancelledError, Exception):
                pass


_HYDRATE_IMAGE_MIMES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}
_MAX_DATA_IMAGE_URI_CHARS = int(_MAX_UPLOAD_BYTES * 4 / 3) + 256


def _hydrate_chat_image_url(raw: str, user: str) -> str:
    """Resolve persisted media references back into data URIs for upstream vision inference."""
    clean = (raw or "").strip()
    for prefix in ("/agent/api/media/file/", "api/media/file/"):
        if clean.startswith(prefix):
            fname = unquote(clean[len(prefix):].split("?", 1)[0]).strip("/")
            if not fname or ".." in fname or "/" in fname or "\\" in fname or "\x00" in fname:
                raise HTTPException(404, "media file not found")
            media_dir = _user_media_dir(user).resolve()
            target = (media_dir / fname).resolve()
            if media_dir not in target.parents or not target.is_file():
                raise HTTPException(404, "media file not found")
            ext = target.suffix.lower()
            mime = _HYDRATE_IMAGE_MIMES.get(ext)
            if not mime:
                raise HTTPException(400, "unsupported image type")
            try:
                if target.stat().st_size > _MAX_UPLOAD_BYTES:
                    raise HTTPException(413, "image too large")
                with target.open("rb") as fh:
                    raw_bytes = fh.read(_MAX_UPLOAD_BYTES + 1)
            except (FileNotFoundError, OSError):
                raise HTTPException(404, "media file not found") from None
            if len(raw_bytes) > _MAX_UPLOAD_BYTES:
                raise HTTPException(413, "image too large")
            b64 = base64.b64encode(raw_bytes).decode("ascii")
            return f"data:{mime};base64,{b64}"
    if not clean.lower().startswith("data:image/"):
        raise HTTPException(400, "only uploaded media files or data:image URIs are allowed")
    if len(clean) > _MAX_DATA_IMAGE_URI_CHARS:
        raise HTTPException(413, "image too large")
    if not _DATA_IMAGE_RE.match(clean):
        raise HTTPException(400, "only uploaded media files or data:image URIs are allowed")
    return clean


async def _parse_chat_body_capped(request: Request) -> ChatIn:
    from fastapi.encoders import jsonable_encoder
    from pydantic import ValidationError

    raw = await _read_body_capped(request, _MAX_V1_CHAT_BYTES, label="chat payload")
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        raise HTTPException(400, "bad json") from None
    try:
        return ChatIn.model_validate(data)
    except ValidationError as exc:
        raise HTTPException(422, jsonable_encoder(exc.errors())) from exc


@app.post("/api/chat")
async def api_chat(
    request: Request,
    body: ChatIn = Depends(_parse_chat_body_capped),
    user: str = Depends(auth),
) -> StreamingResponse:
    if eis_catalog.enabled() and (body.images or body.attachments):
        raise HTTPException(422, "Catalog checks require text")
    pid = (body.project_id or "").strip()
    if pid and not store.get_project(pid, owner=user, allow_legacy=_allow_legacy(user)):
        raise HTTPException(404, "project not found")
    tone = (body.tone or "balanced").strip()
    if len(body.custom_tone or "") > 2000:
        raise HTTPException(400, "custom_tone exceeds length limit")
    is_ephemeral = bool(body.ephemeral)
    clean_history: list[dict[str, Any]] | None = None
    if is_ephemeral:
        sid = "ephem_" + os.urandom(6).hex()
        clean_history = [
            {"role": str(m.get("role")), "content": str(m.get("content") or "")}
            for m in (body.history or [])[-60:]
            if isinstance(m, dict) and m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str)
        ]
        if sum(len(m["content"]) for m in clean_history) > 500_000:
            raise HTTPException(413, "ephemeral history exceeds size limit")
    elif body.session_id:
        if not store.get_session(body.session_id, owner=user, allow_legacy=_allow_legacy(user)):
            raise HTTPException(404, "session not found")
        sid = body.session_id
    else:
        sid = store.new_session(body.model or default_model(), project_id=pid, tone=tone, owner=user)

    if len(body.text) > _MAX_CHAT_TEXT_CHARS:
        raise HTTPException(413, "message text exceeds limit")
    if len(body.disabled_tools) > 200:
        raise HTTPException(400, "too many disabled_tools entries")
    if len(body.model_prompts) > 50 or any(len(str(v or "")) > 16000 for v in body.model_prompts.values()):
        raise HTTPException(400, "model_prompts exceeds size limit")
    if len(body.about_user or "") > 8000:
        raise HTTPException(400, "about_user exceeds length limit")
    if not body.text.strip() and not body.images and not body.attachments:
        raise HTTPException(400, "empty request")
    raw_images = [img.strip() for img in body.images[:6] if isinstance(img, str) and img.strip()]
    saved_images = [] if is_ephemeral else await asyncio.to_thread(_persist_user_images, raw_images, user)
    clean_attachments: list[dict[str, Any]] = []
    chat_user_info = store.get_user_public(user, admin_user=USER)
    member_roots = None if _is_admin(chat_user_info) else _member_allowed_roots(user)
    ws_root = core.WORKSPACE.resolve()
    for raw_att in (body.attachments or [])[:8]:
        if not isinstance(raw_att, dict):
            continue
        ws_p = str(raw_att.get("workspace_path") or "").strip()[:300]
        rel_p = str(raw_att.get("rel_path") or ws_p).strip()[:300]
        att_name = str(raw_att.get("name") or Path(ws_p or "file").name).strip()[:120]
        if not ws_p and not rel_p:
            continue
        if member_roots is not None:
            for cand_raw in (ws_p, rel_p):
                if not cand_raw:
                    continue
                norm_str = cand_raw.replace("\\", "/")
                norm_parts = Path(norm_str).parts
                p_obj = Path(cand_raw).expanduser()
                if ".." in norm_parts or (norm_str.startswith("/") and not p_obj.is_absolute()):
                    raise HTTPException(403, "attachment path outside member sandbox")
                if p_obj.is_absolute():
                    resolved_att = p_obj.resolve()
                else:
                    norm_rel = norm_str.lstrip("/")
                    top_seg = norm_rel.split("/", 1)[0].lower()
                    if top_seg in ("users", "projects", "mcp", "skills"):
                        resolved_att = (ws_root / norm_rel).resolve()
                    else:
                        resolved_att = (ws_root / "users" / user / "scratch" / norm_rel).resolve()
                if not resolved_att.is_relative_to(ws_root) or not any(
                    resolved_att == r or resolved_att.is_relative_to(r) for r in member_roots
                ):
                    raise HTTPException(403, "attachment path outside member sandbox")
        raw_preview = str(raw_att.get("preview_url") or "").strip()[:300]
        safe_preview = raw_preview if raw_preview.startswith(("/agent/api/", "api/")) else ""
        try:
            att_size = max(0, int(raw_att.get("size") or 0))
        except (TypeError, ValueError):
            att_size = 0
        clean_attachments.append({
            "name": att_name,
            "saved_name": str(raw_att.get("saved_name") or Path(ws_p).name).strip()[:160],
            "kind": str(raw_att.get("kind") or "document").strip()[:20],
            "workspace_path": ws_p,
            "rel_path": rel_p,
            "mime": str(raw_att.get("mime") or "application/octet-stream").strip()[:100],
            "size": att_size,
            "preview_url": safe_preview,
        })

    extra_dict: dict[str, Any] = {}
    if saved_images:
        extra_dict["images"] = saved_images
    if clean_attachments:
        extra_dict["attachments"] = clean_attachments
    user_extra = extra_dict or None

    att_lines: list[str] = []
    for att in clean_attachments:
        akind = att["kind"]
        ws_p = att["workspace_path"]
        rel_p = att["rel_path"]
        sz = att["size"]
        if akind == "video":
            att_lines.append(
                f'[Attached video: {att["name"]} | workspace_path="{ws_p}" ({sz} bytes)] -> '
                f'Call mcp__media__analyze_video(path="{ws_p}") to inspect sampled frames and describe/understand the video '
                f'(if asked to recreate or generate a similar video, pass a detailed prompt to mcp__comfy__gen_video).'
            )
        elif akind == "audio":
            att_lines.append(f'[Attached audio: {att["name"]} | workspace_path="{ws_p}" ({sz} bytes)]')
        else:
            att_lines.append(
                f'[Attached document: {att["name"]} | workspace_path="{ws_p}" | rel_path="{rel_p}" ({sz} bytes)] -> '
                f'Use mcp__docs__doc_read(path="{ws_p}") for PDF/Office files or read_file(path="{rel_p}") for text/code.'
            )

    display_text = body.text.strip() or (
        "Анализ прикреплённых файлов" if clean_attachments else "[image]"
    )
    prompt_text = body.text.strip() or (
        "Please analyze the attached file(s)." if clean_attachments else "Describe attached image."
    )
    if att_lines:
        prompt_text = f"{prompt_text}\n\n" + "\n".join(att_lines)

    user_content: str | list[dict] | None = None
    if raw_images:
        hydrated = await asyncio.to_thread(lambda: [_hydrate_chat_image_url(img, user) for img in raw_images])
        parts: list[dict] = [{"type": "text", "text": prompt_text}]
        for data_uri in hydrated:
            parts.append({"type": "image_url", "image_url": {"url": data_uri}})
        user_content = parts
    elif att_lines:
        user_content = prompt_text
    queue: asyncio.Queue[dict | None] = asyncio.Queue()
    stream_open = True

    async def emit(event: dict) -> None:
        if stream_open:
            await queue.put(event)

    tid = "turn_" + os.urandom(6).hex()
    cancel_ev = core.register_turn(tid, sid, owner=user, allow_legacy=_allow_legacy(user))

    async def worker() -> None:
        try:
            sig_params = inspect.signature(core.run_turn).parameters
            has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig_params.values())
            extra_kw: dict[str, Any] = {}
            if "turn_id" in sig_params or has_varkw:
                extra_kw["turn_id"] = tid
                extra_kw["cancel_event"] = cancel_ev
            await core.run_turn(
                sid,
                display_text,
                emit,
                body.model,
                history=clean_history,
                user_content=user_content,
                user_extra=user_extra,
                project_id=pid,
                tone=tone,
                custom_tone=(body.custom_tone or ""),
                auto_compact=body.auto_compact,
                thinking=body.thinking,
                effort=body.effort,
                traits=body.traits,
                use_orchestrator=body.use_orchestrator,
                orchestrator_model=body.orchestrator_model,
                agent_mode=body.agent_mode,
                worker_model=body.worker_model,
                review_model=body.review_model,
                auto_review_trigger=body.auto_review_trigger,
                auto_review_max_rounds=body.auto_review_max_rounds,
                owner=user,
                admin_user=USER,
                about_user=body.about_user,
                memory_enabled=body.memory_enabled,
                auto_extract_memory=body.auto_extract_memory,
                temperature=body.temperature,
                top_p=body.top_p,
                max_steps_override=body.max_steps,
                cache_prompt=body.cache_prompt,
                auto_compact_threshold=(
                    body.auto_compact_threshold / 100.0
                    if body.auto_compact_threshold is not None and body.auto_compact_threshold > 1.0
                    else body.auto_compact_threshold
                ),
                ctx_externalize_chars=body.ctx_externalize_chars,
                permission_mode=body.permission_mode,
                disabled_tools=body.disabled_tools,
                ephemeral=is_ephemeral,
                account_profile=body.account_profile,
                model_prompts=body.model_prompts,
                **extra_kw,
            )
        except asyncio.CancelledError:
            pass
        except Exception as exc:  # the daemon must stay up
            log.exception("agent turn failed (native)")
            await queue.put({"type": "error", "text": f"{type(exc).__name__}: {exc}"})
        finally:
            core.unregister_turn(tid)
            await queue.put(None)

    task = asyncio.create_task(worker())
    task.add_done_callback(lambda _t: (core.unregister_turn(tid), queue.put_nowait(None)))
    core.bind_turn_task(tid, task)

    async def events():
        nonlocal stream_open
        disconnected = False
        completed = False
        poll_s = min(0.5, max(0.01, float(SSE_KEEPALIVE_S))) if SSE_KEEPALIVE_S > 0 else 0.5
        try:
            yield "data: " + json.dumps({"type": "session", "id": sid, "turn_id": tid}, ensure_ascii=False) + "\n\n"
            last_emit = time.monotonic()
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=poll_s)
                except asyncio.TimeoutError:
                    if await request.is_disconnected():
                        disconnected = True
                        break
                    now = time.monotonic()
                    if SSE_KEEPALIVE_S > 0 and now - last_emit >= SSE_KEEPALIVE_S:
                        last_emit = now
                        yield ": keepalive\n\n"
                    continue
                if item is None:
                    completed = True
                    break
                if isinstance(item, dict) and item.get("type") in ("done", "error", "cancelled"):
                    completed = True
                yield "data: " + json.dumps(item, ensure_ascii=False) + "\n\n"
                last_emit = time.monotonic()
        except asyncio.CancelledError:
            disconnected = True
            raise
        finally:
            stream_open = False
            if is_ephemeral or (
                body.cancel_on_disconnect and not completed and not core.is_turn_reply_saved(tid)
            ):
                await _cleanup_turn_task(task, cancel_ev)
        if not disconnected:
            yield "data: " + json.dumps({"type": "eof"}) + "\n\n"

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store",
                                      "X-Accel-Buffering": "no"})


if models_api is not None:
    _MODEL_FITS_PATH_RE = re.compile(r"^/api/models/context/[A-Za-z0-9._:/-]+/fits$")

    def _auth_models(request: Request, info: dict[str, Any] = Depends(auth_info_checked)) -> str:
        method = request.method.upper()
        if method not in ("GET", "HEAD", "OPTIONS") and not (
            method == "POST" and _MODEL_FITS_PATH_RE.fullmatch(request.url.path)
        ):
            _require_admin(info)
        return str(info["username"])

    @app.get("/api/models")
    async def api_models_merged(_: str = Depends(auth)) -> JSONResponse:
        status = await models_api.api_models()
        merged = dict(status)
        merged["models"] = [*list(status.get("models") or []), *providers_mod.as_model_cards()]
        merged["orchestrator"] = providers_mod.get_orchestrator()
        merged["review_model"] = providers_mod.get_review_model()
        return JSONResponse(merged)

    app.include_router(models_api.router, dependencies=[Depends(_auth_models)])
