"""Exercise the request-thread CUDA selection without loading GPU models."""

from __future__ import annotations

import base64
from contextlib import contextmanager
import importlib.util
from io import BytesIO
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest


def test_kandinsky_load_and_inference_use_selected_cuda_device(monkeypatch, tmp_path):
    image = pytest.importorskip("PIL.Image")
    np = pytest.importorskip("numpy")
    worker_path = Path(__file__).resolve().parents[1] / "bin" / "miyori-studioflow-worker.py"
    spec = importlib.util.spec_from_file_location("miyori_studioflow_worker", worker_path)
    assert spec is not None and spec.loader is not None
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)
    monkeypatch.setattr(worker, "_discover_studioflow_root", lambda: tmp_path)

    current_device = "cuda:0"
    events = []

    @contextmanager
    def cuda_device(device):
        nonlocal current_device
        previous = current_device
        current_device = device
        try:
            yield
        finally:
            current_device = previous

    def run_pipeline(path, *, upscale_factor, creativity):
        assert Path(path).is_file()
        assert current_device == "cuda:2"
        events.append("infer")
        return SimpleNamespace(images=[image.new("RGB", (32, 32), "white")])

    def load_pipeline(_model_dir, _weights, device):
        assert current_device == device == "cuda:2"
        events.append("load")
        return run_pipeline

    def compose_canvas(_source, *, target_size, **_kwargs):
        canvas = image.new("RGB", (target_size, target_size), "white")
        return canvas, np.full((target_size, target_size), 255, dtype=np.uint8), None

    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(cuda=SimpleNamespace(
        device=cuda_device, is_available=lambda: True, device_count=lambda: 3,
        empty_cache=lambda: None,
    )))
    monkeypatch.setitem(sys.modules, "kandinsky_image_sr.quantization", SimpleNamespace(
        load_quantized_pipeline=load_pipeline,
    ))
    monkeypatch.setitem(sys.modules, "studio_upscale.comfy_client", SimpleNamespace(
        extract_clean_studio_rgba_offline=lambda source: source.convert("RGBA"),
    ))
    monkeypatch.setitem(sys.modules, "studio_upscale.compositor", SimpleNamespace(
        auto_level_foreground_rgba=None,
        compose_studio_canvas=compose_canvas,
        compute_masked_delta_e=lambda *_args: (0.0, 0.0),
        frequency_separated_blend=lambda _reference, candidate, *_args, **_kwargs: candidate,
        normalize_amateur_flash_and_whites=None,
        studio_relight_fuse=None,
    ))

    source = BytesIO()
    image.new("RGB", (16, 16), "white").save(source, "PNG")
    engine = worker._StudioFlowEngine(preferred_gpu="2")

    for _ in range(2):
        result = engine.process_image(
            source.getvalue(), track="kandinsky_hybrid", target_size=32, matting="floodfill",
        )
        assert result["device"] == "cuda:2"
        with image.open(BytesIO(base64.b64decode(result["b64_png"]))) as output:
            assert output.size == (32, 32)
        assert current_device == "cuda:0"

    assert events == ["load", "infer", "infer"]
