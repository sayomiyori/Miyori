#!/usr/bin/env python3
"""GPU-accelerated StudioFlow-2K HTTP worker for Miyori Studio.

Exposes the multi-track 2K restoration pipeline from ``studio_upscale`` over loopback HTTP
(``127.0.0.1:8190`` by default) with lazy model loading, strict ADR-0009 GPU
pinning (defaults to GPU 2, skips GPU 1), and idle VRAM unloading.
"""

from __future__ import annotations

import argparse
import base64
import binascii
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
from urllib.parse import urlsplit

VALID_TRACKS = ("realplksr", "dat2_bf16", "dat2_iclight_studio", "kandinsky_hybrid")
VALID_MATTINGS = ("birefnet", "floodfill")
_MAX_IMAGE_BYTES = 15 * 1024 * 1024
_MAX_BODY_BYTES = 24 * 1024 * 1024
_MAX_IMAGE_PIXELS = 50_000_000
PINNED_BIREFNET_REVISION = "ee8863f3d5a45cee9a24359528309b5b8b8ced06"
PINNED_SD15_REVISION = "19e3643d7d963c156d01537188ec08f0b79a514a"
PINNED_ICLIGHT_REVISION = "9cad1878695f546a7fb9eaca14e2a89131ba5ffe"
_SHA40_RE = re.compile(r"^[0-9a-fA-F]{40}$")


def _validate_hf_revision(revision: str, *, default_sha: str, label: str) -> str:
    rev = (revision or "").strip() or default_sha
    if _env("MIYORI_ALLOW_MUTABLE_HF_REVISION", "") == "1":
        return rev
    if not _SHA40_RE.match(rev):
        raise ValueError(
            f"{label} revision {rev!r} must be a pinned 40-char commit SHA "
            "(set MIYORI_ALLOW_MUTABLE_HF_REVISION=1 to allow mutable branches)"
        )
    return rev


class _PixelLimitError(ValueError):
    """Raised when an input image exceeds the configured pixel safety cap."""


class _ConfigError(ValueError):
    """Raised on server GPU/worker misconfiguration (mapped to HTTP 500)."""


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


