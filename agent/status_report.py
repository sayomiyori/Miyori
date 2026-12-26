"""Host report exposed as a read-only chat model.

Answers with a snapshot of what is running on the box: loaded models, GPU
memory, disk usage. Useful from a phone or any chat client - no tool calls,
no writes, no shell.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from starlette.responses import JSONResponse, StreamingResponse

MODEL_ID = "miyori_host_report"
TZ = os.environ.get("MIYORI_TIMEZONE", "UTC")
DISK_PATHS = [p for p in os.environ.get("MIYORI_DISK_PATHS", "/").split(",") if p.strip()]


def _safe_tz(name: str):
    clean = (name or "UTC").strip()
    try:
        return ZoneInfo(clean)
    except (ZoneInfoNotFoundError, KeyError, ValueError):
        if clean.lower() in ("europe/moscow", "msk", "utc+3"):
            return timezone(timedelta(hours=3), name="MSK")
        return timezone.utc


def vllm_weights(port: int) -> str:
    """Resolve a serving alias to the weights in the running vLLM command."""
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            if (proc / "comm").read_text().strip() != "vllm":
                continue
            args = (proc / "cmdline").read_bytes().decode(errors="replace").split("\0")
            actual_port = int(args[args.index("--port") + 1]) if "--port" in args else 8000
            if actual_port != port:
                continue
            if "--model" in args:
                return Path(args[args.index("--model") + 1]).name
            if "serve" in args:
                return Path(args[args.index("serve") + 1]).name
        except (OSError, ValueError, IndexError):
            continue
    return ""


def model_lines() -> list[str]:
    from models import registry  # local import: the report must work without a catalog

    ports: set[int] = set()
    lines: list[str] = []
    with httpx.Client(timeout=2, trust_env=False) as client:
        for card in registry.status()["models"]:
            engine, port = card["backend"], card.get("port")
            if not card["online"] or engine not in {"llamacpp", "vllm", "seppia", "command"} or port in ports:
                continue
            ports.add(int(port))
            base = f"http://127.0.0.1:{int(port)}"
            try:
                if engine == "llamacpp":
                    props = client.get(base + "/props").raise_for_status().json()
                    name = Path(props.get("model_path") or card["id"]).name
                    state = {True: "sleeping", False: "loaded"}.get(props.get("is_sleeping"))
                elif engine == "vllm":
                    metrics = client.get(base + "/metrics").raise_for_status().text
                    rows = re.findall(r'^vllm:engine_sleep_state\{([^}]+)\}\s+([\d.]+)', metrics, re.M)
                    awake = [float(value) for labels, value in rows if 'sleep_state="awake"' in labels]
                    alias = re.search(r'model_name="([^"]+)"', rows[0][0]) if rows else None
                    name = vllm_weights(int(port)) or (alias.group(1) if alias else card["id"])
                    state = None
                    if awake:
                        state = "loaded" if all(awake) else "sleeping"
                        if any(awake) and not all(awake):
                            state = "partially in memory"
                else:
                    models_data = client.get(base + "/v1/models").raise_for_status().json().get("data") or []
                    name = (models_data[0].get("id") if models_data and isinstance(models_data[0], dict) else None) or card["id"]
                    state = "loaded"
                lines.append(f"• {name} ({engine}) — {state or 'load state unknown'}")
            except (httpx.HTTPError, ValueError, TypeError):
                lines.append(f"• {card['id']} — load state unknown")
        try:
            models = client.get("http://127.0.0.1:11434/api/ps").raise_for_status().json()["models"]
            lines.extend(f"• {model['name']} (Ollama) — loaded" for model in models)
        except (httpx.HTTPError, ValueError, KeyError):
            pass
    return lines or ["• No language models detected"]


def gpu_lines() -> list[str]:
    data = subprocess.run(
        ["nvidia-smi", "--query-gpu=index,name,memory.free,memory.total",
         "--format=csv,noheader,nounits"],
        check=True, capture_output=True, text=True, timeout=6,
    )
    lines = []
    for row in data.stdout.splitlines():
        if not row.strip() or "," not in row:
            continue
        idx_part, rest = row.split(",", 1)
        tail_parts = rest.rsplit(",", 2)
        if len(tail_parts) != 3:
            continue
        name, free, total = (p.strip() for p in tail_parts)
        lines.append(f"• GPU {idx_part.strip()} · {name}: {int(free) / 1024:.2f} free of "
                     f"{int(total) / 1024:.2f} GiB")
    return lines or ["• No data"]


def disk_lines() -> list[str]:
    lines = []
    for path in DISK_PATHS:
        try:
            usage = shutil.disk_usage(path)
        except OSError:
            continue
        lines.append(f"• {path}: {usage.free / 2**30:.1f} free of {usage.total / 2**30:.1f} GiB")
    return lines or ["• No data"]


def report() -> str:
    stamp = datetime.now(_safe_tz(TZ)).strftime("%Y-%m-%d %H:%M:%S %Z")
    sections = [f"Miyori host report · {stamp}"]
    for title, read in [("Language models", model_lines), ("GPU memory", gpu_lines),
                        ("Disks", disk_lines)]:
        try:
            lines = read()
        except (OSError, ValueError, RuntimeError, KeyError, ImportError,
                subprocess.SubprocessError, httpx.HTTPError):
            lines = ["• Could not read this section"]
        sections.append(title + "\n" + "\n".join(lines))
    return "\n\n".join(sections).replace("\n•", "  \n•")


async def completion(stream: bool):
    content = await asyncio.to_thread(report)
    common = {"id": "chatcmpl-" + uuid.uuid4().hex, "created": int(time.time()),
              "model": MODEL_ID}
    message = {"role": "assistant", "content": content}
    if not stream:
        return JSONResponse({**common, "object": "chat.completion", "choices": [
            {"index": 0, "message": message, "finish_reason": "stop"},
        ]})

    async def events():
        for delta, reason in [(message, None), ({}, "stop")]:
            chunk = {**common, "object": "chat.completion.chunk", "choices": [
                {"index": 0, "delta": delta, "finish_reason": reason},
            ]}
            yield "data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(events(), media_type="text/event-stream")


if __name__ == "__main__":
    print(report())
