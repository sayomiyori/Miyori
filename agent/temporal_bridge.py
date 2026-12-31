"""Optional Temporal Server bridge for multi-day durable workflows (U-1 / ADR-0008).

Uses lazy ``temporalio`` imports so Miyori runs with zero extra mandatory dependencies
when ``MIYORI_TEMPORAL_ADDRESS`` is unset.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
import importlib.util
import os
from typing import Any, Awaitable, Callable
import weakref

_CLIENT_CACHE: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[tuple[str, str], Any]] = (
    weakref.WeakKeyDictionary()
)
_CLIENT_LOCKS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = weakref.WeakKeyDictionary()
_STEP_HANDLER: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]] | None = None


def set_step_handler(handler: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]] | None) -> None:
    """Register an async step executor for Temporal worker activities."""
    global _STEP_HANDLER
    _STEP_HANDLER = handler


def _address() -> str:
    return (os.environ.get("MIYORI_TEMPORAL_ADDRESS") or "").strip()


def _namespace() -> str:
    return (os.environ.get("MIYORI_TEMPORAL_NAMESPACE") or "default").strip() or "default"


def _task_queue() -> str:
    return (os.environ.get("MIYORI_TEMPORAL_TASK_QUEUE") or "miyori-workflows").strip() or "miyori-workflows"


def sdk_installed() -> bool:
    return importlib.util.find_spec("temporalio") is not None


def temporal_status() -> dict[str, Any]:
    addr = _address()
    return {
        "ok": True,
        "configured": bool(addr),
        "sdk_installed": sdk_installed(),
        "address": addr,
        "namespace": _namespace(),
        "task_queue": _task_queue(),
    }


async def _connect(client_factory: Callable[..., Awaitable[Any]] | None = None):
    addr = _address()
    if not addr:
        raise RuntimeError("MIYORI_TEMPORAL_ADDRESS is not configured")
    ns = _namespace()
    if client_factory is not None:
        return await client_factory(addr, namespace=ns)
    loop = asyncio.get_running_loop()
    loop_cache = _CLIENT_CACHE.setdefault(loop, {})
    key = (addr, ns)
    cached = loop_cache.get(key)
    if cached is not None:
        return cached
    lock = _CLIENT_LOCKS.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _CLIENT_LOCKS[loop] = lock
    async with lock:
        loop_cache = _CLIENT_CACHE.setdefault(loop, {})
        cached = loop_cache.get(key)
        if cached is not None:
            return cached
        try:
            from temporalio.client import Client  # type: ignore
        except ImportError as exc:
            raise RuntimeError("temporalio SDK is not installed") from exc
        cli = await Client.connect(addr, namespace=ns)
        loop_cache[key] = cli
        return cli


async def start_temporal_workflow(
    wf_id: str,
    title: str,
    steps: list[dict[str, Any]],
    *,
    owner: str = "",
    session_id: str = "",
    client_factory: Callable[..., Awaitable[Any]] | None = None,
) -> dict[str, Any]:
    if not _address():
        return {"ok": False, "error": "MIYORI_TEMPORAL_ADDRESS is not configured"}
    try:
        client = await _connect(client_factory)
        tq = _task_queue()
        handle = await client.start_workflow(
            "MiyoriWorkflow",
            {
                "workflow_id": wf_id,
                "title": title,
                "owner": owner,
                "session_id": session_id,
                "steps": steps,
            },
            id=wf_id,
            task_queue=tq,
        )
        return {
            "ok": True,
            "workflow_id": wf_id,
            "run_id": getattr(handle, "first_execution_run_id", None) or getattr(handle, "run_id", ""),
            "address": _address(),
            "namespace": _namespace(),
            "task_queue": tq,
        }
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


async def describe_temporal_workflow(
    wf_id: str,
    *,
    client_factory: Callable[..., Awaitable[Any]] | None = None,
) -> dict[str, Any]:
    if not _address():
        return {"ok": False, "error": "MIYORI_TEMPORAL_ADDRESS is not configured"}
    try:
        client = await _connect(client_factory)
        handle = client.get_workflow_handle(wf_id)
        desc = await handle.describe()
        status = getattr(desc, "status", None)
        status_str = getattr(status, "name", None) or str(status or "UNKNOWN")
        return {
            "ok": True,
            "workflow_id": wf_id,
            "status": status_str,
            "run_id": getattr(desc, "run_id", ""),
        }
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


async def cancel_temporal_workflow(
    wf_id: str,
    *,
    client_factory: Callable[..., Awaitable[Any]] | None = None,
) -> dict[str, Any]:
    if not _address():
        return {"ok": False, "error": "MIYORI_TEMPORAL_ADDRESS is not configured"}
    try:
        client = await _connect(client_factory)
        handle = client.get_workflow_handle(wf_id)
        await handle.cancel()
        return {"ok": True, "workflow_id": wf_id, "cancelled": True}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


if sdk_installed():
    from temporalio import activity as _t_activity, workflow as _t_workflow  # type: ignore
    from temporalio.common import RetryPolicy as _T_RetryPolicy  # type: ignore

    @_t_activity.defn
    async def run_miyori_step(payload: dict[str, Any]) -> dict[str, Any]:
        if _STEP_HANDLER is None:
            raise RuntimeError("Temporal step handler is not configured; call temporal_bridge.set_step_handler()")
        return await _STEP_HANDLER(payload)

    @_t_workflow.defn
    class MiyoriWorkflow:
        @_t_workflow.run
        async def run(self, payload: dict[str, Any]) -> dict[str, Any]:
            wf_id = str(payload.get("workflow_id") or "")
            owner = str(payload.get("owner") or "")
            session_id = str(payload.get("session_id") or "")
            steps = list(payload.get("steps") or [])
            results: list[dict[str, Any]] = []
            policy = _T_RetryPolicy(maximum_attempts=3)
            for idx, st in enumerate(steps):
                step_payload = st if isinstance(st, dict) else {"name": str(st)}
                step_payload = {
                    "workflow_id": wf_id,
                    "owner": owner,
                    "session_id": session_id,
                    "step_idx": idx,
                    **step_payload,
                }
                res = await _t_workflow.execute_activity(
                    run_miyori_step,
                    step_payload,
                    start_to_close_timeout=timedelta(minutes=5),
                    retry_policy=policy,
                )
                results.append(res)
            return {"ok": True, "workflow_id": wf_id, "results": results}
else:
    run_miyori_step = None
    MiyoriWorkflow = None


def build_temporal_definitions():
    """Return ``(MiyoriWorkflow, run_miyori_step)`` when ``temporalio`` is installed."""
    if MiyoriWorkflow is None or run_miyori_step is None:
        raise RuntimeError("temporalio SDK is not installed")
    return MiyoriWorkflow, run_miyori_step
