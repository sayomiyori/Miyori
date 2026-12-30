"""Vision server: look at an image, or sample frames out of a video and look at those.

The heavy lifting is a vision model on the Miyori gateway (role "media"). This server only
gets the pixels in front of it: decode, downscale, base64, one request, bounded answer.
"""

from __future__ import annotations

import base64
import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import httpx
from mcp.server.fastmcp import FastMCP

from .common import clip, env, env_int, fail, mcp_transport_security, ok, resolve_path, run_mcp_http

mcp = FastMCP(
    "miyori-media",
    host=env("MCP_HOST", "127.0.0.1"),
    port=env_int("MEDIA_PORT", 9104),
    stateless_http=True,
    transport_security=mcp_transport_security(),
)

BASE = env("MEDIA_BASE", "http://127.0.0.1:8003/v1").rstrip("/")
KEY = env("MEDIA_KEY")
MODEL = env("MEDIA_MODEL", "qwen4-35b-a3b")
TIMEOUT = env_int("MEDIA_TIMEOUT", 180)
MAX_FRAMES = env_int("MEDIA_MAX_FRAMES", 12)
FRAME_WIDTH = env_int("MEDIA_FRAME_MAX_WIDTH", 1024)
_VIDEO_DEMUX_FLAGS: dict[str, tuple[str, ...]] = {
    ".mp4": ("-format_whitelist", "mov,mp4,m4a,3gp,3g2,mj2", "-enable_drefs", "0"),
    ".mov": ("-format_whitelist", "mov,mp4,m4a,3gp,3g2,mj2", "-enable_drefs", "0"),
    ".m4v": ("-format_whitelist", "mov,mp4,m4a,3gp,3g2,mj2", "-enable_drefs", "0"),
    ".webm": ("-format_whitelist", "matroska,webm"),
    ".mkv": ("-format_whitelist", "matroska,webm"),
    ".avi": ("-format_whitelist", "avi"),
}
_VIDEO_EXTS = frozenset(_VIDEO_DEMUX_FLAGS.keys())
_MAX_VIDEO_BYTES = 500 * 1024 * 1024


def _video_demux_flags(video: Path) -> list[str]:
    ext = video.suffix.lower()
    flags = _VIDEO_DEMUX_FLAGS.get(ext)
    if flags is None:
        raise ValueError(f"unsupported video extension: {ext or '(none)'}")
    return list(flags)


def _mime(path: Path) -> str:
    return {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".gif": "image/gif",
        ".bmp": "image/bmp",
    }.get(path.suffix.lower(), "image/png")


def _vision(images: list[tuple[bytes, str]], prompt: str, max_tokens: int = 2048) -> str:
    content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
    for blob, mime in images:
        content.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:{mime};base64,{base64.b64encode(blob).decode()}"},
            }
        )
    payload = {
        "model": MODEL,
        "stream": False,
        "max_tokens": max_tokens,
        "chat_template_kwargs": {"enable_thinking": False},
        "messages": [{"role": "user", "content": content}],
    }
    headers = {"Content-Type": "application/json"}
    if KEY:
        headers["Authorization"] = f"Bearer {KEY}"

    with httpx.Client(timeout=TIMEOUT) as client:
        response = client.post(f"{BASE}/chat/completions", json=payload, headers=headers)
        if response.status_code >= 400:
            raise RuntimeError(f"vision model HTTP {response.status_code}: {response.text[:500]}")
        body = response.json()
    message = (body.get("choices") or [{}])[0].get("message") or {}
    return message.get("content") or ""


def _extract_frames(video: Path, count: int) -> list[tuple[bytes, str]]:
    """Sample `count` evenly spaced frames. Duration comes from ffprobe."""
    demux_flags = _video_demux_flags(video)
    probe = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-protocol_whitelist", "file",
            *demux_flags,
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            "-i", str(video),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    try:
        duration = float((probe.stdout or "0").strip() or 0)
    except ValueError:
        duration = 0.0
    if duration <= 0:
        raise RuntimeError(f"could not read duration of {video}")

    frames: list[tuple[bytes, str]] = []
    with tempfile.TemporaryDirectory() as tmp:
        for index in range(count):
            stamp = duration * (index + 0.5) / count
            target = Path(tmp) / f"f{index:02d}.jpg"
            subprocess.run(
                [
                    "ffmpeg", "-v", "error",
                    "-protocol_whitelist", "file",
                    *demux_flags,
                    "-ss", f"{stamp:.3f}", "-i", str(video),
                    "-frames:v", "1", "-vf", f"scale='min({FRAME_WIDTH},iw)':-2",
                    "-q:v", "3", "-y", str(target),
                ],
                capture_output=True,
                timeout=120,
            )
            if target.is_file() and target.stat().st_size:
                frames.append((target.read_bytes(), "image/jpeg"))
    return frames