def _downscale_for_sr(fg_rgba: Any, target_size: int) -> Any:
    """Cap foreground dimensions before 4x SR so 48-MP photos never trigger CUDA OOM."""
    from PIL import Image

    max_sr_edge = max(1024, int(target_size) // 2)
    if max(fg_rgba.size) <= max_sr_edge:
        return fg_rgba
    resized = fg_rgba.copy()
    resized.thumbnail((max_sr_edge, max_sr_edge), Image.Resampling.LANCZOS)
    return resized


def _parse_num_param(payload: dict[str, Any], key: str, default: Any, kind: type, lo: Any, hi: Any) -> Any:
    raw = payload.get(key)
    if raw is None or raw == "":
        return default
    if isinstance(raw, bool):
        raise ValueError(f"Invalid numeric parameter: {key}")
    try:
        val = kind(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid numeric parameter: {key}") from exc
    if isinstance(val, float) and not math.isfinite(val):
        raise ValueError(f"Invalid numeric parameter: {key}")
    return max(lo, min(hi, val))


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


def _env_bool(name: str, default: bool = False) -> bool:
    raw = _env(name, "")
    if not raw:
        return default
    return raw.lower() in {"1", "true", "yes", "on"}


def _discover_studioflow_root() -> Path | None:
    """Locate the StudioFlow-2K repository root and add its ``src/`` to ``sys.path``."""
    env_dir = _env("MIYORI_STUDIOFLOW_DIR")
    root = Path(env_dir).expanduser() if env_dir else Path(__file__).resolve().parents[2] / "studioflow-2k"
    src_dir = root / "src" if (root / "src" / "studio_upscale").is_dir() else root
    if not (src_dir / "studio_upscale").is_dir():
        return None
    if str(src_dir) not in sys.path:
        sys.path.insert(0, str(src_dir))
    kand_engine = _env("MIYORI_STUDIOFLOW_KANDINSKY_ENGINE_DIR")
    if kand_engine:
        engine_dir = Path(kand_engine).expanduser()
        if (engine_dir / "src").is_dir():
            engine_dir = engine_dir / "src"
        if engine_dir.is_dir() and str(engine_dir) not in sys.path:
            sys.path.insert(0, str(engine_dir))
    return root


def _resolve_weight_path(raw: str, studioflow_root: Path | None) -> str:
    p = Path(raw)
    if p.is_absolute():
        return str(p)
    if studioflow_root is not None:
        cand = studioflow_root / p
        if cand.exists():
            return str(cand)
    models_dir = _env("MIYORI_STUDIOFLOW_MODELS_DIR")
    if models_dir:
        rel = p.relative_to("models") if p.parts and p.parts[0] == "models" else p
        cand_m = Path(models_dir).expanduser() / rel
        if cand_m.exists():
            return str(cand_m)
    return str(p)


def _pick_device(
    torch_mod: Any,
    preferred_gpu: str = "2",
    min_free_mib: int = 2500,
    *,
    allow_gpu0: bool = False,
    allow_gpu1: bool = False,
) -> str:
    """Select CUDA device respecting ADR-0009 (GPU 1 excluded, GPU 0 reserved for brain LLM)."""
    if not torch_mod.cuda.is_available():
        return "cpu"

    pref = (preferred_gpu or "2").strip().lower()
    if pref == "cpu":
        return "cpu"

    count = int(torch_mod.cuda.device_count())
    if count <= 0:
        return "cpu"

    visible_ids = _visible_physical_gpu_ids()
    min_bytes = max(512, int(min_free_mib)) * 1024 * 1024

    if pref != "auto":
        try:
            want_phys = int(pref)
        except ValueError as exc:
            raise _ConfigError(f"Invalid GPU selector: {preferred_gpu!r}") from exc
        if want_phys == 1 and not allow_gpu1:
            raise _ConfigError("GPU 1 is excluded by ADR-0009; set MIYORI_STUDIOFLOW_ALLOW_GPU1=1 to override")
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
            free_b, _total_b = torch_mod.cuda.mem_get_info(logical_idx)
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
            free_b, _total_b = torch_mod.cuda.mem_get_info(idx)
        except Exception:
            continue
        if free_b >= min_bytes and free_b > best_free:
            best_free = free_b
            best_idx = idx
    return f"cuda:{best_idx}" if best_idx >= 0 else "cpu"


def _tiled_spandrel_sr(
    pil_img: Any,
    model: Any,
    *,
    device: str,
    dtype: Any,
    model_scale: int = 4,
    tile_size: int = 512,
    overlap: int = 32,
) -> Any:
    import numpy as np
    from PIL import Image
    import torch

    arr = np.asarray(pil_img.convert("RGB"), dtype=np.float32) / 255.0
    tensor = torch.from_numpy(arr).permute(2, 0, 1).unsqueeze(0).to(device=device, dtype=dtype)
    _, _, h, w = tensor.shape

    out = torch.zeros((1, 3, h * model_scale, w * model_scale), device=device, dtype=torch.float32)
    weight = torch.zeros((1, 1, h * model_scale, w * model_scale), device=device, dtype=torch.float32)

    stride = max(64, tile_size - overlap)
    ys = sorted({min(y, max(0, h - tile_size)) for y in range(0, h, stride)} | {0})
    xs = sorted({min(x, max(0, w - tile_size)) for x in range(0, w, stride)} | {0})

    with torch.inference_mode():
        for y0 in ys:
            y1 = min(h, y0 + tile_size)
            for x0 in xs:
                x1 = min(w, x0 + tile_size)
                patch = tensor[:, :, y0:y1, x0:x1]
                pred = model(patch).float().clamp(0.0, 1.0)
                oy0, oy1 = y0 * model_scale, y1 * model_scale
                ox0, ox1 = x0 * model_scale, x1 * model_scale
                out[:, :, oy0:oy1, ox0:ox1] += pred
                weight[:, :, oy0:oy1, ox0:ox1] += 1.0

    merged = (out / weight.clamp(min=1.0)).squeeze(0).permute(1, 2, 0).clamp(0.0, 1.0)
    uint8 = (merged.cpu().numpy() * 255.0).round().astype(np.uint8)
    return Image.fromarray(uint8, mode="RGB")


def _matte_with_birefnet(pil_img: Any, birefnet_model: Any, device: str) -> Any:
    import numpy as np
    from PIL import Image
    import torch
    import torch.nn.functional as F
    from torchvision import transforms

    rgb = pil_img.convert("RGB")
    orig_w, orig_h = rgb.size
    tfm = transforms.Compose(
        [
            transforms.Resize((1024, 1024), interpolation=transforms.InterpolationMode.BICUBIC),
            transforms.ToTensor(),
            transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225]),
        ]
    )
    inp = tfm(rgb).unsqueeze(0).to(device=device, dtype=torch.float32)
    with torch.inference_mode():
        if device.startswith("cuda"):
            with torch.amp.autocast("cuda", dtype=torch.float16):
                preds = birefnet_model(inp)
        else:
            preds = birefnet_model(inp)
    out = preds[-1] if isinstance(preds, (list, tuple)) else preds
    mask_1024 = out.sigmoid().detach().cpu().float().squeeze(0).unsqueeze(0)
    if mask_1024.ndim == 3:
        mask_1024 = mask_1024.unsqueeze(0)
    mask_orig = F.interpolate(mask_1024, size=(orig_h, orig_w), mode="bilinear", align_corners=False)
    alpha = (mask_orig.squeeze().clamp(0.0, 1.0).numpy() * 255.0).round().astype(np.uint8)
    rgba = np.dstack([np.asarray(rgb, dtype=np.uint8), alpha])
    return Image.fromarray(rgba, mode="RGBA")


