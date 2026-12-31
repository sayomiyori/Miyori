#!/usr/bin/env python3
"""GPU-accelerated background removal HTTP worker for Miyori/EIS (BiRefNet)."""

from __future__ import annotations

import argparse
from contextlib import ExitStack
import gc
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
from io import BytesIO
import json
import math
import os

os.environ.setdefault("CUDA_DEVICE_ORDER", "PCI_BUS_ID")

from pathlib import Path
import re
import sys
import threading
import time
import types
from typing import Any
from urllib.parse import parse_qs, urlsplit

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

_MAX_BODY_BYTES = 15 * 1024 * 1024
_MAX_IMAGE_EDGE = 2048
_MAX_IMAGE_PIXELS = 36_000_000
Image.MAX_IMAGE_PIXELS = _MAX_IMAGE_PIXELS
_INPUT_SIZE = (1024, 1024)
_IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32).reshape(1, 1, 3)
_IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32).reshape(1, 1, 3)


class _PixelLimitError(ValueError):
    """Raised when an input image exceeds the configured pixel safety cap."""


def _visible_physical_gpu_ids() -> list[int] | None:
    raw = os.environ.get("CUDA_VISIBLE_DEVICES")
    if raw is None:
        return None
    s = raw.strip()
    if not s:
        return []
    ids: list[int] = []
    for part in s.split(","):
        tok = part.strip()
        if not tok:
            continue
        try:
            val = int(tok)
        except ValueError:
            return []
        if val < 0:
            return []
        ids.append(val)
    return ids


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def _env_int(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)))
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = _env(name, "")
    if not raw:
        return default
    try:
        val = float(raw)
    except ValueError:
        return default
    return val if math.isfinite(val) else default


PINNED_BIREFNET_REVISION = "ee8863f3d5a45cee9a24359528309b5b8b8ced06"
_SHA40_RE = re.compile(r"^[0-9a-fA-F]{40}$")


def _validate_hf_revision(revision: str, *, default_sha: str, label: str = "BiRefNet") -> str:
    rev = (revision or "").strip() or default_sha
    if _env("MIYORI_ALLOW_MUTABLE_HF_REVISION", "") == "1":
        return rev
    if not _SHA40_RE.match(rev):
        raise ValueError(
            f"{label} revision {rev!r} must be a pinned 40-char commit SHA "
            "(set MIYORI_ALLOW_MUTABLE_HF_REVISION=1 to allow mutable branches)"
        )
    return rev


DEFAULT_MODEL_ID = _env("MIYORI_BG_MODEL", "ZhengPeng7/BiRefNet")
DEFAULT_MODEL_REVISION = _env("MIYORI_BG_REVISION", _env("HF_HUB_REVISION", PINNED_BIREFNET_REVISION))
DEFAULT_GPU = _env("MIYORI_BG_GPU", "2")
DEFAULT_IDLE_SECONDS = max(30, _env_int("MIYORI_BG_IDLE_SECONDS", 300))
DEFAULT_MIN_FREE_MIB = max(512, _env_int("MIYORI_BG_MIN_FREE_MIB", 2500))
DEFAULT_MAX_CONCURRENT = max(1, _env_int("MIYORI_BG_MAX_CONCURRENT", 2))
DEFAULT_QUEUE_TIMEOUT_S = max(0.05, _env_float("MIYORI_BG_QUEUE_TIMEOUT_S", 15.0))


