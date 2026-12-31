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
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
SHA256_IMAGE_RE = re.compile(r"@sha256:[0-9a-f]{64}\b")


def test_conftest_isolates_live_miyori_env_vars(monkeypatch) -> None:
    conftest_src = (ROOT / "tests" / "conftest.py").read_text(encoding="utf-8")
    assert "def pytest_configure" in conftest_src
    assert "autouse=True" in conftest_src
    assert 'startswith("MIYORI_")' in conftest_src

    # Verify pytest_configure strips arbitrary MIYORI_* env vars before module imports
    spec = importlib.util.spec_from_file_location("_conftest_s5", ROOT / "tests" / "conftest.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    probe_vars = ("MIYORI_SESSIONS_DB", "MIYORI_USER", "MIYORI_STUDIOFLOW_TOKEN", "MIYORI_MODELS_FILE")
    for var in probe_vars:
        assert var not in os.environ
        monkeypatch.setenv(var, "host-leak")
    mod.pytest_configure(SimpleNamespace())
    for var in probe_vars:
        assert var not in os.environ


def test_miyori_bench_env_isolation_and_explicit_file_only(monkeypatch, tmp_path: Path) -> None:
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

    # Under pytest without explicit MIYORI_ENV_FILE, nothing is loaded
    mod._load_default_env()
    assert "MIYORI_BENCH_LEAK_TEST" not in os.environ

    # With explicit MIYORI_ENV_FILE, ONLY that file is loaded (never falls through to ROOT/config/miyori.env)
    custom_env = tmp_path / "custom.env"
    custom_env.write_text("MIYORI_BENCH_CUSTOM=ok\n", encoding="utf-8")
    monkeypatch.setenv("MIYORI_ENV_FILE", str(custom_env))
    monkeypatch.delenv("MIYORI_BENCH_CUSTOM", raising=False)
    mod._load_default_env()
    assert os.environ.get("MIYORI_BENCH_CUSTOM") == "ok"
    assert "MIYORI_BENCH_LEAK_TEST" not in os.environ


def test_web_package_json_and_lockfile_have_no_latest_versions() -> None:
    pkg = json.loads((ROOT / "web" / "package.json").read_text(encoding="utf-8"))
    lock = json.loads((ROOT / "web" / "package-lock.json").read_text(encoding="utf-8"))
    root_lock = (lock.get("packages") or {}).get("", {})
    for section in ("dependencies", "devDependencies"):
        pkg_deps = pkg.get(section) or {}
        lock_deps = root_lock.get(section) or {}
        for dep, ver in pkg_deps.items():
            assert str(ver).strip().lower() != "latest", f"Floating 'latest' in web/package.json: {dep}"
            assert lock_deps.get(dep) == ver, f"Lockfile mismatch for {dep}: {lock_deps.get(dep)!r} != {ver!r}"
        for dep, ver in lock_deps.items():
            assert str(ver).strip().lower() != "latest", f"Floating 'latest' in web/package-lock.json: {dep}"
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
        assert "pip install --require-hashes --no-deps -r /app/requirements.lock" in df

        # Validate every package stanza has at least one --hash=sha256 and no unsafe directives
        stanzas: list[str] = []
        current: list[str] = []
        for raw_line in lock_txt.splitlines():
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("#"):
                if current:
                    stanzas.append("\n".join(current))
                    current = []
                continue
            assert not stripped.startswith(("-e ", "--editable", "--extra-index-url", "--find-links")), (
                f"Unsafe directive in {lock}: {stripped}"
            )
            current.append(stripped)
            if not stripped.endswith("\\"):
                stanzas.append("\n".join(current))
                current = []
        if current:
            stanzas.append("\n".join(current))
        assert len(stanzas) >= 5
        for stanza in stanzas:
            assert "==" in stanza, f"Unpinned requirement stanza in {lock}: {stanza[:80]}"
            assert "--hash=sha256:" in stanza, f"Missing sha256 hash in {lock}: {stanza[:80]}"


def test_mcp_servers_json_and_library_import_have_no_runtime_npx_y() -> None:
    cfg = json.loads((ROOT / "config" / "mcp" / "servers.json").read_text(encoding="utf-8"))
    for name, srv in (cfg.get("servers") or {}).items():
        cmd = str(srv.get("command") or "").strip().lower()
        args = [str(a) for a in (srv.get("args") or [])]
        assert cmd != "npx", f"Server {name} still uses runtime npx in config/mcp/servers.json"
        assert "-y" not in args, f"Server {name} still passes -y flag in config/mcp/servers.json"

    lib_src = (ROOT / "bin" / "miyori-library-import.py").read_text(encoding="utf-8")
    assert '"command": "npx"' not in lib_src
    assert "@playwright/mcp" not in lib_src


def test_gateway_imports_cleanly_as_standalone_script() -> None:
    # systemd launches `python gateway/gateway.py` with sys.path[0] == gateway/ (not repo root)
    code = (
        "import sys; "
        f"sys.path = [{str(ROOT / 'gateway')!r}] + [p for p in sys.path if p not in ({str(ROOT)!r}, '')]; "
        "import gateway; "
        "assert gateway._is_loopback_ip('127.0.0.1'); "
        "assert gateway._is_loopback_ip('[::1]'); "
        "print('OK')"
    )
    out = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(ROOT / "gateway"),
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert out == "OK"


def test_threat_model_exists_with_core_sections_and_accurate_ports() -> None:
    tm = (ROOT / "THREAT-MODEL.md").read_text(encoding="utf-8")
    for heading in ("Trust Boundaries", "Protected Assets", "Threat Categories", "Residual Risks"):
        assert heading in tm, f"THREAT-MODEL.md missing section: {heading}"
    for port in (":8775", ":8443", ":9443", ":9444", ":8189", ":8190", ":8191"):
        assert port in tm, f"THREAT-MODEL.md missing expected service port {port}"
    assert ":9445" not in tm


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

    # 6-column basic CSV with [N/A], inf, comma inside GPU name, negative/zero rejection, clamping
    basic_csv = (
        "0, NVIDIA GeForce RTX 3090, 12000.4, 24576, 35, 58\n"
        "1, RTX 3090, Special, [N/A], 24576, [N/A], inf\n"
        "2, RTX 3090, -50, 24576, 10, 50\n"
        "-1, Negative Idx, 0, 24576, 0, 0\n"
        "3, Zero Total, 0, 0, 0, 0\n"
        "bad, Ignored, 0, 24576, 0, 0\n"
    )
    rows = gpu_info.parse_nvidia_smi_csv(basic_csv, extended=False)
    assert len(rows) == 3
    assert rows[0]["index"] == 0 and rows[0]["used_mib"] == 12000 and rows[0]["free_mib"] == 12576
    assert rows[1]["index"] == 1 and rows[1]["name"] == "RTX 3090, Special" and rows[1]["used_mib"] == 0 and rows[1]["temp"] == 0
    assert rows[2]["index"] == 2 and rows[2]["used_mib"] == 0 and rows[2]["free_mib"] == 24576

    # 4-column CSV with two commas inside GPU name must fall through cleanly
    four_col_csv = "0, NVIDIA RTX 3090, Founders, Edition, 12000, 24576\n"
    four_rows = gpu_info.parse_nvidia_smi_csv(four_col_csv, extended=False)
    assert len(four_rows) == 1
    assert four_rows[0]["name"] == "NVIDIA RTX 3090, Founders, Edition"
    assert four_rows[0]["free_mib"] == 12000 and four_rows[0]["used_mib"] == 12576

    # 9-column and 8-column (with comma in GPU name) extended CSV
    ext_csv = (
        "0, NVIDIA RTX 3090, 42.5, 20000, 4576, 24576, 61, 210.5, 350.0\n"
        "2, RTX 3090, Special, 42.5, 20000, 24576, 61, 210.5, 350.0\n"
    )
    ext_rows = gpu_info.parse_nvidia_smi_csv(ext_csv, extended=True)
    assert len(ext_rows) == 2
    assert ext_rows[0]["free_mib"] == 4576 and ext_rows[0]["power_w"] == 210.5 and ext_rows[0]["power_limit_w"] == 350.0
    assert ext_rows[1]["name"] == "RTX 3090, Special" and ext_rows[1]["used_mib"] == 20000 and ext_rows[1]["free_mib"] == 4576

    # query_nvidia_gpus must work with runners that do not accept a `check=` kwarg
    def _minimal_runner(cmd, *, capture_output=False, text=False, timeout=None):  # noqa: ARG001
        return SimpleNamespace(returncode=0, stdout="0, RTX 3090, 1000, 24576, 15, 52\n", stderr="")

    queried = gpu_info.query_nvidia_gpus(runner=_minimal_runner)
    assert len(queried) == 1 and queried[0]["index"] == 0 and queried[0]["used_mib"] == 1000

    # net_utils loopback & local URL checks (including IPv6 brackets and IMDS/unspecified rejections)
    assert net_utils.is_loopback_ip("127.0.0.1")
    assert net_utils.is_loopback_ip("::1")
    assert net_utils.is_loopback_ip("[::1]")
    assert net_utils.is_loopback_ip("::ffff:127.0.0.1")
    assert net_utils.is_loopback_ip("[::ffff:127.0.0.1]")
    assert not net_utils.is_loopback_ip("192.168.1.10")
    assert net_utils.is_loopback_host("localhost")
    assert net_utils.is_loopback_host("[::1]")
    assert net_utils.is_local_url("http://127.0.0.1:8003/v1")
    assert net_utils.is_local_url("http://[::1]:8003/v1")
    assert net_utils.is_local_url("http://192.168.1.50:11434/v1")
    assert net_utils.is_local_url("http://[fd12:3456:789a::1]:8003/v1")
    assert not net_utils.is_local_url("http://169.254.169.254/latest/meta-data/")
    assert not net_utils.is_local_url("http://[fd00:ec2::254]/latest/meta-data/")
    assert not net_utils.is_local_url("http://0.0.0.0:8003/v1")
    assert not net_utils.is_local_url("http://[::]:8003/v1")
    assert not net_utils.is_local_url("http://[fe80::1]:8003/v1")
    assert not net_utils.is_local_url("https://api.openai.com/v1")

    # infer_thinking_mode parity between providers and registry
    for mid in ("gemini-2.5-pro", "deepseek-r1", "gpt-4o", "qwen4-35b-a3b"):
        assert providers.infer_thinking_mode(f"api:p1/{mid}") == registry.infer_thinking_mode(mid)

    # Confirm models.gpu_info, models.net_utils, models.registry stay FastAPI-free and httpx-free
    out = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, models.gpu_info, models.net_utils, models.registry; "
            "print('fastapi' in sys.modules, 'httpx' in sys.modules)",
        ],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert out == "False False"
