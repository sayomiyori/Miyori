"""Content server: image, video, and upscaling on GPU 2.

Talks either to the unified GPU 2 media router (default ``http://127.0.0.1:8180``:
FLUX.2-Klein, MiniMax-H3, RelayVSR, SeedVR2, PULSE/DAT2/Kandinsky/Artegra, plus
on-demand ComfyUI for Wan2.2 and Z-Image-Turbo) or directly to a raw ComfyUI
instance (``COMFY_MODE=direct``).
"""

from __future__ import annotations

import base64
import json
import random
import re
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

from .common import DEFAULT_WORKSPACE, env, env_int, fail, mcp_transport_security, ok, resolve_path, run_mcp_http

mcp = FastMCP(
    "miyori-comfy",
    host=env("MCP_HOST", "127.0.0.1"),
    port=env_int("COMFY_PORT", 9102),
    stateless_http=True,
    transport_security=mcp_transport_security(),
)

COMFY_URL = env("COMFY_URL", "http://127.0.0.1:8180").rstrip("/")
COMFY_MODE = env("COMFY_MODE", "auto").lower()
COMFY_TIMEOUT = env_int("COMFY_TIMEOUT", 600)
WORKFLOW_DIR = Path(env("COMFY_WORKFLOW_DIR", "/app/workflows"))
OUT_DIR = Path(env("COMFY_OUTPUT_DIR", "/out"))
PUBLIC_BASE = env("COMFY_PUBLIC_BASE", "")

DEFAULT_IMAGE_MODEL = env("COMFY_IMAGE_MODEL", "flux2-klein")
DEFAULT_VIDEO_MODEL = env("COMFY_VIDEO_MODEL", "minimax-h3")
DEFAULT_UPSCALE_MODEL = env("COMFY_UPSCALE_MODEL", "pulse2x")

ROUTER_MODELS = {
    "image": ["flux2-klein", "z-image-turbo"],
    "video": [
        "minimax-h3",
        "minimax-h3-fast",
        "minimax-h3-full",
        "wan2.2-a14b",
        "wan2.2-a14b-hq",
        "wan2.2-5b",
    ],
    "upscale": [
        "pulse2x",
        "realplksr",
        "dat2",
        "kandinsky-sr",
        "artegra-dehalo",
        "relayvsr",
        "seedvr2",
        "artegra-v6",
    ],
}


def _normalize_minimax_frames(frames: int) -> int:
    """Snap MiniMax-H3 frame counts to the nearest valid 17*k + 5 (k >= 1)."""
    if frames <= 22:
        return 22
    k = max(1, round((frames - 5) / 17))
    return 17 * k + 5


def _detect_mode(client: httpx.Client) -> str:
    if COMFY_MODE in {"router", "direct"}:
        return COMFY_MODE
    try:
        response = client.get(f"{COMFY_URL}/health", timeout=3.0)
        if response.status_code in {200, 503}:
            body = response.json()
            if isinstance(body, dict) and ("active_profile" in body or "backends" in body):
                return "router"
    except Exception:  # noqa: BLE001
        pass
    return "direct"


def _load_workflow(name: str) -> dict[str, Any]:
    clean = (name or "").strip()
    if not clean:
        raise ValueError("workflow name is empty")
    wf_root = WORKFLOW_DIR.resolve()
    candidate = Path(clean)
    if candidate.is_absolute():
        raise PermissionError(f"workflow path must be relative to {wf_root}: {clean}")
    path = (wf_root / candidate).resolve()
    if wf_root not in path.parents or path.suffix.lower() != ".json":
        raise PermissionError(f"workflow path outside {wf_root}: {clean}")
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
    default = env("COMFY_IMAGE_WORKFLOW", "template_image.json")
    if kind == "video":
        default = env("COMFY_VIDEO_WORKFLOW", "template_video.json")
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
        if not isinstance(node, dict):
            continue
        for items in node.values():
            if not isinstance(items, list):
                continue
            for item in items:
                if isinstance(item, dict) and item.get("filename"):
                    files.append(
                        {
                            "filename": str(item["filename"]),
                            "subfolder": str(item.get("subfolder", "")),
                            "type": str(item.get("type", "output")),
                        }
                    )
    return files