class _BgEngine:
    """Lazy-loading BiRefNet engine with dynamic GPU selection and idle VRAM unload."""

    def __init__(
        self,
        model_id: str,
        idle_seconds: int,
        min_free_mib: int,
        revision: str = "",
        preferred_gpu: str = "",
    ) -> None:
        self.model_id = model_id
        eff_rev = (revision or "").strip() or _env(
            "MIYORI_BG_REVISION", _env("HF_HUB_REVISION", PINNED_BIREFNET_REVISION)
        )
        self.revision = _validate_hf_revision(eff_rev, default_sha=PINNED_BIREFNET_REVISION, label="BiRefNet")
        self.preferred_gpu = (preferred_gpu or "").strip() or _env("MIYORI_BG_GPU", "2")
        self.idle_seconds = idle_seconds
        self.min_free_mib = min_free_mib
        self._lock = threading.Lock()
        self._model: Any = None
        self._device: str = "unloaded"
        self._last_used: float = 0.0
        self._local_dir: Path | None = None

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "ok": True,
                "model": self.model_id,
                "loaded": self._model is not None,
                "device": self._device,
                "preferred_gpu": self.preferred_gpu,
                "idle_seconds": self.idle_seconds,
            }

    def _ensure_snapshot(self) -> Path:
        if self._local_dir is not None and self._local_dir.is_dir():
            return self._local_dir
        from huggingface_hub import snapshot_download

        local = snapshot_download(repo_id=self.model_id, revision=self.revision)
        self._local_dir = Path(local)
        return self._local_dir

    @staticmethod
    def _pick_device(torch: Any, min_free_mib: int, preferred_gpu: str = "2") -> str:
        if not torch.cuda.is_available():
            return "cpu"
        pref = (preferred_gpu or "2").strip().lower()
        if pref == "cpu":
            return "cpu"
        allow_gpu0 = _env("MIYORI_BG_ALLOW_GPU0", "") == "1"
        allow_gpu1 = _env("MIYORI_BG_ALLOW_GPU1", "") == "1"
        visible_ids = _visible_physical_gpu_ids()
        count = int(torch.cuda.device_count())
        if count <= 0:
            return "cpu"
        min_bytes = min_free_mib * 1024 * 1024

        if pref != "auto":
            try:
                want_phys = int(pref)
            except ValueError:
                return "cpu"
            if want_phys == 1 and not allow_gpu1:
                return "cpu"
            if want_phys == 0 and not allow_gpu0:
                return "cpu"
            if visible_ids is not None:
                if want_phys not in visible_ids:
                    return "cpu"
                logical_idx = visible_ids.index(want_phys)
            else:
                logical_idx = want_phys
            if not (0 <= logical_idx < count):
                return "cpu"
            try:
                free_b, _total_b = torch.cuda.mem_get_info(logical_idx)
            except Exception:
                return "cpu"
            return f"cuda:{logical_idx}" if free_b >= min_bytes else "cpu"

        best_idx = -1
        best_free = 0
        for idx in range(count):
            if visible_ids is not None:
                if idx >= len(visible_ids):
                    continue
                phys = visible_ids[idx]
            else:
                phys = idx
            if phys == 1 and not allow_gpu1:
                continue
            if phys == 0 and not allow_gpu0:
                continue
            try:
                free_b, _total_b = torch.cuda.mem_get_info(idx)
            except Exception:
                continue
            if free_b >= min_bytes and free_b > best_free:
                best_free = free_b
                best_idx = idx
        return f"cuda:{best_idx}" if best_idx >= 0 else "cpu"

    @staticmethod
    def _load_direct_birefnet(local_dir: Path, torch: Any) -> Any:
        cfg_path = local_dir / "BiRefNet_config.py"
        mod_path = local_dir / "birefnet.py"
        weights_path = local_dir / "model.safetensors"
        if not (cfg_path.is_file() and mod_path.is_file() and weights_path.is_file()):
            raise FileNotFoundError(f"Missing BiRefNet files in {local_dir}")

        pkg_name = "_miyori_birefnet_pkg"
        if str(local_dir) not in sys.path:
            sys.path.insert(0, str(local_dir))

        pkg = types.ModuleType(pkg_name)
        pkg.__path__ = [str(local_dir)]
        sys.modules[pkg_name] = pkg

        cfg_name = f"{pkg_name}.BiRefNet_config"
        cfg_spec = importlib.util.spec_from_file_location(cfg_name, cfg_path)
        if not (cfg_spec and cfg_spec.loader):
            raise RuntimeError(f"Unable to load BiRefNet config module from {cfg_path}")
        cfg_mod = importlib.util.module_from_spec(cfg_spec)
        sys.modules[cfg_name] = cfg_mod
        cfg_spec.loader.exec_module(cfg_mod)

        # birefnet.py may import BiRefNet_config either relatively or top-level
        sys.modules.setdefault("BiRefNet_config", cfg_mod)

        mod_name = f"{pkg_name}.birefnet"
        mod_spec = importlib.util.spec_from_file_location(mod_name, mod_path)
        if not (mod_spec and mod_spec.loader):
            raise RuntimeError(f"Unable to load BiRefNet model module from {mod_path}")
        net_mod = importlib.util.module_from_spec(mod_spec)
        sys.modules[mod_name] = net_mod
        mod_spec.loader.exec_module(net_mod)

        from safetensors.torch import load_file

        cfg = cfg_mod.BiRefNetConfig(bb_pretrained=False)
        model = net_mod.BiRefNet(cfg)
        state = load_file(str(weights_path), device="cpu")
        model.load_state_dict(state, strict=True)
        return model

    def _ensure_loaded_unlocked(self) -> tuple[Any, str, Any]:
        import torch

        if self._model is not None:
            self._last_used = time.monotonic()
            return self._model, self._device, torch

        local_dir = self._ensure_snapshot()
        device = self._pick_device(torch, self.min_free_mib, self.preferred_gpu)
        model: Any = None
        try:
            from transformers import AutoModelForImageSegmentation

            model = AutoModelForImageSegmentation.from_pretrained(
                str(local_dir),
                trust_remote_code=True,
                low_cpu_mem_usage=False,
                local_files_only=True,
            )
        except Exception:
            model = self._load_direct_birefnet(local_dir, torch)

        model.eval()
        if device == "cpu":
            # CPU inference feeds float32 tensors without CUDA autocast.
            model.to(device=device, dtype=torch.float32)
        else:
            model.to(device)
        self._model = model
        self._device = device
        self._last_used = time.monotonic()
        return self._model, self._device, torch

    def maybe_unload_idle(self) -> bool:
        with self._lock:
            if self._model is None:
                return False
            if time.monotonic() - self._last_used < self.idle_seconds:
                return False
            was_cuda = self._device.startswith("cuda")
            try:
                self._model.to("cpu")
            except Exception:
                pass
            self._model = None
            self._device = "unloaded"
            gc.collect()
            if was_cuda:
                try:
                    import torch

                    torch.cuda.empty_cache()
                except Exception:
                    pass
            return True

    def predict_mask(self, rgb_img: Image.Image) -> tuple[Image.Image, str]:
        orig_w, orig_h = rgb_img.size
        resized = rgb_img.resize(_INPUT_SIZE, Image.Resampling.BILINEAR)
        arr = np.asarray(resized, dtype=np.float32) / 255.0
        arr = (arr - _IMAGENET_MEAN) / _IMAGENET_STD
        chw = np.transpose(arr, (2, 0, 1))[None, ...]

        with self._lock, ExitStack() as device_scope:
            model, device, torch = self._ensure_loaded_unlocked()
            if device.startswith("cuda"):
                device_scope.enter_context(torch.cuda.device(device))
            tensor = torch.from_numpy(chw).to(device)
            with torch.inference_mode():
                if device.startswith("cuda"):
                    with torch.amp.autocast("cuda", dtype=torch.float16):
                        preds = model(tensor)
                else:
                    preds = model(tensor)
            out = preds[-1] if isinstance(preds, (list, tuple)) else preds
            prob = out.sigmoid().squeeze().detach().cpu().float().numpy()
            self._last_used = time.monotonic()

        mask_u8 = np.clip(prob * 255.0, 0, 255).astype(np.uint8)
        mask_img = Image.fromarray(mask_u8, mode="L")
        if mask_img.size != (orig_w, orig_h):
            mask_img = mask_img.resize((orig_w, orig_h), Image.Resampling.BILINEAR)
        return mask_img, device