_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"})


def _prepare_image_payload(target: Path) -> tuple[bytes, str]:
    raw = target.read_bytes()
    mime = _mime(target)
    if len(raw) <= 4 * 1024 * 1024:
        return raw, mime
    try:
        import io
        from PIL import Image as _PilImage

        with _PilImage.open(io.BytesIO(raw)) as im:
            im.thumbnail((2048, 2048))
            if im.mode not in ("RGB", "L"):
                im = im.convert("RGB")
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=88)
            return buf.getvalue(), "image/jpeg"
    except Exception:
        return raw, mime


@mcp.tool()
def analyze_image(path: str, prompt: str = "", detail: str = "normal") -> str:
    """Describe or inspect one image.

    Args:
        path: Image file inside the workspace.
        prompt: What to look for. Empty asks for a plain description.
        detail: normal | thorough. thorough asks for a structured read.
    """
    try:
        target = resolve_path(path, must_exist=True)
        if not target.is_file():
            return fail("path is not a regular file", path=str(target))
        if target.suffix.lower() not in _IMAGE_EXTS:
            return fail(
                f"unsupported image extension: {target.suffix or '(none)'}",
                path=str(target),
            )
        if target.stat().st_size > 25 * 1024 * 1024:
            return fail("image larger than 25 MB; downscale it first", path=str(target))
        ask = prompt or "Describe this image in detail: subject, composition, text, anything odd."
        if detail == "thorough":
            ask = (
                "Read this image structurally. 1) what is it. 2) everything visible, spatially. "
                "3) every piece of text, verbatim. 4) what is wrong or inconsistent. "
                "5) what a careful person would ask next."
            )
        img_bytes, img_mime = _prepare_image_payload(target)
        answer = _vision([(img_bytes, img_mime)], ask)
        return f"# {target.name}\n\n{clip(answer)}"
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}", path=path)


@mcp.tool()
def analyze_video(path: str, prompt: str = "", frames: int = 8) -> str:
    """Sample frames from a video and describe what happens across them.

    Args:
        path: Video file inside the workspace.
        prompt: What to look for. Empty asks for a chronological read.
        frames: How many frames to sample, capped by MEDIA_MAX_FRAMES.
    """
    try:
        target = resolve_path(path, must_exist=True)
        if target.suffix.lower() not in _VIDEO_EXTS:
            return fail(
                f"unsupported video extension: {target.suffix or '(none)'}",
                path=str(target),
            )
        if target.stat().st_size > _MAX_VIDEO_BYTES:
            return fail("video larger than 500 MB; trim or downscale it first", path=str(target))
        count = max(1, min(int(frames), MAX_FRAMES))
        shots = _extract_frames(target, count)
        if not shots:
            return fail("ffmpeg produced no frames; is the file a readable video?", path=str(target))
        ask = prompt or (
            f"These are {len(shots)} frames sampled evenly through one video, in order. "
            "Describe what happens, in order. Note cuts, text on screen, and the action at the end."
        )
        answer = _vision(shots, ask, max_tokens=3072)
        return f"# {target.name} ({len(shots)} frames)\n\n{clip(answer)}"
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}", path=path)


@mcp.tool()
def media_probe() -> str:
    """Check the vision backend and ffmpeg before a long job."""
    report: dict[str, Any] = {"base": BASE, "model": MODEL}
    try:
        report["ffmpeg"] = subprocess.run(
            ["ffmpeg", "-version"], capture_output=True, text=True, timeout=20
        ).stdout.splitlines()[0]
    except Exception as exc:  # noqa: BLE001
        report["ffmpeg"] = f"missing: {exc}"
    try:
        with httpx.Client(timeout=20) as client:
            headers = {"Authorization": f"Bearer {KEY}"} if KEY else {}
            response = client.get(f"{BASE}/models", headers=headers)
            report["models_http"] = response.status_code
            report["models"] = [
                m.get("id") for m in (response.json().get("data") or []) if isinstance(m, dict)
            ][:20]
    except Exception as exc:  # noqa: BLE001
        report["models_http"] = f"{type(exc).__name__}: {exc}"
    return clip(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    run_mcp_http(mcp, host=env("MCP_HOST", "127.0.0.1"), port=env_int("MEDIA_PORT", 9104))