def _fetch(item: dict[str, str], client: httpx.Client | None = None) -> tuple[bytes, str]:
    params = {
        "filename": item["filename"],
        "subfolder": item.get("subfolder", ""),
        "type": item.get("type", "output"),
    }
    if client is not None:
        response = client.get(f"{COMFY_URL}/view", params=params)
        response.raise_for_status()
        return response.content, Path(item["filename"]).name
    with httpx.Client(timeout=120) as owned:
        response = owned.get(f"{COMFY_URL}/view", params=params)
        response.raise_for_status()
        return response.content, Path(item["filename"]).name


def _save_output(filename: str, blob: bytes) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    target = OUT_DIR / Path(filename).name
    target.write_bytes(blob)
    return target


_USER_MEDIA_SUBDIR_RE = re.compile(r"^users/[A-Za-z0-9._-]+/media$")
_VIDEO_CONTENT_PATH_RE = re.compile(r"^/v1/videos/[A-Za-z0-9._-]+/content$")


def _mirror_workspace_media(filename: str, blob: bytes, output_subdir: str = "") -> str:
    """Copy generated output into WORKSPACE/media/ (or users/<owner>/media) when mounted."""
    ws = DEFAULT_WORKSPACE
    if not ws.is_dir():
        return ""
    clean_sub = (output_subdir or "").strip().strip("/")
    if clean_sub:
        if not _USER_MEDIA_SUBDIR_RE.fullmatch(clean_sub):
            raise ValueError("invalid output_subdir")
        rel_dir = clean_sub
    else:
        rel_dir = "media"
    ws_root = ws.resolve()
    media_dir = (ws_root / rel_dir).resolve()
    if ws_root not in media_dir.parents:
        raise ValueError("output_subdir escapes workspace")
    media_dir.mkdir(parents=True, exist_ok=True)
    clean_name = Path(filename).name
    (media_dir / clean_name).write_bytes(blob)
    return f"{rel_dir}/{clean_name}"


def _resolve_media_input(raw: str) -> Path:
    """Resolve input path inside WORKSPACE/DOCS_ROOTS or OUT_DIR."""
    try:
        return resolve_path(raw, must_exist=True)
    except (PermissionError, FileNotFoundError):
        candidate = Path(str(raw).strip())
        out_root = OUT_DIR.resolve()
        if not candidate.is_absolute():
            candidate = out_root / candidate
        resolved = candidate.resolve()
        if (resolved == out_root or out_root in resolved.parents) and resolved.is_file():
            return resolved
        raise


def _router_post(client: httpx.Client, path: str, payload: dict[str, Any]) -> dict[str, Any]:
    response = client.post(f"{COMFY_URL}{path}", json=payload)
    if response.status_code >= 400:
        raise RuntimeError(
            f"media router HTTP {response.status_code} on {path}: {response.text[:600]}"
        )
    body = response.json()
    if not isinstance(body, dict):
        raise RuntimeError(f"unexpected JSON response from {path}: {type(body).__name__}")
    return body


def _extract_image_from_router(
    client: httpx.Client, body: dict[str, Any], prefix: str
) -> tuple[bytes, str]:
    data = body.get("data")
    if isinstance(data, list) and data and isinstance(data[0], dict):
        b64 = data[0].get("b64_png") or data[0].get("b64_json")
        if b64:
            blob = base64.b64decode(b64, validate=True)
            return blob, f"{prefix}_{uuid.uuid4().hex[:8]}.png"
    b64_top = body.get("b64_png") or body.get("b64_json")
    if b64_top:
        blob = base64.b64decode(b64_top, validate=True)
        return blob, f"{prefix}_{uuid.uuid4().hex[:8]}.png"
    files = _collect(body)
    if files:
        return _fetch(files[0], client=client)
    raise RuntimeError(f"router returned no image data: {json.dumps(body)[:400]}")