def _alpha_content_bbox(
    alpha: np.ndarray, threshold: int = 15
) -> tuple[int, int, int, int] | None:
    ys, xs = np.where(alpha > threshold)
    if len(xs) == 0 or len(ys) == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def _has_transparent_border(img: Image.Image) -> bool:
    has_alpha = img.mode in {"RGBA", "LA"} or (
        img.mode == "P" and "transparency" in img.info
    )
    if not has_alpha:
        return False
    rgba = img.convert("RGBA")
    alpha = np.asarray(rgba.getchannel("A"), dtype=np.uint8)
    h, w = alpha.shape
    if h < 4 or w < 4:
        return False
    outer_border = np.concatenate(
        [
            alpha[:2, :].ravel(),
            alpha[-2:, :].ravel(),
            alpha[2:-2, :2].ravel(),
            alpha[2:-2, -2:].ravel(),
        ]
    )
    if float(np.mean(outer_border < 200)) < 0.05:
        return False

    bbox = _alpha_content_bbox(alpha, threshold=15)
    if bbox is None:
        return False
    x0, y0, x1, y1 = bbox
    sub = alpha[y0:y1, x0:x1]
    sh, sw = sub.shape
    if sh < 4 or sw < 4:
        return False
    sub_border = np.concatenate(
        [
            sub[:2, :].ravel(),
            sub[-2:, :].ravel(),
            sub[2:-2, :2].ravel(),
            sub[2:-2, -2:].ravel(),
        ]
    )
    return (
        float(np.mean(sub < 200)) >= 0.03
        and float(np.mean(sub_border < 200)) >= 0.25
    )


