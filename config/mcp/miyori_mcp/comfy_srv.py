"""Content server: image and video generation on the second GPU.

The workflow is API-format JSON saved from ComfyUI, with tokens where the prompt and
the knobs go. One call = queue, poll, fetch, return. Nothing here touches the model card
or the site-assistant card; it only talks to one ComfyUI instance.

Token convention inside the workflow JSON (string values, replaced before queueing):
    "__PROMPT__" "__NEGATIVE__" "__SEED__" "__STEPS__" "__WIDTH__" "__HEIGHT__"
    "__FRAMES__" "__CFG__"
"""

from __future__ import annotations

import json
import os
import random
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
from mcp.server.fastmcp import FastMCP

try:  # Image lives in the public FastMCP surface; keep the import honest if it moves.
    from mcp.server.fastmcp import Image
except ImportError:  # pragma: no cover
    Image = None  # type: ignore[assignment]

from .common import env, env_int, fail, ok

mcp = FastMCP(
    "miyori-comfy",
    host=env("MCP_HOST", "0.0.0.0"),
    port=env_int("COMFY_PORT", 9102),
    stateless_http=True,
)

COMFY_URL = env("COMFY_URL", "http://127.0.0.1:8188").rstrip("/")
COMFY_TIMEOUT = env_int("COMFY_TIMEOUT", 600)
WORKFLOW_DIR = Path(env("COMFY_WORKFLOW_DIR", "/app/workflows"))
OUT_DIR = Path(env("COMFY_OUTPUT_DIR", "/out"))
PUBLIC_BASE = env("COMFY_PUBLIC_BASE", "")


def _load_workflow(name: str) -> dict[str, Any]:
    path = WORKFLOW_DIR / name
    if not path.is_file():
        raise FileNotFoundError(f"workflow not found: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def _fill(node: Any, tokens: dict[str, Any]) -> Any:
    """Replace token strings anywhere in the graph. Values keep their JSON type."""
    if isinstance(node, dict):
        return {k: _fill(v, tokens) for k, v in node.items()}
    if isinstance(node, list):
        return [_fill(v, tokens) for v in node]
    if isinstance(node, str) and node in tokens:
        return tokens[node]
    return node


def _pick_workflow(kind: str, workflow: str) -> str:
    if workflow:
        return workflow
    default = env("COMFY_IMAGE_WORKFLOW", "qwen_image.json")
    if kind == "video":
        default = env("COMFY_VIDEO_WORKFLOW", "wan_video.json")
    return default


def _queue(graph: dict[str, Any]) -> str:
    payload = {"prompt": graph, "client_id": uuid.uuid4().hex}
    with httpx.Client(timeout=60) as client:
        response = client.post(f"{COMFY_URL}/prompt", json=payload)
        response.raise_for_status()
        body = response.json()
    if "prompt_id" not in body:
        raise RuntimeError(f"ComfyUI refused the prompt: {json.dumps(body)[:500]}")
    return body["prompt_id"]


def _history(prompt_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + COMFY_TIMEOUT
    with httpx.Client(timeout=60) as client:
        while time.monotonic() < deadline:
            response = client.get(f"{COMFY_URL}/history/{prompt_id}")
            if response.status_code == 200:
                body = response.json()
                entry = body.get(prompt_id)
                if entry and entry.get("outputs"):
                    return entry
                status = (entry or {}).get("status") or {}
                if status.get("status_str") == "error":
                    raise RuntimeError(f"ComfyUI reported an error: {json.dumps(status)[:800]}")
            time.sleep(1.0)
    raise TimeoutError(f"no result after {COMFY_TIMEOUT}s (prompt_id={prompt_id})")


def _collect(entry: dict[str, Any]) -> list[dict[str, str]]:
    files: list[dict[str, str]] = []
    for node in (entry.get("outputs") or {}).values():
        for key in ("images", "gifs", "videos"):
            for item in node.get(key) or []:
                if isinstance(item, dict) and item.get("filename"):
                    files.append(
                        {
                            "filename": item["filename"],
                            "subfolder": item.get("subfolder", ""),
                            "type": item.get("type", "output"),
                        }
                    )
    return files


def _fetch(item: dict[str, str]) -> tuple[bytes, str]:
    params = {
        "filename": item["filename"],
        "subfolder": item.get("subfolder", ""),
        "type": item.get("type", "output"),
    }
    with httpx.Client(timeout=120) as client:
        response = client.get(f"{COMFY_URL}/view", params=params)
        response.raise_for_status()
        return response.content, item["filename"]


@mcp.tool()
def comfy_status() -> str:
    """Report the ComfyUI queue and the card it is running on."""
    try:
        with httpx.Client(timeout=15) as client:
            queue = client.get(f"{COMFY_URL}/queue").json()
            stats = client.get(f"{COMFY_URL}/system_stats").json()
        running = len(queue.get("queue_running") or [])
        pending = len(queue.get("queue_pending") or [])
        devices = [
            {
                "name": d.get("name"),
                "vram_total": d.get("vram_total"),
                "vram_free": d.get("vram_free"),
            }
            for d in stats.get("devices") or []
        ]
        return ok(running=running, pending=pending, devices=devices, url=COMFY_URL)
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}", url=COMFY_URL)


@mcp.tool()
def comfy_workflows() -> str:
    """List the workflow templates available to the generation tools."""
    try:
        if not WORKFLOW_DIR.is_dir():
            return fail(f"workflow directory missing: {WORKFLOW_DIR}")
        files = sorted(p.name for p in WORKFLOW_DIR.glob("*.json"))
        return ok(directory=str(WORKFLOW_DIR), workflows=files)
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}")


