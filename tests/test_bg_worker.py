"""Unit tests for miyori-bg-worker transparent-border detection and RGB preparation."""

from __future__ import annotations

import importlib.util
from io import BytesIO
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("PIL.Image")
from PIL import Image, ImageDraw


def _load_worker_module():
    worker_path = Path(__file__).resolve().parent.parent / "bin" / "miyori-bg-worker.py"
    spec = importlib.util.spec_from_file_location("miyori_bg_worker_mod", worker_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class _StubEngine:
    def __init__(self) -> None:
        self.calls: list[Image.Image] = []

    def predict_mask(self, rgb_img: Image.Image) -> tuple[Image.Image, str]:
        self.calls.append(rgb_img.copy())
        w, h = rgb_img.size
        mask = Image.new("L", (w, h), 0)
        draw = ImageDraw.Draw(mask)
        draw.ellipse((w // 4, h // 4, 3 * w // 4, 3 * h // 4), fill=255)
        return mask, "stub"


def _to_png_bytes(img: Image.Image) -> bytes:
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_thin_transparent_side_edges_are_segmented() -> None:
    mod = _load_worker_module()
    # 100x120 dark photo with 2px transparent strips on left and right
    img = Image.new("RGBA", (100, 120), (30, 35, 40, 255))
    arr = np.asarray(img).copy()
    arr[:, :2, 3] = 0
    arr[:, -2:, 3] = 0
    img = Image.fromarray(arr, mode="RGBA")

    assert mod._has_transparent_border(img) is False

    engine = _StubEngine()
    out_bytes, removed, device = mod.remove_background_bytes(engine, _to_png_bytes(img))
    assert removed is True
    assert device == "stub"
    assert len(engine.calls) == 1
    assert engine.calls[0].size == (96, 120)
    out_img = Image.open(BytesIO(out_bytes))
    assert out_img.mode == "RGBA"


def test_outer_transparent_padding_around_opaque_photo_is_segmented() -> None:
    mod = _load_worker_module()
    # Opaque 100x120 dark photo wrapped in 84px transparent padding (like wb_559_1..5.png)
    canvas = Image.new("RGBA", (268, 288), (0, 0, 0, 0))
    photo = Image.new("RGBA", (100, 120), (35, 40, 45, 255))
    canvas.paste(photo, (84, 84))

    assert mod._has_transparent_border(canvas) is False

    engine = _StubEngine()
    out_bytes, removed, device = mod.remove_background_bytes(engine, _to_png_bytes(canvas))
    assert removed is True
    assert device == "stub"
    assert len(engine.calls) == 1
    assert engine.calls[0].size == (100, 120)
    out_img = Image.open(BytesIO(out_bytes))
    assert out_img.mode == "RGBA"


def test_rounded_corners_are_segmented_with_border_fill() -> None:
    mod = _load_worker_module()
    # 300x300 dark photo with 20px transparent rounded corners
    img = Image.new("RGBA", (300, 300), (40, 50, 60, 255))
    mask = Image.new("L", (300, 300), 0)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle((0, 0, 299, 299), radius=20, fill=255)
    img.putalpha(mask)

    assert mod._has_transparent_border(img) is False

    engine = _StubEngine()
    _, removed, device = mod.remove_background_bytes(engine, _to_png_bytes(img))
    assert removed is True
    assert device == "stub"
    assert len(engine.calls) == 1
    # Corner pixel should be filled with median opaque border color (~40, 50, 60), not black (0, 0, 0)
    corner_rgb = engine.calls[0].getpixel((0, 0))
    assert corner_rgb == (40, 50, 60)


def test_genuine_cutout_png_is_preserved_without_segmentation() -> None:
    mod = _load_worker_module()
    # Genuine circular cutout on transparent background
    img = Image.new("RGBA", (160, 160), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse((25, 25, 135, 135), fill=(220, 220, 220, 255))

    assert mod._has_transparent_border(img) is True

    engine = _StubEngine()
    _, removed, device = mod.remove_background_bytes(engine, _to_png_bytes(img))
    assert removed is True
    assert device == "already-transparent"
    assert len(engine.calls) == 0


@pytest.mark.parametrize("device", ["cpu", "cuda:0"])
def test_model_precision_matches_device(monkeypatch, tmp_path, device) -> None:
    mod = _load_worker_module()
    model = Mock()
    torch = SimpleNamespace(float32=object())
    transformer = SimpleNamespace(
        AutoModelForImageSegmentation=SimpleNamespace(
            from_pretrained=Mock(return_value=model)
        )
    )
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "transformers", transformer)
    engine = mod._BgEngine("test-model", idle_seconds=60, min_free_mib=1024)
    monkeypatch.setattr(engine, "_ensure_snapshot", lambda: tmp_path)
    monkeypatch.setattr(engine, "_pick_device", lambda *_args: device)

    assert engine._ensure_loaded_unlocked() == (model, device, torch)
    transformer.AutoModelForImageSegmentation.from_pretrained.assert_called_once_with(
        str(tmp_path),
        trust_remote_code=True,
        low_cpu_mem_usage=False,
        local_files_only=True,
    )
    if device == "cpu":
        model.to.assert_called_once_with(device="cpu", dtype=torch.float32)
    else:
        model.to.assert_called_once_with("cuda:0")


def test_bg_engine_revision_pinning_runtime_env(monkeypatch) -> None:
    monkeypatch.delenv("MIYORI_ALLOW_MUTABLE_HF_REVISION", raising=False)
    monkeypatch.delenv("MIYORI_BG_REVISION", raising=False)
    monkeypatch.delenv("HF_HUB_REVISION", raising=False)
    mod = _load_worker_module()

    eng_default = mod._BgEngine("ZhengPeng7/BiRefNet", idle_seconds=60, min_free_mib=1024)
    assert eng_default.revision == mod.PINNED_BIREFNET_REVISION

    monkeypatch.setenv("MIYORI_BG_REVISION", "main")
    with pytest.raises(ValueError, match="pinned 40-char commit SHA"):
        mod._BgEngine("ZhengPeng7/BiRefNet", idle_seconds=60, min_free_mib=1024)

    alt_sha = "b" * 40
    monkeypatch.setenv("MIYORI_BG_REVISION", alt_sha)
    eng_rt = mod._BgEngine("ZhengPeng7/BiRefNet", idle_seconds=60, min_free_mib=1024)
    assert eng_rt.revision == alt_sha


def test_bg_worker_excludes_gpu0_and_gpu1_and_closes_413(monkeypatch) -> None:
    import socket
    import threading
    from http.server import ThreadingHTTPServer

    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    monkeypatch.delenv("MIYORI_BG_ALLOW_GPU0", raising=False)
    monkeypatch.delenv("MIYORI_BG_ALLOW_GPU1", raising=False)
    mod = _load_worker_module()

    gb = 1024 * 1024 * 1024
    # GPU 0 and GPU 1 have plenty of free VRAM, GPU 2 is full (only 500 MiB free) -> must fall back to cpu!
    fake_torch = SimpleNamespace(
        cuda=SimpleNamespace(
            is_available=lambda: True,
            device_count=lambda: 3,
            mem_get_info=lambda idx: (
                (20 * gb, 24 * gb) if idx in (0, 1) else (500 * 1024 * 1024, 24 * gb)
            ),
        )
    )
    assert mod._BgEngine._pick_device(fake_torch, 2500, "2") == "cpu"
    assert mod._BgEngine._pick_device(fake_torch, 2500, "auto") == "cpu"
    assert mod._BgEngine._pick_device(fake_torch, 2500, "0") == "cpu"
    assert mod._BgEngine._pick_device(fake_torch, 2500, "1") == "cpu"

    # When GPU 2 has enough free VRAM, default preferred_gpu='2' picks cuda:2
    fake_torch_gpu2_ok = SimpleNamespace(
        cuda=SimpleNamespace(
            is_available=lambda: True,
            device_count=lambda: 3,
            mem_get_info=lambda idx: (10 * gb, 24 * gb),
        )
    )
    assert mod._BgEngine._pick_device(fake_torch_gpu2_ok, 2500, "2") == "cuda:2"

    # HTTP/1.1 413 closes keep-alive connection cleanly
    eng = mod._BgEngine("ZhengPeng7/BiRefNet", idle_seconds=60, min_free_mib=1024, preferred_gpu="cpu")
    server = ThreadingHTTPServer(("127.0.0.1", 0), mod._make_handler(eng))
    server.daemon_threads = True
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        with socket.create_connection(("127.0.0.1", server.server_address[1]), timeout=3.0) as sock:
            sock.sendall(
                b"POST /remove-bg HTTP/1.1\r\n"
                b"Host: 127.0.0.1\r\n"
                b"Content-Length: 999999999\r\n"
                b"Connection: keep-alive\r\n\r\n"
            )
            resp = sock.recv(4096).decode("latin-1", "replace")
            assert "413" in resp.splitlines()[0]
            assert "connection: close" in resp.lower()
    finally:
        server.shutdown()
        server.server_close()


def test_bg_worker_uuid_fail_closed_and_http_framing(monkeypatch) -> None:
    import socket
    import threading
    from http.server import ThreadingHTTPServer

    mod = _load_worker_module()

    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "GPU-12345678-aaaa")
    assert mod._visible_physical_gpu_ids() == []
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "-1")
    assert mod._visible_physical_gpu_ids() == []
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)

    eng = mod._BgEngine("ZhengPeng7/BiRefNet", idle_seconds=60, min_free_mib=1024, preferred_gpu="cpu")
    server = ThreadingHTTPServer(("127.0.0.1", 0), mod._make_handler(eng))
    server.daemon_threads = True
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        for req_bytes in (
            b"POST /remove-bg HTTP/1.1\r\nHost: 127.0.0.1\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n",
            b"POST /remove-bg HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 4\r\nContent-Length: 4\r\n\r\n1234",
        ):
            with socket.create_connection(("127.0.0.1", server.server_address[1]), timeout=3.0) as sock:
                sock.sendall(req_bytes)
                resp = sock.recv(4096).decode("latin-1", "replace")
                assert "400" in resp.splitlines()[0]
                assert "connection: close" in resp.lower()
    finally:
        server.shutdown()
        server.server_close()