def _prepare_rgb_for_segmentation(img: Image.Image) -> Image.Image:
    has_alpha = img.mode in {"RGBA", "LA"} or (
        img.mode == "P" and "transparency" in img.info
    )
    if not has_alpha:
        return img.convert("RGB")

    rgba = img.convert("RGBA")
    alpha = np.asarray(rgba.getchannel("A"), dtype=np.uint8)
    bbox = _alpha_content_bbox(alpha, threshold=200)
    if bbox is None or (bbox[2] - bbox[0]) < 8 or (bbox[3] - bbox[1]) < 8:
        bbox = _alpha_content_bbox(alpha, threshold=15)
    if bbox is None:
        return rgba.convert("RGB")

    x0, y0, x1, y1 = bbox
    cropped = rgba.crop((x0, y0, x1, y1))
    sub_alpha = alpha[y0:y1, x0:x1]
    if bool(np.all(sub_alpha == 255)):
        return cropped.convert("RGB")

    arr = np.asarray(cropped, dtype=np.uint8)
    sh, sw = sub_alpha.shape
    if sh >= 4 and sw >= 4:
        border_mask = np.zeros((sh, sw), dtype=bool)
        border_mask[:2, :] = True
        border_mask[-2:, :] = True
        border_mask[:, :2] = True
        border_mask[:, -2:] = True
        opaque_border = arr[border_mask & (sub_alpha >= 200), :3]
    else:
        opaque_border = np.empty((0, 3), dtype=np.uint8)

    if len(opaque_border) > 0:
        fill_rgb = tuple(int(v) for v in np.median(opaque_border, axis=0))
    else:
        opaque_all = arr[sub_alpha >= 200, :3]
        if len(opaque_all) > 0:
            fill_rgb = tuple(int(v) for v in np.median(opaque_all, axis=0))
        else:
            fill_rgb = (255, 255, 255)

    bg = Image.new("RGBA", cropped.size, (*fill_rgb, 255))
    return Image.alpha_composite(bg, cropped).convert("RGB")


def _crop_and_pad_rgba(rgba: Image.Image, pad: bool, pad_ratio: float) -> Image.Image:
    if not pad:
        return rgba
    alpha = np.asarray(rgba.getchannel("A"), dtype=np.uint8)
    ys, xs = np.where(alpha > 15)
    if len(xs) == 0 or len(ys) == 0:
        return rgba
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    cropped = rgba.crop((x0, y0, x1, y1))
    bw, bh = cropped.size
    margin = max(8, round(max(bw, bh) * max(0.0, min(pad_ratio, 0.25))))
    canvas = Image.new("RGBA", (bw + 2 * margin, bh + 2 * margin), (0, 0, 0, 0))
    canvas.paste(cropped, (margin, margin))
    if max(canvas.width, canvas.height) > _MAX_IMAGE_EDGE:
        canvas.thumbnail((_MAX_IMAGE_EDGE, _MAX_IMAGE_EDGE), Image.Resampling.LANCZOS)
    return canvas