@mcp.tool()
def comfy_status(switch_profile: str = "") -> str:
    """Report the GPU 2 media router (or direct ComfyUI) state and optionally switch profile."""
    try:
        with httpx.Client(timeout=15) as client:
            mode = _detect_mode(client)
            if mode == "router":
                if switch_profile.strip():
                    sw = client.post(
                        f"{COMFY_URL}/v1/profile",
                        json={"profile": switch_profile.strip()},
                        timeout=180,
                    )
                    if sw.status_code >= 400:
                        return fail(
                            f"profile switch HTTP {sw.status_code}: {sw.text[:400]}",
                            mode="router",
                            url=COMFY_URL,
                        )
                health_resp = client.get(f"{COMFY_URL}/health")
                health = health_resp.json() if health_resp.content else {}
                prof_resp = client.get(f"{COMFY_URL}/v1/profile")
                prof = prof_resp.json() if prof_resp.status_code == 200 else {}
                return ok(
                    mode="router",
                    status=health.get("status", "unknown"),
                    active_profile=prof.get("active_profile") or health.get("active_profile"),
                    available_profiles=prof.get("available_profiles", ["daily", "tela-full", "comfy"]),
                    active_model=health.get("active_model"),
                    always_on_healthy=health.get("always_on_healthy"),
                    backends=health.get("backends", {}),
                    url=COMFY_URL,
                )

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
        return ok(mode="direct", running=running, pending=pending, devices=devices, url=COMFY_URL)
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}", url=COMFY_URL)


@mcp.tool()
def comfy_workflows() -> str:
    """List available media router models and ComfyUI workflow templates."""
    try:
        files = sorted(p.name for p in WORKFLOW_DIR.glob("*.json")) if WORKFLOW_DIR.is_dir() else []
        return ok(
            directory=str(WORKFLOW_DIR),
            workflows=files,
            router_models=ROUTER_MODELS,
            defaults={
                "image": DEFAULT_IMAGE_MODEL,
                "video": DEFAULT_VIDEO_MODEL,
                "upscale": DEFAULT_UPSCALE_MODEL,
            },
        )
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}")


