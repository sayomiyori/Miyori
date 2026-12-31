"""HTTP face of the model switchboard. One router, shared by the board and the agent.

    GET  /api/models                   - layout: profiles, roles, cards, context
    POST /api/models/switch            - {role, model, start} switch a role
    POST /api/models/role              - {role, model} bind only, no start
    POST /api/models/launch            - {model} start the profile as declared
    POST /api/models/stop              - {model} stop it
    POST /api/models/restart           - {model} stop and start
    GET  /api/models/gpu               - cards
    GET  /api/models/context/{model}   - effective context budget
    POST /api/models/profile           - {model, spec} register or update
    DELETE /api/models/profile/{model} - remove a profile
    GET  /api/models/check             - catalog conflicts (ports, cards, files)
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from . import registry

router = APIRouter()


class SwitchIn(BaseModel):
    role: str
    model: str
    start: bool = True


class RoleIn(BaseModel):
    role: str
    model: str


class ModelIn(BaseModel):
    model: str


class ProfileIn(BaseModel):
    model: str
    spec: dict


class ContextIn(BaseModel):
    prompt_tokens: int
    max_tokens: int


async def _run(fn, *args, **kwargs):
    """Loading weights takes minutes - never block the event loop."""
    try:
        return await asyncio.to_thread(fn, *args, **kwargs)
    except registry.RegistryError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/api/models")
async def api_models() -> dict:
    return await _run(registry.status)


@router.get("/api/models/gpu")
async def api_gpu() -> dict:
    return {"gpu": await _run(registry.gpus)}


@router.get("/api/models/check")
async def api_check() -> dict:
    return await _run(registry.switch_check)


@router.post("/api/models/context/{model:path}/fits")
async def api_fits(model: str, body: ContextIn) -> dict:
    try:
        allowed = await _run(registry.assert_fits, model, body.prompt_tokens, body.max_tokens)
    except HTTPException as exc:
        return {"ok": False, "error": exc.detail}
    return {"ok": True, "max_tokens": allowed}


@router.get("/api/models/context/{model:path}")
async def api_context(model: str) -> dict:
    return await _run(registry.context_limits, model)


@router.post("/api/models/switch")
async def api_switch(body: SwitchIn) -> dict:
    return await _run(registry.switch, body.role, body.model, body.start)


@router.post("/api/models/role")
async def api_role(body: RoleIn) -> dict:
    return await _run(registry.set_role, body.role, body.model)


@router.post("/api/models/launch")
async def api_launch(body: ModelIn) -> dict:
    return await _run(registry.launch, body.model)


@router.post("/api/models/stop")
async def api_stop(body: ModelIn) -> dict:
    return await _run(registry.stop, body.model)


@router.post("/api/models/restart")
async def api_restart(body: ModelIn) -> dict:
    return await _run(registry.restart, body.model)


@router.post("/api/models/profile")
async def api_profile(body: ProfileIn) -> dict:
    return await _run(registry.upsert_profile, body.model, body.spec, from_http=True)


@router.delete("/api/models/profile/{model:path}")
async def api_drop(model: str) -> dict:
    return await _run(registry.drop_profile, model)