def remove_background_bytes(
    engine: _BgEngine,
    raw: bytes,
    *,
    pad: bool = True,
    pad_ratio: float = 0.07,
) -> tuple[bytes, bool, str]:
    Image.MAX_IMAGE_PIXELS = _MAX_IMAGE_PIXELS
    try:
        with Image.open(BytesIO(raw)) as opened:
            if (opened.width * opened.height) > _MAX_IMAGE_PIXELS:
                raise _PixelLimitError(f"Image exceeds {_MAX_IMAGE_PIXELS} pixel safety limit")
            opened.load()
            img = ImageOps.exif_transpose(opened)
    except _PixelLimitError:
        raise
    except Image.DecompressionBombError as exc:
        raise ValueError(f"Image exceeds {_MAX_IMAGE_PIXELS} pixel safety limit") from exc
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ValueError("Invalid raster image") from exc

    if max(img.width, img.height) > _MAX_IMAGE_EDGE:
        img.thumbnail((_MAX_IMAGE_EDGE, _MAX_IMAGE_EDGE), Image.Resampling.LANCZOS)

    if _has_transparent_border(img):
        rgba = _crop_and_pad_rgba(img.convert("RGBA"), pad=pad, pad_ratio=pad_ratio)
        buf = BytesIO()
        rgba.save(buf, format="PNG", optimize=True)
        return buf.getvalue(), True, "already-transparent"

    rgb = _prepare_rgb_for_segmentation(img)
    mask_img, device = engine.predict_mask(rgb)
    mask_arr = np.asarray(mask_img, dtype=np.uint8)
    fg_ratio = float(np.mean(mask_arr > 128))
    if fg_ratio < 0.008 or fg_ratio > 0.995:
        buf = BytesIO()
        img.convert("RGBA").save(buf, format="PNG", optimize=True)
        return buf.getvalue(), False, device

    rgba = rgb.convert("RGBA")
    rgba.putalpha(mask_img)
    rgba = _crop_and_pad_rgba(rgba, pad=pad, pad_ratio=pad_ratio)
    buf = BytesIO()
    rgba.save(buf, format="PNG", optimize=True)
    return buf.getvalue(), True, device


_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _configured_worker_token() -> str:
    return (os.environ.get("MIYORI_BG_TOKEN") or os.environ.get("MIYORI_WORKER_TOKEN") or "").strip()


def _check_worker_auth(handler: BaseHTTPRequestHandler) -> tuple[int, str] | None:
    import hmac

    expected = _configured_worker_token()
    if not expected:
        if (os.environ.get("MIYORI_WORKER_REQUIRE_AUTH") or "").strip().lower() in {"1", "true", "yes"}:
            return (503, "MIYORI_BG_TOKEN is not configured")
        return None
    auth_hdr = (handler.headers.get("Authorization") or "").strip()
    if not auth_hdr.lower().startswith("bearer "):
        return (401, "Unauthorized")
    supplied = auth_hdr[7:].strip()
    if not supplied or not hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")):
        return (401, "Unauthorized")
    return None