@mcp.tool()
def gen_image(
    prompt: str,
    negative: str = "",
    negative_prompt: str = "",
    seed: int = -1,
    steps: int = 0,
    width: int = 1024,
    height: int = 1024,
    cfg: float = 0.0,
    model: str = "",
    workflow: str = "",
    image_path: str = "",
    variants: int = 1,
) -> Any:
    """Generate 1..4 image variants on GPU 2 and return them inline.

    Args:
        prompt: Scene or visual prompt.
        negative: Negative prompt alias.
        negative_prompt: Negative prompt.
        seed: -1 for random (variant i uses resolved_seed + i).
        steps: Sampling steps (0 picks the model default: 4 for flux2-klein, 8 for z-image-turbo).
        width/height: Pixels (keep to multiples of 64/16).
        cfg: Guidance scale (0 picks the model default).
        model: Router model id (flux2-klein | z-image-turbo).
        workflow: Optional API-format workflow filename inside COMFY_WORKFLOW_DIR.
        image_path: Optional reference image path (reserved for img2img/edit templates).
        variants: Number of variants to generate (1..4).
    """
    try:
        ref_image = str(image_path or "").strip()
        if ref_image:
            return fail(
                "image_path is not supported by text-to-image gen_image (use upscale_image or a dedicated img2img workflow)",
                image_path=ref_image,
            )
        neg = (negative or negative_prompt).strip()
        req_w = int(width)
        req_h = int(height)
        req_steps = int(steps)
        req_cfg = float(cfg)
        if not (64 <= req_w <= 2048 and 64 <= req_h <= 2048):
            return fail("width and height must be between 64 and 2048", width=req_w, height=req_h)
        if not (0 <= req_steps <= 100):
            return fail("steps must be between 0 and 100", steps=req_steps)
        if not (0.0 <= req_cfg <= 30.0):
            return fail("cfg must be between 0.0 and 30.0", cfg=req_cfg)
        n_variants = max(1, min(int(variants or 1), 4))
        resolved_seed = random.randint(0, 2**31 - 1) if seed < 0 else int(seed)
        blobs: list[bytes] = []
        saved_files: list[dict[str, Any]] = []
        chosen_out = model or DEFAULT_IMAGE_MODEL

        with httpx.Client(timeout=COMFY_TIMEOUT) as client:
            mode = _detect_mode(client)
            if mode == "router":
                chosen = (model or ("z-image-turbo" if workflow else DEFAULT_IMAGE_MODEL)).strip()
                chosen_out = chosen
                for i in range(n_variants):
                    v_seed = resolved_seed + i
                    if workflow:
                        try:
                            wf_data = _load_workflow(workflow)
                        except FileNotFoundError as exc:
                            return fail(
                                f"{exc}. In router mode, omit 'workflow' and pass 'model' directly "
                                "(e.g. flux2-klein, z-image-turbo).",
                                model=chosen,
                            )
                        graph = _fill(
                            wf_data,
                            {
                                "__PROMPT__": prompt,
                                "__NEGATIVE__": neg,
                                "__SEED__": v_seed,
                                "__STEPS__": int(steps) if steps > 0 else 8,
                                "__WIDTH__": int(width),
                                "__HEIGHT__": int(height),
                                "__CFG__": float(cfg) if cfg > 0 else 1.0,
                            },
                        )
                        payload: dict[str, Any] = {"model": chosen, "prompt": graph, "wait": True}
                    else:
                        payload = {
                            "model": chosen,
                            "prompt": prompt,
                            "width": int(width),
                            "height": int(height),
                            "seed": v_seed,
                            "wait": True,
                        }
                        if "z-image" in chosen.lower():
                            payload["steps"] = int(steps) if steps > 0 else 8
                            payload["cfg"] = float(cfg) if cfg > 0 else 1.0
                        else:
                            payload["steps"] = int(steps) if steps > 0 else 4
                            payload["cfg_scale"] = float(cfg) if cfg > 0 else 1.0
                        if neg:
                            payload["negative_prompt"] = neg
                    body = _router_post(client, "/v1/images/generations", payload)
                    blob, filename = _extract_image_from_router(
                        client, body, chosen.replace(".", "_")
                    )
                    saved = _save_output(filename, blob)
                    blobs.append(blob)
                    saved_files.append({"file": str(saved), "filename": saved.name, "seed": v_seed, "bytes": len(blob)})
                if Image is None:  # pragma: no cover
                    first = saved_files[0]
                    return ok(model=chosen_out, count=len(saved_files), files=saved_files, **first)
                return [Image(data=b, format="png") for b in blobs]

        name = _pick_workflow("image", workflow)
        for i in range(n_variants):
            v_seed = resolved_seed + i
            graph = _fill(
                _load_workflow(name),
                {
                    "__PROMPT__": prompt,
                    "__NEGATIVE__": neg,
                    "__SEED__": v_seed,
                    "__STEPS__": int(steps) if steps > 0 else 28,
                    "__WIDTH__": int(width),
                    "__HEIGHT__": int(height),
                    "__CFG__": float(cfg) if cfg > 0 else 4.0,
                },
            )
            prompt_id = _queue(graph)
            files = _collect(_history(prompt_id))
            if not files:
                return fail("workflow produced no files", prompt_id=prompt_id)
            blob, filename = _fetch(files[0])
            saved = _save_output(filename, blob)
            blobs.append(blob)
            saved_files.append({"prompt_id": prompt_id, "file": str(saved), "filename": saved.name, "seed": v_seed, "bytes": len(blob)})
        if Image is None:  # pragma: no cover
            first = saved_files[0]
            return ok(count=len(saved_files), files=saved_files, **first)
        return [Image(data=b, format="png") for b in blobs]
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}", prompt=prompt[:200])


