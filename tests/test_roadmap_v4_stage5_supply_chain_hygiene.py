"""Tests for Roadmap v4 Stage 5 (HAR-258):
Supply chain pinning, pytest isolation, Modern Python pyproject.toml, and Python deduplication.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHA256_IMAGE_RE = re.compile(r"@sha256:[0-9a-f]{64}\b")


def test_conftest_isolates_live_miyori_env_vars() -> None:
    conftest_src = (ROOT / "tests" / "conftest.py").read_text(encoding="utf-8")
    assert "autouse=True" in conftest_src
    for var in (
        "MIYORI_EMBED_BASE",
        "MIYORI_QDRANT_URL",
        "MIYORI_RETRIEVAL_TOKEN",
        "MIYORI_MODELS_FILE",
        "MIYORI_ENV_FILE",
    ):
        assert var in conftest_src
        assert var not in os.environ


def test_miyori_bench_skips_default_env_under_pytest(monkeypatch, tmp_path: Path) -> None:
    spec = importlib.util.spec_from_file_location("_bench_s5", ROOT / "bin" / "miyori-bench.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    fake_root = tmp_path / "repo"
    (fake_root / "config").mkdir(parents=True)
    (fake_root / "config" / "miyori.env").write_text("MIYORI_BENCH_LEAK_TEST=leaked\n", encoding="utf-8")
    monkeypatch.setattr(mod, "ROOT", fake_root)
    monkeypatch.delenv("MIYORI_ENV_FILE", raising=False)
    monkeypatch.delenv("MIYORI_BENCH_LEAK_TEST", raising=False)
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "tests/test_roadmap_v4_stage5_supply_chain_hygiene.py::test")

    mod._load_default_env()
    assert "MIYORI_BENCH_LEAK_TEST" not in os.environ


def test_web_package_json_has_no_latest_versions() -> None:
    pkg = json.loads((ROOT / "web" / "package.json").read_text(encoding="utf-8"))
    for section in ("dependencies", "devDependencies"):
        for dep, ver in (pkg.get(section) or {}).items():
            assert str(ver).strip().lower() != "latest", f"Floating 'latest' in web/package.json: {dep}"
    assert pkg.get("overrides", {}).get("postcss") == "^8.5.23"


def test_all_dockerfiles_and_compose_images_are_sha256_pinned() -> None:
    targets = list((ROOT / "config").rglob("Dockerfile*")) + list((ROOT / "config").rglob("docker-compose*.yml"))
    assert len(targets) >= 7
    checked = 0
    for path in targets:
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            if stripped.startswith("FROM ") or stripped.startswith("image:"):
                checked += 1
                assert SHA256_IMAGE_RE.search(stripped), f"Unpinned image in {path.relative_to(ROOT)}:{lineno}: {stripped}"
    assert checked >= 12


def test_mcp_and_retrieval_dockerfiles_use_hash_pinned_lockfiles() -> None:
    for svc in ("mcp", "retrieval"):
        df = (ROOT / "config" / svc / "Dockerfile").read_text(encoding="utf-8")
        lock = ROOT / "config" / svc / "requirements.lock"
        assert lock.is_file(), f"Missing hash-pinned lockfile: {lock}"
        lock_txt = lock.read_text(encoding="utf-8")
        assert "--hash=sha256:" in lock_txt
        assert "pip install --require-hashes -r /app/requirements.lock" in df


def test_mcp_servers_json_has_no_runtime_npx_y() -> None:
    cfg = json.loads((ROOT / "config" / "mcp" / "servers.json").read_text(encoding="utf-8"))
    for name, srv in (cfg.get("servers") or {}).items():
        cmd = str(srv.get("command") or "").strip().lower()
        args = [str(a) for a in (srv.get("args") or [])]
        assert cmd != "npx", f"Server {name} still uses runtime npx in config/mcp/servers.json"
        assert "-y" not in args, f"Server {name} still passes -y flag in config/mcp/servers.json"


def test_threat_model_exists_with_core_sections() -> None:
    tm = (ROOT / "THREAT-MODEL.md").read_text(encoding="utf-8")
    for heading in ("Trust Boundaries", "Protected Assets", "Threat Categories", "Residual Risks"):
        assert heading in tm, f"THREAT-MODEL.md missing section: {heading}"


def test_pyproject_modern_python_configuration() -> None:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "dev" in data.get("dependency-groups", {})
    opt = data.get("project", {}).get("optional-dependencies", {})
    assert "docs" in opt and "temporal" in opt
    ruff_cfg = data.get("tool", {}).get("ruff", {})
    assert ruff_cfg.get("target-version") == "py311"
    ty_env = data.get("tool", {}).get("ty", {}).get("environment", {})
    assert ty_env.get("python-version") == "3.11"


def test_shared_gpu_info_net_utils_and_thinking_mode_dedup() -> None:
    from agent import providers
    from models import gpu_info, net_utils, registry

    # 6-column basic CSV with [N/A], inf, and comma inside GPU name
    basic_csv = (
        "0, NVIDIA GeForce RTX 3090, 12000.4, 24576, 35, 58\n"
        "1, RTX 3090, Special, [N/A], 24576, [N/A], inf\n"
        "bad, Ignored, 0, 24576, 0, 0\n"
    )
    rows = gpu_info.parse_nvidia_smi_csv(basic_csv, extended=False)
    assert len(rows) == 2
    assert rows[0]["index"] == 0 and rows[0]["used_mib"] == 12000 and rows[0]["free_mib"] == 12576
    assert rows[1]["index"] == 1 and rows[1]["name"] == "RTX 3090, Special" and rows[1]["used_mib"] == 0 and rows[1]["temp"] == 0

    # 9-column extended CSV
    ext_csv = "0, NVIDIA RTX 3090, 42.5, 20000, 4576, 24576, 61, 210.5, 350.0\n"
    ext_rows = gpu_info.parse_nvidia_smi_csv(ext_csv, extended=True)
    assert len(ext_rows) == 1
    assert ext_rows[0]["free_mib"] == 4576
    assert ext_rows[0]["power_w"] == 210.5 and ext_rows[0]["power_limit_w"] == 350.0

    # net_utils loopback & local URL checks
    assert net_utils.is_loopback_ip("127.0.0.1")
    assert net_utils.is_loopback_ip("::ffff:127.0.0.1")
    assert not net_utils.is_loopback_ip("192.168.1.10")
    assert net_utils.is_loopback_host("localhost")
    assert net_utils.is_local_url("http://127.0.0.1:8003/v1")
    assert net_utils.is_local_url("http://192.168.1.50:11434/v1")
    assert not net_utils.is_local_url("http://169.254.169.254/latest/meta-data/")
    assert not net_utils.is_local_url("https://api.openai.com/v1")

    # infer_thinking_mode parity between providers and registry
    for mid in ("gemini-2.5-pro", "deepseek-r1", "gpt-4o", "qwen4-35b-a3b"):
        assert providers.infer_thinking_mode(f"api:p1/{mid}") == registry.infer_thinking_mode(mid)

    # Confirm models.gpu_info and models.net_utils stay FastAPI-free
    out = subprocess.run(
        [sys.executable, "-c", "import sys, models.gpu_info, models.net_utils, models.registry; print('fastapi' in sys.modules)"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert out == "False"