def _make_handler(
    engine: _BgEngine,
    *,
    max_concurrent: int | None = None,
    acquire_timeout: float | None = None,
) -> type[BaseHTTPRequestHandler]:
    limit = max(1, int(max_concurrent if max_concurrent is not None else DEFAULT_MAX_CONCURRENT))
    wait_s = max(0.01, float(acquire_timeout if acquire_timeout is not None else DEFAULT_QUEUE_TIMEOUT_S))
    req_sem = threading.BoundedSemaphore(limit)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 30
        _request_semaphore = req_sem

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, status: int, payload: dict[str, Any], *, close: bool = False) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            if close:
                self.close_connection = True
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            if close:
                self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            path = urlsplit(self.path).path
            if path == "/health":
                self._send_json(200, engine.status())
                return
            self._send_json(404, {"error": "Not found"})

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlsplit(self.path)
            if parsed.path != "/remove-bg":
                self._send_json(404, {"error": "Not found"}, close=True)
                return
            auth_err = _check_worker_auth(self)
            if auth_err is not None:
                self._send_json(auth_err[0], {"error": auth_err[1]}, close=True)
                return
            if self.headers.get_all("Transfer-Encoding"):
                self._send_json(400, {"error": "Transfer-Encoding is not supported"}, close=True)
                return
            cl_headers = self.headers.get_all("Content-Length") or []
            if len(cl_headers) != 1:
                self._send_json(400, {"error": "Missing or duplicate Content-Length"}, close=True)
                return
            cl_str = cl_headers[0].strip()
            if not (cl_str.isascii() and cl_str.isdigit()):
                self._send_json(400, {"error": "Invalid Content-Length"}, close=True)
                return
            content_len = int(cl_str)
            if content_len <= 0:
                self._send_json(400, {"error": "Empty request body"}, close=True)
                return
            if content_len > _MAX_BODY_BYTES:
                self._send_json(413, {"error": "Image too large"}, close=True)
                return
            if not req_sem.acquire(timeout=wait_s):
                self._send_json(503, {"error": "Worker busy, retry later"}, close=True)
                return
            try:
                raw = self.rfile.read(content_len)
                if len(raw) != content_len:
                    self._send_json(400, {"error": "Truncated request body"}, close=True)
                    return
                qs = parse_qs(parsed.query)
                pad = qs.get("pad", ["1"])[0] != "0"
                try:
                    pad_ratio = float(qs.get("pad_ratio", ["0.07"])[0])
                except ValueError:
                    pad_ratio = 0.07

                t0 = time.monotonic()
                try:
                    out_bytes, removed, device = remove_background_bytes(
                        engine, raw, pad=pad, pad_ratio=pad_ratio
                    )
                except ValueError as exc:
                    self._send_json(422, {"error": str(exc)})
                    return
                except Exception as exc:
                    self._send_json(500, {"error": f"{type(exc).__name__}: {exc}"}, close=True)
                    return

                elapsed_ms = int((time.monotonic() - t0) * 1000)
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(out_bytes)))
                self.send_header("X-BG-Removed", "1" if removed else "0")
                self.send_header("X-BG-Device", device)
                self.send_header("X-BG-Elapsed-Ms", str(elapsed_ms))
                self.end_headers()
                self.wfile.write(out_bytes)
            finally:
                req_sem.release()

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description="Miyori GPU background removal worker")
    parser.add_argument("--host", default=_env("MIYORI_BG_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=_env_int("MIYORI_BG_PORT", 8189))
    parser.add_argument("--model", default=DEFAULT_MODEL_ID)
    parser.add_argument("--gpu", default=_env("MIYORI_BG_GPU", "2"))
    parser.add_argument("--idle-seconds", type=int, default=DEFAULT_IDLE_SECONDS)
    parser.add_argument("--min-free-mib", type=int, default=DEFAULT_MIN_FREE_MIB)
    args = parser.parse_args()
    if args.host.strip().lower() not in _LOOPBACK_HOSTS and not _configured_worker_token():
        raise SystemExit("Refusing to bind non-loopback host without MIYORI_BG_TOKEN or MIYORI_WORKER_TOKEN")

    engine = _BgEngine(
        model_id=args.model,
        idle_seconds=max(30, args.idle_seconds),
        min_free_mib=max(512, args.min_free_mib),
        preferred_gpu=args.gpu,
    )

    stop_event = threading.Event()

    def _watchdog() -> None:
        while not stop_event.wait(30.0):
            engine.maybe_unload_idle()

    threading.Thread(target=_watchdog, daemon=True, name="bg-idle-watchdog").start()
    server = ThreadingHTTPServer((args.host, args.port), _make_handler(engine))
    server.daemon_threads = True
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop_event.set()
        server.server_close()


if __name__ == "__main__":
    main()
