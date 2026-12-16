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

from agent import temporal_bridge  # noqa: E402


async def _run(check_only: bool = False) -> int:
    st = temporal_bridge.temporal_status()
    if not st["configured"]:
        print(json.dumps({"ok": False, "error": "MIYORI_TEMPORAL_ADDRESS is not configured"}))
        return 1
    if not st["sdk_installed"]:
        print(json.dumps({"ok": False, "error": "temporalio SDK is not installed"}))
        return 1

    from temporalio.client import Client  # type: ignore
    from temporalio.worker import Worker  # type: ignore

    client = await Client.connect(st["address"], namespace=st["namespace"])
    if check_only:
        print(json.dumps({"ok": True, **st}))
        return 0

    wf_cls, act_fn = temporal_bridge.build_temporal_definitions()
    worker = Worker(
        client,
        task_queue=st["task_queue"],
        workflows=[wf_cls],
        activities=[act_fn],
    )
    await worker.run()
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run Miyori Temporal workflow worker.")
    ap.add_argument("--check", action="store_true", help="Verify Temporal connection and exit.")
    args = ap.parse_args(argv)
    return asyncio.run(_run(check_only=args.check))


if __name__ == "__main__":
    raise SystemExit(main())