@mcp.tool()
def gen_image(
    prompt: str,
    negative: str = "",
    seed: int = -1,
    steps: int = 28,
    width: int = 1024,
    height: int = 1024,
    cfg: float = 4.0,
    workflow: str = "",
) -> Any:
    """Generate one image on the content card and return it inline.

    Args:
        prompt: What to draw. Be specific; this text goes straight into the graph.
        negative: What to avoid.
        seed: -1 for random.
        steps: Sampling steps; 20-30 is the usual sweet spot.
        width/height: Pixels. Keep to the model's trained grid (1024 multiples).
        cfg: Guidance scale.
        workflow: Template name from comfy_workflows; empty uses the default.
    """
    try:
        name = _pick_workflow("image", workflow)
        graph = _load_workflow(name)
        graph = _fill(
            graph,
            {
                "__PROMPT__": prompt,
                "__NEGATIVE__": negative,
                "__SEED__": random.randint(0, 2**31 - 1) if seed < 0 else int(seed),
                "__STEPS__": int(steps),
                "__WIDTH__": int(width),
                "__HEIGHT__": int(height),
                "__CFG__": float(cfg),
            },
        )
        prompt_id = _queue(graph)
        files = _collect(_history(prompt_id))
        if not files:
            return fail("workflow produced no files", prompt_id=prompt_id)

        item = files[0]
        blob, filename = _fetch(item)
        if Image is None:  # pragma: no cover
            return ok(prompt_id=prompt_id, filename=filename, bytes=len(blob))
        return [Image(data=blob, format="png")]
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}", prompt=prompt[:200])


@mcp.tool()
def gen_video(
    prompt: str,
    negative: str = "",
    seed: int = -1,
    steps: int = 24,
    frames: int = 81,
    width: int = 832,
    height: int = 480,
    cfg: float = 3.5,
    workflow: str = "",
) -> str:
    """Generate a short video on the content card and return a link to the file.

    Chat clients cannot inline mp4 reliably, so the result is a URL plus the server path.

    Args:
        prompt: Motion and content description.
        frames: Frame count; the model's own limit wins.
        steps/width/height/cfg: Sampler knobs; defaults are tuned for a 5-second clip.
    """
    try:
        name = _pick_workflow("video", workflow)
        graph = _load_workflow(name)
        graph = _fill(
            graph,
            {
                "__PROMPT__": prompt,
                "__NEGATIVE__": negative,
                "__SEED__": random.randint(0, 2**31 - 1) if seed < 0 else int(seed),
                "__STEPS__": int(steps),
                "__FRAMES__": int(frames),
                "__WIDTH__": int(width),
                "__HEIGHT__": int(height),
                "__CFG__": float(cfg),
            },
        )
        prompt_id = _queue(graph)
        files = _collect(_history(prompt_id))
        if not files:
            return fail("workflow produced no files", prompt_id=prompt_id)

        OUT_DIR.mkdir(parents=True, exist_ok=True)
        saved: list[dict[str, Any]] = []
        for item in files[:4]:
            blob, filename = _fetch(item)
            target = OUT_DIR / filename
            target.write_bytes(blob)
            saved.append(
                {
                    "file": str(target),
                    "bytes": len(blob),
                    "url": f"{PUBLIC_BASE}/{filename}" if PUBLIC_BASE else "",
                }
            )
        return ok(prompt_id=prompt_id, files=saved)
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}", prompt=prompt[:200])


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
