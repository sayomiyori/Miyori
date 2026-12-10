"""Publication hardening: pinned inputs, ignore rules, escaping, safe defaults."""
import importlib.util
import re
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]


def test_constraints_pin_exact_versions():
    lines = [ln.strip() for ln in (HERE / "constraints.txt").read_text(encoding="utf-8").splitlines()
             if ln.strip() and not ln.startswith("#")]
    assert lines, "constraints.txt must not be empty"
    for line in lines:
        assert re.fullmatch(r"[A-Za-z0-9_.\-]+==[0-9][^\s]*", line), line


def test_librechat_image_is_pinned_by_digest():
    text = (HERE / "experiments/02-three-way/librechat/docker-compose.yml").read_text(encoding="utf-8")
    image = next(ln for ln in text.splitlines() if ln.strip().startswith("image:"))
    assert "@sha256:" in image
    assert ":latest" not in image


def test_gitignore_covers_experiment_runtime_artifacts():
    text = (HERE / ".gitignore").read_text(encoding="utf-8")
    for pattern in ("auth.json", "*.jsonl", "experiments/**/data/",
                    "experiments/**/librechat/data/"):
        assert pattern in text, pattern


def test_hub_state_embedding_escapes_closing_tags():
    import hub.app as hub

    payload = '{"note": "</script><script>alert(1)</script>"}'
    embedded = hub.embed_state(payload)
    assert "</script>" not in embedded
    assert "<\\/script>" in embedded


def test_mcp_defaults_to_the_workspace(tmp_path, monkeypatch):
    from agent import mcp

    monkeypatch.setattr(mcp, "WORKSPACE", tmp_path)
    assert mcp._cwd(None) == str(tmp_path)
    assert mcp._cwd("/tmp/explicit") == "/tmp/explicit"


def test_tap_refuses_non_loopback_by_default():
    path = HERE / "experiments/02-three-way/tap.py"
    spec = importlib.util.spec_from_file_location("miyori_tap", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]

    assert module.is_loopback("127.0.0.1") is True
    assert module.is_loopback("localhost") is True
    assert module.is_loopback("::1") is True
    assert module.is_loopback("0.0.0.0") is False
    assert module.is_loopback("192.168.1.5") is False