def _build_studio_softbox_map(size: int = 768) -> Any:
    import numpy as np

    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32) / float(size)
    dist = np.sqrt(((xx - 0.22) * 0.95) ** 2 + ((yy - 0.18) * 1.05) ** 2)
    key_fill = 252.0 - 70.0 * np.clip(dist / 1.15, 0.0, 1.0)
    rim = 22.0 * np.exp(-(((xx - 0.92) / 0.12) ** 2))
    field = np.clip(key_fill + rim, 182.0, 252.0).astype(np.uint8)
    return np.stack([field, field, field], axis=-1)


def _load_iclight_pipeline(
    weights_path: str,
    base_model_id: str,
    device: str,
    *,
    base_revision: str = PINNED_SD15_REVISION,
    iclight_revision: str = PINNED_ICLIGHT_REVISION,
) -> Any:
    import safetensors.torch as sf
    import torch
    from diffusers import (
        AutoencoderKL,
        DPMSolverMultistepScheduler,
        StableDiffusionImg2ImgPipeline,
        UNet2DConditionModel,
    )
    from diffusers.models.attention_processor import AttnProcessor2_0
    from huggingface_hub import hf_hub_download
    from transformers import CLIPTextModel, CLIPTokenizer

    pinned_base_rev = _validate_hf_revision(base_revision, default_sha=PINNED_SD15_REVISION, label="SD15 base")
    resolved = Path(weights_path)
    if not resolved.exists():
        eff_ic_rev = (iclight_revision or _env("MIYORI_ICLIGHT_REVISION", PINNED_ICLIGHT_REVISION)).strip()
        pinned_ic_rev = _validate_hf_revision(eff_ic_rev, default_sha=PINNED_ICLIGHT_REVISION, label="IC-Light")
        dl_kwargs: dict[str, Any] = {
            "repo_id": "lllyasviel/ic-light",
            "filename": "iclight_sd15_fc.safetensors",
            "local_dir": str(resolved.parent),
            "revision": pinned_ic_rev,
        }
        resolved.parent.mkdir(parents=True, exist_ok=True)
        resolved = Path(hf_hub_download(**dl_kwargs))

    tokenizer = CLIPTokenizer.from_pretrained(base_model_id, subfolder="tokenizer", revision=pinned_base_rev)
    text_encoder = CLIPTextModel.from_pretrained(base_model_id, subfolder="text_encoder", revision=pinned_base_rev)
    vae = AutoencoderKL.from_pretrained(base_model_id, subfolder="vae", revision=pinned_base_rev)
    unet = UNet2DConditionModel.from_pretrained(base_model_id, subfolder="unet", revision=pinned_base_rev)

    with torch.no_grad():
        new_conv = torch.nn.Conv2d(
            8,
            unet.conv_in.out_channels,
            unet.conv_in.kernel_size,
            unet.conv_in.stride,
            unet.conv_in.padding,
        )
        new_conv.weight.zero_()
        new_conv.weight[:, :4, :, :].copy_(unet.conv_in.weight)
        new_conv.bias = unet.conv_in.bias
        unet.conv_in = new_conv

    orig_forward = unet.forward

    def hooked_unet_forward(sample: Any, timestep: Any, encoder_hidden_states: Any, **kwargs: Any) -> Any:
        ca_kwargs = kwargs.get("cross_attention_kwargs") or {}
        if "concat_conds" in ca_kwargs:
            c_concat = ca_kwargs["concat_conds"].to(sample)
            if sample.shape[0] != c_concat.shape[0]:
                c_concat = torch.cat([c_concat] * (sample.shape[0] // c_concat.shape[0]), dim=0)
            sample = torch.cat([sample, c_concat], dim=1)
        kwargs["cross_attention_kwargs"] = {}
        return orig_forward(sample, timestep, encoder_hidden_states, **kwargs)

    unet.forward = hooked_unet_forward
    sd_offset = sf.load_file(str(resolved))
    sd_origin = unet.state_dict()
    sd_merged = {k: sd_origin[k] + sd_offset[k] for k in sd_origin}
    unet.load_state_dict(sd_merged, strict=True)
    del sd_offset, sd_origin, sd_merged

    fp_dtype = torch.float16 if device.startswith("cuda") else torch.float32
    vae_dtype = torch.bfloat16 if device.startswith("cuda") else torch.float32
    text_encoder = text_encoder.to(device=device, dtype=fp_dtype)
    vae = vae.to(device=device, dtype=vae_dtype)
    unet = unet.to(device=device, dtype=fp_dtype)
    unet.set_attn_processor(AttnProcessor2_0())
    vae.set_attn_processor(AttnProcessor2_0())

    scheduler = DPMSolverMultistepScheduler(
        num_train_timesteps=1000,
        beta_start=0.00085,
        beta_end=0.012,
        algorithm_type="sde-dpmsolver++",
        use_karras_sigmas=True,
        steps_offset=1,
    )
    return StableDiffusionImg2ImgPipeline(
        vae=vae,
        text_encoder=text_encoder,
        tokenizer=tokenizer,
        unet=unet,
        scheduler=scheduler,
        safety_checker=None,
        requires_safety_checker=False,
        feature_extractor=None,
        image_encoder=None,
    )


def _run_iclight_softbox(
    i2i_pipe: Any,
    deflash_rgb_2k: Any,
    alpha_2k: Any,
    bg_map: Any,
    seed: int = 42,
) -> Any:
    import numpy as np
    from PIL import Image
    import torch

    side = bg_map.shape[0]
    target_h, target_w = deflash_rgb_2k.shape[:2]
    fg_small = np.asarray(
        Image.fromarray(deflash_rgb_2k).resize((side, side), Image.Resampling.LANCZOS),
        dtype=np.float32,
    )
    a_small = (
        np.asarray(
            Image.fromarray(alpha_2k).resize((side, side), Image.Resampling.BILINEAR),
            dtype=np.float32,
        )
        / 255.0
    )[:, :, None]

    fg_127 = np.clip(127.0 + (fg_small - 127.0) * a_small, 0.0, 255.0).astype(np.uint8)
    fg_t = (torch.from_numpy(fg_127).float() / 127.0 - 1.0).permute(2, 0, 1).unsqueeze(0)
    bg_t = (torch.from_numpy(bg_map).float() / 127.0 - 1.0).permute(2, 0, 1).unsqueeze(0)

    vae = i2i_pipe.vae
    fg_t = fg_t.to(device=vae.device, dtype=vae.dtype)
    bg_t = bg_t.to(device=vae.device, dtype=vae.dtype)

    with torch.inference_mode():
        concat_conds = vae.encode(fg_t).latent_dist.mode() * vae.config.scaling_factor
        bg_latent = vae.encode(bg_t).latent_dist.mode() * vae.config.scaling_factor
        rng = torch.Generator(device=vae.device).manual_seed(seed)
        latents = i2i_pipe(
            prompt=(
                "commercial ecommerce product photography, soft diffused studio softbox lighting, "
                "gentle rim light, clean shading, crisp sharp detail"
            ),
            negative_prompt="harsh flash glare, noisy, blurry, text, watermark, distorted",
            image=bg_latent,
            strength=0.85,
            num_inference_steps=20,
            guidance_scale=2.0,
            generator=rng,
            output_type="latent",
            cross_attention_kwargs={"concat_conds": concat_conds},
        ).images
        decoded = vae.decode(
            latents.to(vae.dtype) / vae.config.scaling_factor,
            return_dict=False,
        )[0]
        relit_pil = i2i_pipe.image_processor.postprocess(decoded.float(), output_type="pil")[0]

    relit_2k = relit_pil.convert("RGB").resize((target_w, target_h), Image.Resampling.BICUBIC)
    return np.asarray(relit_2k, dtype=np.uint8)


class _StudioFlowEngine:
    """Thread-safe lazy GPU model manager for StudioFlow-2K tracks."""

    def __init__(
        self,
        *,
        preferred_gpu: str = "2",
        idle_seconds: int = 300,
        min_free_mib: int = 2500,
        allow_gpu0: bool = False,
        allow_gpu1: bool = False,
        birefnet_id: str = "ZhengPeng7/BiRefNet",
        birefnet_revision: str = "",
        realplksr_weights: str = "models/upscale_models/4xNomosWebPhoto_RealPLKSR.safetensors",
        dat2_weights: str = "models/upscale_models/4xRealWebPhoto_v4_dat2.safetensors",
        kandinsky_dir: str = "models/kandinsky-imagesr2",
        kandinsky_w4a8: str = "models/kandinsky-imagesr2/Kandinsky-ImageSR-2.0-W4A8-ConvRot.safetensors",
        iclight_weights: str = "models/iclight/iclight_sd15_fc.safetensors",
        iclight_base: str = "stablediffusionapi/realistic-vision-v51",
        iclight_base_revision: str = "",
        iclight_revision: str = "",
    ) -> None:
        self.preferred_gpu = preferred_gpu
        self.idle_seconds = max(30, int(idle_seconds))
        self.min_free_mib = max(512, int(min_free_mib))
        self.allow_gpu0 = allow_gpu0
        self.allow_gpu1 = allow_gpu1
        self.studioflow_root = _discover_studioflow_root()
        self.birefnet_id = birefnet_id
        self.birefnet_revision = _validate_hf_revision(
            birefnet_revision.strip()
            or _env("MIYORI_BG_REVISION", _env("HF_HUB_REVISION", PINNED_BIREFNET_REVISION)),
            default_sha=PINNED_BIREFNET_REVISION,
            label="BiRefNet",
        )
        self.realplksr_weights = _resolve_weight_path(realplksr_weights, self.studioflow_root)
        self.dat2_weights = _resolve_weight_path(dat2_weights, self.studioflow_root)
        self.kandinsky_dir = _resolve_weight_path(kandinsky_dir, self.studioflow_root)
        self.kandinsky_w4a8 = _resolve_weight_path(kandinsky_w4a8, self.studioflow_root)
        self.iclight_weights = _resolve_weight_path(iclight_weights, self.studioflow_root)
        self.iclight_base = iclight_base
        self.iclight_base_revision = _validate_hf_revision(
            iclight_base_revision.strip() or _env("MIYORI_SD15_REVISION", PINNED_SD15_REVISION),
            default_sha=PINNED_SD15_REVISION,
            label="SD15 base",
        )
        self.iclight_revision = _validate_hf_revision(
            iclight_revision.strip() or _env("MIYORI_ICLIGHT_REVISION", PINNED_ICLIGHT_REVISION),
            default_sha=PINNED_ICLIGHT_REVISION,
            label="IC-Light",
        )

        self._lock = threading.Lock()
        self._device: str = "unloaded"
        self._last_used: float = 0.0
        self._birefnet: Any = None
        self._birefnet_local_dir: Path | None = None
        self._sr_model: Any = None
        self._sr_dtype: Any = None
        self._sr_track: str = ""
        self._iclight_pipe: Any = None
        self._softbox_map: np.ndarray | None = None
        self._kandinsky_pipe: Any = None

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "ok": True,
                "tracks": list(VALID_TRACKS),
                "loaded_track": self._sr_track or None,
                "loaded_matting": "birefnet" if self._birefnet is not None else None,
                "device": self._device,
                "preferred_gpu": self.preferred_gpu,
                "studioflow_dir": str(self.studioflow_root) if self.studioflow_root else None,
                "idle_seconds": self.idle_seconds,
            }

    def _clear_track_models(self) -> None:
        self._sr_model = None
        self._sr_dtype = None
        self._sr_track = ""
        self._iclight_pipe = None
        self._softbox_map = None
        self._kandinsky_pipe = None

    def _release_cuda(self) -> None:
        gc.collect()
        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass

    def maybe_unload_idle(self) -> bool:
        with self._lock:
            has_loaded = any(
                x is not None
                for x in (self._birefnet, self._sr_model, self._iclight_pipe, self._kandinsky_pipe)
            )
            if not has_loaded:
                return False
            if (time.monotonic() - self._last_used) < self.idle_seconds:
                return False
            self._birefnet = None
            self._clear_track_models()
            self._device = "unloaded"
        self._release_cuda()
        return True

    def _ensure_device(self, torch_mod: Any) -> str:
        if self._device in ("unloaded", ""):
            os.environ.setdefault("CUDA_DEVICE_ORDER", "PCI_BUS_ID")
            self._device = _pick_device(
                torch_mod,
                self.preferred_gpu,
                self.min_free_mib,
                allow_gpu0=self.allow_gpu0,
                allow_gpu1=self.allow_gpu1,
            )
        return self._device

    def _ensure_birefnet_snapshot(self) -> Path:
        if self._birefnet_local_dir is not None and self._birefnet_local_dir.is_dir():
            return self._birefnet_local_dir
        from huggingface_hub import snapshot_download

        local = snapshot_download(repo_id=self.birefnet_id, revision=self.birefnet_revision)
        self._birefnet_local_dir = Path(local)
        return self._birefnet_local_dir

    @staticmethod
    def _load_direct_birefnet(local_dir: Path, torch_mod: Any) -> Any:
        cfg_path = local_dir / "BiRefNet_config.py"
        mod_path = local_dir / "birefnet.py"
        weights_path = local_dir / "model.safetensors"
        if not (cfg_path.is_file() and mod_path.is_file() and weights_path.is_file()):
            raise FileNotFoundError(f"Missing BiRefNet files in {local_dir}")

        pkg_name = "_miyori_sf_birefnet_pkg"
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

    def _ensure_birefnet(self, torch_mod: Any, device: str) -> Any:
        if self._birefnet is None:
            local_dir = self._ensure_birefnet_snapshot()
            try:
                from transformers import AutoModelForImageSegmentation

                model = AutoModelForImageSegmentation.from_pretrained(
                    str(local_dir),
                    trust_remote_code=True,
                    low_cpu_mem_usage=False,
                    local_files_only=True,
                )
            except Exception:
                model = self._load_direct_birefnet(local_dir, torch_mod)
            model.eval()
            if device == "cpu":
                model = model.to(device=device, dtype=torch_mod.float32)
            else:
                model = model.to(device=device)
            self._birefnet = model
        return self._birefnet

    def _ensure_track(self, torch_mod: Any, track: str, device: str) -> None:
        if self._sr_track == track:
            return
        self._clear_track_models()
        self._release_cuda()

        if track == "realplksr":
            import spandrel

            dtype = torch_mod.float16 if device.startswith("cuda") else torch_mod.float32
            model = spandrel.ModelLoader(device=device).load_from_file(self.realplksr_weights).model
            self._sr_model = model.to(device=device, dtype=dtype).eval()
            self._sr_dtype = dtype
        elif track in ("dat2_bf16", "dat2_iclight_studio"):
            import spandrel

            # DAT-2 overflows in FP16 on Ampere (sm_86) and emits black NaN frames.
            dtype = torch_mod.bfloat16 if device.startswith("cuda") else torch_mod.float32
            model = spandrel.ModelLoader(device=device).load_from_file(self.dat2_weights).model
            self._sr_model = model.to(device=device, dtype=dtype).eval()
            self._sr_dtype = dtype
            if track == "dat2_iclight_studio":
                self._iclight_pipe = _load_iclight_pipeline(
                    self.iclight_weights,
                    self.iclight_base,
                    device,
                    base_revision=self.iclight_base_revision,
                    iclight_revision=self.iclight_revision,
                )
                self._softbox_map = _build_studio_softbox_map(size=768)
        elif track == "kandinsky_hybrid":
            from kandinsky_image_sr.quantization import load_quantized_pipeline

            self._kandinsky_pipe = load_quantized_pipeline(
                self.kandinsky_dir, self.kandinsky_w4a8, device
            )
        else:
            raise ValueError(f"Unsupported track: {track}")
        self._sr_track = track

    def process_image(
        self,
        raw_bytes: bytes,
        *,
        track: str,
        target_size: int = 2048,
        matting: str = "birefnet",
        auto_level: bool = True,
        light_mix: float = 0.45,
        occupancy: float = 0.82,
        add_contact_shadow: bool = True,
        creativity: int = 2,
    ) -> dict[str, Any]:
        if track not in VALID_TRACKS:
            raise ValueError(f"Unsupported track {track!r}; expected one of {VALID_TRACKS}")
        if matting not in VALID_MATTINGS:
            raise ValueError(f"Unsupported matting {matting!r}; expected one of {VALID_MATTINGS}")
        if self.studioflow_root is None:
            raise RuntimeError(
                "StudioFlow-2K package (studio_upscale) not found; set MIYORI_STUDIOFLOW_DIR"
            )

        try:
            from PIL import Image, ImageOps, UnidentifiedImageError
            Image.MAX_IMAGE_PIXELS = _MAX_IMAGE_PIXELS
            with Image.open(BytesIO(raw_bytes)) as opened:
                if (opened.width * opened.height) > _MAX_IMAGE_PIXELS:
                    raise _PixelLimitError(f"Image exceeds {_MAX_IMAGE_PIXELS} pixel safety limit")
                opened.load()
                raw_img = ImageOps.exif_transpose(opened).convert("RGB")
        except _PixelLimitError:
            raise
        except Image.DecompressionBombError as exc:
            raise ValueError(f"Image exceeds {_MAX_IMAGE_PIXELS} pixel safety limit") from exc
        except (UnidentifiedImageError, OSError, ValueError) as exc:
            raise ValueError("Invalid raster image") from exc

        import numpy as np
        from studio_upscale.compositor import (
            auto_level_foreground_rgba,
            compose_studio_canvas,
            compute_masked_delta_e,
            frequency_separated_blend,
            normalize_amateur_flash_and_whites,
            studio_relight_fuse,
        )
        import torch

        t0 = time.perf_counter()
        with self._lock, ExitStack() as device_scope:
            device = self._ensure_device(torch)
            if device.startswith("cuda"):
                # Triton launches on the current GPU of this HTTP request thread.
                device_scope.enter_context(torch.cuda.device(device))
            birefnet = self._ensure_birefnet(torch, device) if matting == "birefnet" else None
            self._ensure_track(torch, track, device)
            self._last_used = time.monotonic()

            if birefnet is not None:
                fg_rgba = _matte_with_birefnet(raw_img, birefnet, device)
            else:
                from studio_upscale.comfy_client import extract_clean_studio_rgba_offline

                fg_rgba = extract_clean_studio_rgba_offline(raw_img)

            canvas_2k, alpha_2k, _ = compose_studio_canvas(
                fg_rgba,
                target_size=target_size,
                occupancy=occupancy,
                add_contact_shadow=add_contact_shadow,
            )
            ref_arr = np.asarray(canvas_2k, dtype=np.uint8)
            deskew_deg = 0.0

            if track in ("realplksr", "dat2_bf16", "dat2_iclight_studio"):
                fg_for_sr = _downscale_for_sr(fg_rgba, target_size)
                upscaled_fg = _tiled_spandrel_sr(
                    fg_for_sr.convert("RGB"),
                    self._sr_model,
                    device=device,
                    dtype=self._sr_dtype,
                    model_scale=4,
                )
                alpha_scaled = fg_for_sr.getchannel("A").resize(
                    upscaled_fg.size, Image.Resampling.BICUBIC
                )
                upscaled_rgba = upscaled_fg.convert("RGBA")
                upscaled_rgba.putalpha(alpha_scaled)
                if track == "dat2_iclight_studio" and auto_level:
                    upscaled_rgba, deskew_deg = auto_level_foreground_rgba(upscaled_rgba)

                if track == "dat2_iclight_studio":
                    placed_img, final_alpha, _ = compose_studio_canvas(
                        upscaled_rgba,
                        target_size=target_size,
                        occupancy=occupancy,
                        add_contact_shadow=False,
                    )
                    deflash_arr = normalize_amateur_flash_and_whites(
                        np.asarray(placed_img, dtype=np.uint8), final_alpha
                    )
                    ic_2k = _run_iclight_softbox(
                        self._iclight_pipe, deflash_arr, final_alpha, self._softbox_map
                    )
                    final_arr = studio_relight_fuse(
                        structure_color_ref=deflash_arr,
                        iclight_candidate=ic_2k,
                        alpha_mask=final_alpha,
                        light_mix=light_mix,
                        shadow_offset_x=14,
                    )
                    final_img = Image.fromarray(final_arr, mode="RGB")
                    delta_ref_arr = deflash_arr
                else:
                    final_img, final_alpha, _ = compose_studio_canvas(
                        upscaled_rgba,
                        target_size=target_size,
                        occupancy=occupancy,
                        add_contact_shadow=add_contact_shadow,
                    )
                    final_arr = np.asarray(final_img, dtype=np.uint8)
                    delta_ref_arr = ref_arr
            else:
                canvas_1k, _, _ = compose_studio_canvas(
                    fg_rgba,
                    target_size=1024,
                    occupancy=occupancy,
                    add_contact_shadow=add_contact_shadow,
                )
                import tempfile

                with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
                    tmp_path = Path(tmp.name)
                try:
                    canvas_1k.save(tmp_path)
                    cand_2k = self._kandinsky_pipe(
                        str(tmp_path),
                        upscale_factor=2,
                        creativity=int(creativity),
                    ).images[0].convert("RGB")
                finally:
                    tmp_path.unlink(missing_ok=True)
                if cand_2k.size != (target_size, target_size):
                    cand_2k = cand_2k.resize((target_size, target_size), Image.Resampling.BICUBIC)
                cand_arr = np.asarray(cand_2k, dtype=np.uint8)
                final_arr = frequency_separated_blend(
                    ref_arr,
                    cand_arr,
                    alpha_2k,
                    protected_boxes_px=[],
                    sigma=12.0,
                    light_mix=0.55,
                )
                final_img = Image.fromarray(final_arr, mode="RGB")
                final_alpha = alpha_2k
                delta_ref_arr = ref_arr

            self._last_used = time.monotonic()

        mean_de, max_de = compute_masked_delta_e(delta_ref_arr, final_arr, final_alpha)
        buf = BytesIO()
        final_img.save(buf, format="PNG", compress_level=1)
        out_bytes = buf.getvalue()
        elapsed = time.perf_counter() - t0
        return {
            "ok": True,
            "track": track,
            "device": device,
            "b64_png": base64.b64encode(out_bytes).decode("ascii"),
            "src_size": list(raw_img.size),
            "out_size": list(final_img.size),
            "deskew_angle_deg": round(float(deskew_deg), 3),
            "elapsed_sec": round(elapsed, 3),
            "mean_delta_e": round(float(mean_de), 3),
            "max_delta_e": round(float(max_de), 3),
        }


DEFAULT_MAX_CONCURRENT = max(1, _env_int("MIYORI_STUDIOFLOW_MAX_CONCURRENT", 2))
DEFAULT_QUEUE_TIMEOUT_S = max(0.05, _env_float("MIYORI_STUDIOFLOW_QUEUE_TIMEOUT_S", 15.0))


_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _configured_worker_token() -> str:
    return (os.environ.get("MIYORI_STUDIOFLOW_TOKEN") or os.environ.get("MIYORI_WORKER_TOKEN") or "").strip()


def _check_worker_auth(handler: BaseHTTPRequestHandler) -> tuple[int, str] | None:
    import hmac

    expected = _configured_worker_token()
    if not expected:
        if (os.environ.get("MIYORI_WORKER_REQUIRE_AUTH") or "").strip().lower() in {"1", "true", "yes"}:
            return (503, "MIYORI_STUDIOFLOW_TOKEN is not configured")
        return None
    auth_hdr = (handler.headers.get("Authorization") or "").strip()
    if not auth_hdr.lower().startswith("bearer "):
        return (401, "Unauthorized")
    supplied = auth_hdr[7:].strip()
    if not supplied or not hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")):
        return (401, "Unauthorized")
    return None


def _make_handler(
    engine: _StudioFlowEngine,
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
            if urlsplit(self.path).path == "/health":
                self._send_json(200, engine.status())
                return
            self._send_json(404, {"ok": False, "error": "Not found"})

        def do_POST(self) -> None:  # noqa: N802
            if urlsplit(self.path).path != "/process":
                self._send_json(404, {"ok": False, "error": "Not found"}, close=True)
                return
            auth_err = _check_worker_auth(self)
            if auth_err is not None:
                self._send_json(auth_err[0], {"ok": False, "error": auth_err[1]}, close=True)
                return
            if self.headers.get_all("Transfer-Encoding"):
                self._send_json(400, {"ok": False, "error": "Transfer-Encoding is not supported"}, close=True)
                return
            cl_headers = self.headers.get_all("Content-Length") or []
            if len(cl_headers) != 1:
                self._send_json(400, {"ok": False, "error": "Missing or duplicate Content-Length"}, close=True)
                return
            cl_str = cl_headers[0].strip()
            if not (cl_str.isascii() and cl_str.isdigit()):
                self._send_json(400, {"ok": False, "error": "Invalid Content-Length"}, close=True)
                return
            content_len = int(cl_str)
            if content_len <= 0:
                self._send_json(400, {"ok": False, "error": "Empty request body"}, close=True)
                return
            if content_len > _MAX_BODY_BYTES:
                self._send_json(413, {"ok": False, "error": "Payload exceeds limit"}, close=True)
                return

            if not req_sem.acquire(timeout=wait_s):
                self._send_json(503, {"ok": False, "error": "Worker busy, retry later"}, close=True)
                return
            try:
                raw = self.rfile.read(content_len)
                if len(raw) != content_len:
                    self._send_json(400, {"ok": False, "error": "Truncated request body"}, close=True)
                    return
                try:
                    payload = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"ok": False, "error": f"Invalid JSON: {exc}"})
                    return
                if not isinstance(payload, dict):
                    self._send_json(400, {"ok": False, "error": "Expected JSON object"})
                    return

                track = str(payload.get("track") or "dat2_iclight_studio").strip()
                matting = str(payload.get("matting") or "birefnet").strip()
                if track not in VALID_TRACKS:
                    self._send_json(400, {"ok": False, "error": f"Invalid track: {track}"})
                    return
                if matting not in VALID_MATTINGS:
                    self._send_json(400, {"ok": False, "error": f"Invalid matting: {matting}"})
                    return

                b64_raw = str(payload.get("image_b64") or "").strip()
                if not b64_raw:
                    self._send_json(400, {"ok": False, "error": "Missing image_b64"})
                    return
                if "," in b64_raw and b64_raw.startswith("data:"):
                    b64_raw = b64_raw.split(",", 1)[1]
                try:
                    raw_bytes = base64.b64decode(b64_raw, validate=True)
                except (binascii.Error, ValueError):
                    self._send_json(400, {"ok": False, "error": "Invalid base64 image"})
                    return
                if len(raw_bytes) > _MAX_IMAGE_BYTES:
                    self._send_json(413, {"ok": False, "error": "Image exceeds 15 MB limit"})
                    return

                try:
                    target_size = _parse_num_param(payload, "target_size", 2048, int, 512, 4096)
                    light_mix = _parse_num_param(payload, "light_mix", 0.45, float, 0.0, 1.0)
                    occupancy = _parse_num_param(payload, "occupancy", 0.82, float, 0.5, 0.95)
                    creativity = _parse_num_param(payload, "creativity", 2, int, 1, 5)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                    return
                auto_level = bool(payload.get("auto_level", True))
                add_contact_shadow = bool(payload.get("add_contact_shadow", True))

                try:
                    result = engine.process_image(
                        raw_bytes,
                        track=track,
                        target_size=target_size,
                        matting=matting,
                        auto_level=auto_level,
                        light_mix=light_mix,
                        occupancy=occupancy,
                        add_contact_shadow=add_contact_shadow,
                        creativity=creativity,
                    )
                except _ConfigError as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)}, close=True)
                    return
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                    return
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"}, close=True)
                    return

                self._send_json(200, result)
            finally:
                req_sem.release()

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description="Miyori StudioFlow-2K GPU worker")
    parser.add_argument("--host", default=_env("MIYORI_STUDIOFLOW_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=_env_int("MIYORI_STUDIOFLOW_PORT", 8190))
    parser.add_argument("--gpu", default=_env("MIYORI_STUDIOFLOW_GPU", "2"))
    parser.add_argument(
        "--idle-seconds",
        type=int,
        default=_env_int("MIYORI_STUDIOFLOW_IDLE_SECONDS", 300),
    )
    parser.add_argument(
        "--min-free-mib",
        type=int,
        default=_env_int("MIYORI_STUDIOFLOW_MIN_FREE_MIB", 2500),
    )
    args = parser.parse_args()
    if args.host.strip().lower() not in _LOOPBACK_HOSTS and not _configured_worker_token():
        raise SystemExit("Refusing to bind non-loopback host without MIYORI_STUDIOFLOW_TOKEN or MIYORI_WORKER_TOKEN")

    engine = _StudioFlowEngine(
        preferred_gpu=args.gpu,
        idle_seconds=max(30, args.idle_seconds),
        min_free_mib=max(512, args.min_free_mib),
        allow_gpu0=_env_bool("MIYORI_STUDIOFLOW_ALLOW_GPU0", False),
        allow_gpu1=_env_bool("MIYORI_STUDIOFLOW_ALLOW_GPU1", False),
    )

    stop_event = threading.Event()

    def _watchdog() -> None:
        while not stop_event.wait(30.0):
            engine.maybe_unload_idle()

    threading.Thread(target=_watchdog, daemon=True, name="studioflow-idle-watchdog").start()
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