@mcp.tool()
def gen_video(
    prompt: str,
    negative: str = "",
    negative_prompt: str = "",
    seed: int = -1,
    steps: int = 0,
    frames: int = 39,
    width: int = 832,
    height: int = 480,
    cfg: float = 0.0,
    model: str = "",
    workflow: str = "",
    image_path: str = "",
    output_subdir: str = "",
) -> str:
    """Generate a short video on GPU 2 and return saved output paths.

    Args:
        prompt: Motion and content description.
        negative: Negative prompt alias.
        negative_prompt: Negative prompt.
        frames: Frame count (MiniMax-H3 snaps to nearest 17*k + 5: 22, 39, 56, 73...).
        steps/width/height/cfg: Sampler knobs (0 picks model default).
        model: Router model id (minimax-h3 | minimax-h3-fast | minimax-h3-full | wan2.2-a14b | wan2.2-a14b-hq | wan2.2-5b).
        workflow: Optional API-format workflow filename inside COMFY_WORKFLOW_DIR.
        image_path: Optional init/reference image path.
    """
    try:
        ref_image = str(image_path or "").strip()
        if ref_image:
            return fail(
                "image_path is not supported by text-to-video gen_video on this endpoint",
                image_path=ref_image,
            )
        neg = (negative or negative_prompt).strip()
        v_w = int(width)
        v_h = int(height)
        v_frames = int(frames)
        v_steps = int(steps)
        v_cfg = float(cfg)
        if not (64 <= v_w <= 1920 and 64 <= v_h <= 1920 and (v_w * v_h) <= (1920 * 1080)):
            return fail("video width/height must be 64..1920 and within 1080p pixel budget", width=v_w, height=v_h)
        if not (0 <= v_frames <= 161):
            return fail("frames must be between 0 and 161", frames=v_frames)
        if not (0 <= v_steps <= 100):
            return fail("steps must be between 0 and 100", steps=v_steps)
        if not (0.0 <= v_cfg <= 30.0):
            return fail("cfg must be between 0.0 and 30.0", cfg=v_cfg)
        resolved_seed = random.randint(0, 2**31 - 1) if seed < 0 else int(seed)
        with httpx.Client(timeout=max(COMFY_TIMEOUT, 600.0)) as client:
            mode = _detect_mode(client)
            if mode == "router":
                chosen = (model or ("wan2.2-a14b" if workflow else DEFAULT_VIDEO_MODEL)).strip()
                low = chosen.lower()
                if workflow:
                    f_cnt = int(frames) if frames > 0 else 49
                    try:
                        wf_data = _load_workflow(workflow)
                    except FileNotFoundError as exc:
                        return fail(
                            f"{exc}. In router mode, omit 'workflow' and pass 'model' directly "
                            "(e.g. minimax-h3-full, wan2.2-a14b-hq, flux2-klein).",
                            model=chosen,
                        )
                    graph = _fill(
                        wf_data,
                        {
                            "__PROMPT__": prompt,
                            "__NEGATIVE__": neg,
                            "__SEED__": resolved_seed,
                            "__STEPS__": int(steps) if steps > 0 else 4,
                            "__FRAMES__": f_cnt,
                            "__WIDTH__": int(width),
                            "__HEIGHT__": int(height),
                            "__CFG__": float(cfg) if cfg > 0 else 1.0,
                        },
                    )
                    body = _router_post(client, "/v1/videos", {"model": chosen, "prompt": graph, "wait": True})
                else:
                    if "minimax-h3" in low:
                        is_hq_mm = "full" in low or "hq" in low
                        f_cnt = _normalize_minimax_frames(int(frames) if frames > 0 else (49 if is_hq_mm else 39))
                        s_cnt = int(steps) if steps > 0 else (35 if is_hq_mm else 25)
                        c_val = float(cfg) if cfg > 0 else 1.0
                        req_w = max(256, (int(width) // 32) * 32)
                        req_h = max(256, (int(height) // 32) * 32)
                    else:
                        f_cnt = int(frames) if frames > 0 else 49
                        is_5b = "5b" in low
                        is_hq_wan = "hq" in low or "full" in low or "quality" in low
                        s_cnt = int(steps) if steps > 0 else (28 if is_hq_wan else (20 if is_5b else 4))
                        c_val = float(cfg) if cfg > 0 else (4.0 if is_hq_wan else (5.0 if is_5b else 1.0))
                        req_w = int(width)
                        req_h = int(height)
                    payload: dict[str, Any] = {
                        "model": chosen,
                        "prompt": prompt,
                        "width": req_w,
                        "height": req_h,
                        "frames": f_cnt,
                        "steps": s_cnt,
                        "cfg": c_val,
                        "seed": resolved_seed,
                        "wait": True,
                    }
                    if neg:
                        payload["negative_prompt"] = neg
                    body = _router_post(client, "/v1/videos", payload)

                saved: list[dict[str, Any]] = []
                if body.get("outputs"):
                    files = _collect(body)
                    if not files:
                        return fail("workflow produced no files", model=chosen, prompt_id=body.get("prompt_id"))
                    for item in files[:4]:
                        blob, filename = _fetch(item, client=client)
                        target = _save_output(filename, blob)
                        ws_path = _mirror_workspace_media(target.name, blob, output_subdir)
                        saved.append(
                            {
                                "file": str(target),
                                "workspace_path": ws_path,
                                "bytes": len(blob),
                                "url": f"{PUBLIC_BASE}/{target.name}" if PUBLIC_BASE else "",
                            }
                        )
                    return ok(model=chosen, frames=f_cnt, prompt_id=body.get("prompt_id"), files=saved)

                if body.get("status") == "failed":
                    return fail(f"video generation failed: {json.dumps(body)[:400]}", model=chosen)
                content_path = body.get("content_path") or (
                    f"/v1/videos/{body['id']}/content" if body.get("id") else ""
                )
                if not content_path:
                    return fail(f"router returned no video location: {json.dumps(body)[:400]}", model=chosen)
                if (
                    not isinstance(content_path, str)
                    or not _VIDEO_CONTENT_PATH_RE.fullmatch(content_path)
                    or content_path.split("/")[3] in (".", "..")
                ):
                    return fail(f"router returned invalid video content_path: {content_path!r}", model=chosen)
                vid_resp = client.get(f"{COMFY_URL}{content_path}", timeout=120)
                vid_resp.raise_for_status()
                blob = vid_resp.content
                job_id = str(body.get("id") or uuid.uuid4().hex[:8])
                filename = f"{chosen.replace('.', '_')}_{job_id}.mp4"
                target = _save_output(filename, blob)
                ws_path = _mirror_workspace_media(target.name, blob, output_subdir)
                saved.append(
                    {
                        "file": str(target),
                        "workspace_path": ws_path,
                        "bytes": len(blob),
                        "url": f"{COMFY_URL}{content_path}",
                    }
                )
                return ok(model=chosen, frames=f_cnt, job_id=job_id, files=saved)

        f_direct = int(frames) if frames > 0 else 81
        name = _pick_workflow("video", workflow)
        graph = _fill(
            _load_workflow(name),
            {
                "__PROMPT__": prompt,
                "__NEGATIVE__": neg,
                "__SEED__": resolved_seed,
                "__STEPS__": int(steps) if steps > 0 else 24,
                "__FRAMES__": f_direct,
                "__WIDTH__": int(width),
                "__HEIGHT__": int(height),
                "__CFG__": float(cfg) if cfg > 0 else 3.5,
            },
        )
        prompt_id = _queue(graph)
        files = _collect(_history(prompt_id))
        if not files:
            return fail("workflow produced no files", prompt_id=prompt_id)

        saved_direct: list[dict[str, Any]] = []
        for item in files[:4]:
            blob, filename = _fetch(item)
            target = _save_output(filename, blob)
            ws_path = _mirror_workspace_media(target.name, blob, output_subdir)
            saved_direct.append(
                {
                    "file": str(target),
                    "workspace_path": ws_path,
                    "bytes": len(blob),
                    "url": f"{PUBLIC_BASE}/{target.name}" if PUBLIC_BASE else "",
                }
            )
        return ok(prompt_id=prompt_id, files=saved_direct)
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}", prompt=prompt[:200])


_MAX_UPSCALE_INPUT_BYTES = 25 * 1024 * 1024


@mcp.tool()
def upscale_image(
    path: str,
    model: str = "",
    scale: int = 2,
    restore_blurry: bool = False,
    max_output_edge: int = 4096,
) -> Any:
    """Upscale an image on GPU 2 via the unified media router.

    Args:
        path: Input image inside /workspace or /out.
        model: Upscaler model (pulse2x | realplksr | dat2 | kandinsky-sr | artegra-dehalo).
        scale: Upscale factor (e.g. 2 or 4).
        restore_blurry: Downscale oversized blurry input to ~1024px before SR so detail is reconstructed.
        max_output_edge: Cap longest output side in pixels (default 4096, 0 = unlimited).
    """
    try:
        req_scale = int(scale)
        if not (1 <= req_scale <= 4):
            return fail("scale must be between 1 and 4", scale=req_scale)
        req_edge = int(max_output_edge)
        if req_edge == 0:
            req_edge = 4096
        if not (256 <= req_edge <= 4096):
            return fail("max_output_edge must be between 256 and 4096", max_output_edge=req_edge)
        target = _resolve_media_input(path)
        size = target.stat().st_size
        if size > _MAX_UPSCALE_INPUT_BYTES:
            return fail(
                f"input image exceeds 25 MiB limit ({size} bytes)",
                path=path,
            )
        with target.open("rb") as fh:
            raw = fh.read(_MAX_UPSCALE_INPUT_BYTES + 1)
        if len(raw) > _MAX_UPSCALE_INPUT_BYTES:
            return fail(
                f"input image exceeds 25 MiB limit ({len(raw)} bytes read)",
                path=path,
            )
        m = (model or DEFAULT_UPSCALE_MODEL).strip()
        payload = {
            "model": m,
            "scale": req_scale,
            "restore_blurry": bool(restore_blurry),
            "max_output_edge": req_edge,
            "image_b64": base64.b64encode(raw).decode("ascii"),
            "return_b64": True,
        }
        with httpx.Client(timeout=COMFY_TIMEOUT) as client:
            body = _router_post(client, "/v1/images/upscale", payload)
        b64 = body.get("b64_png") or body.get("b64_json")
        if not b64:
            return fail(f"upscaler returned no b64_png: {json.dumps(body)[:400]}", model=m)
        blob = base64.b64decode(b64, validate=True)
        out_name = f"{target.stem}_{m}_x{int(scale)}.png"
        saved = _save_output(out_name, blob)
        if Image is None:  # pragma: no cover
            return ok(model=m, scale=int(scale), file=str(saved), bytes=len(blob))
        return [Image(data=blob, format="png")]
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}", path=path)


if __name__ == "__main__":
    run_mcp_http(mcp, host=env("MCP_HOST", "127.0.0.1"), port=env_int("COMFY_PORT", 9102))
