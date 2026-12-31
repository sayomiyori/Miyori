#!/usr/bin/env python3
"""Standalone Temporal worker for Miyori durable workflows (U-1)."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent import temporal_bridge, workflows  # noqa: E402


async def _connect_with_retry(address: str, namespace: str, *, check_only: bool) -> object:
    from temporalio.client import Client  # type: ignore

    max_attempts = 1 if check_only else 15
    delay = 1.0
    last_exc: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            return await Client.connect(address, namespace=namespace)
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if attempt >= max_attempts:
                break
            await asyncio.sleep(delay)
            delay = min(5.0, delay * 1.5)
    assert last_exc is not None
    raise last_exc


async def _run(check_only: bool = False) -> int:
    st = temporal_bridge.temporal_status()
    if not st["configured"]:
        print(json.dumps({"ok": False, "error": "MIYORI_TEMPORAL_ADDRESS is not configured"}))
        return 1
    if not st["sdk_installed"]:
        print(json.dumps({"ok": False, "error": "temporalio SDK is not installed"}))
        return 1

    from temporalio.worker import Worker  # type: ignore

    try:
        client = await _connect_with_retry(st["address"], st["namespace"], check_only=check_only)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}))
        return 1
    if check_only:
        print(json.dumps({"ok": True, **st}))
        return 0

    temporal_bridge.set_step_handler(workflows.default_temporal_step_handler)
    wf_cls, act_fn = temporal_bridge.build_temporal_definitions()
    worker = Worker(
        client,
        task_queue=st["task_queue"],
        workflows=[wf_cls],
        activities=[act_fn],
    )
    try:
        await worker.run()
    finally:
        try:
            from agent import core as agent_core
            await asyncio.to_thread(agent_core.shutdown_mcp)
        except Exception:
            pass
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run Miyori Temporal workflow worker.")
    ap.add_argument("--check", action="store_true", help="Verify Temporal connection and exit.")
    args = ap.parse_args(argv)
    return asyncio.run(_run(check_only=args.check))


if __name__ == "__main__":
    raise SystemExit(main())
