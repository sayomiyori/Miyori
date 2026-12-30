"""Security and path/command-gate tests for config/mcp/miyori_mcp sidecars."""
from __future__ import annotations

import importlib
import json
from pathlib import Path
import sys
import types

import pytest


@pytest.fixture()
def mcp_sdk_stub(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    ws = tmp_path / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("WORKSPACE", str(ws))
    monkeypatch.setenv("DOCS_ROOTS", "")

    class _FakeFastMCP:
        def __init__(self, name: str, **kwargs) -> None:
            self.name = name
            self.kwargs = kwargs

        def tool(self):
            def _dec(fn):
                return fn
            return _dec

        def run(self, **kwargs) -> None:
            return None

    mcp_mod = types.ModuleType("mcp")
    srv_mod = types.ModuleType("mcp.server")
    fmcp_mod = types.ModuleType("mcp.server.fastmcp")
    fmcp_mod.FastMCP = _FakeFastMCP  # type: ignore[attr-defined]
    fmcp_mod.Image = object  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "mcp", mcp_mod)
    monkeypatch.setitem(sys.modules, "mcp.server", srv_mod)
    monkeypatch.setitem(sys.modules, "mcp.server.fastmcp", fmcp_mod)

    pkg_root = str(Path(__file__).resolve().parents[1] / "config" / "mcp")
    monkeypatch.syspath_prepend(pkg_root)
    from miyori_mcp import common

    importlib.reload(common)
    return ws


def test_common_resolve_path_blocks_traversal(mcp_sdk_stub: Path) -> None:
    from miyori_mcp import common

    importlib.reload(common)
    inside = common.resolve_path("reports/out.md")
    assert common.DEFAULT_WORKSPACE in inside.parents
    with pytest.raises(PermissionError):
        common.resolve_path("../../etc/passwd")


def test_shell_srv_gate_rejects_metacharacters_and_runs_argv(monkeypatch: pytest.MonkeyPatch, mcp_sdk_stub: Path) -> None:
    monkeypatch.setenv("SHELL_MODE", "allow")
    monkeypatch.setenv("SHELL_ALLOW", r"^ls(\s+.*)?$")

    from miyori_mcp import shell_srv

    importlib.reload(shell_srv)
    assert shell_srv._gate("ls -la") == [["ls", "-la"]]

    for bad in ("ls; id", "ls && whoami", "ls | cat", "ls > out.txt", "ls $(whoami)", "ls `id`"):
        with pytest.raises(PermissionError):
            shell_srv._gate(bad)

    calls: list[tuple[list[str], bool]] = []

    def _fake_run(argv, **kwargs):
        calls.append((list(argv), bool(kwargs.get("shell", False))))
        return types.SimpleNamespace(returncode=0, stdout="ok\n", stderr="")

    monkeypatch.setattr(shell_srv.subprocess, "run", _fake_run)
    res = json.loads(shell_srv.run("ls -la"))
    assert res["ok"] is True
    assert calls == [(["ls", "-la"], False)]


def test_comfy_srv_load_workflow_blocks_traversal(monkeypatch: pytest.MonkeyPatch, mcp_sdk_stub: Path, tmp_path: Path) -> None:
    wf_dir = tmp_path / "workflows"
    wf_dir.mkdir(parents=True, exist_ok=True)
    (wf_dir / "valid.json").write_text('{"1": {"class_type": "KSampler"}}', encoding="utf-8")
    outside = tmp_path / "secret.json"
    outside.write_text('{"secret": true}', encoding="utf-8")
    monkeypatch.setenv("COMFY_WORKFLOW_DIR", str(wf_dir))

    from miyori_mcp import comfy_srv

    importlib.reload(comfy_srv)
    assert "1" in comfy_srv._load_workflow("valid.json")
    with pytest.raises(PermissionError):
        comfy_srv._load_workflow("../secret.json")
    with pytest.raises(PermissionError):
        comfy_srv._load_workflow(str(outside))


def test_onec_srv_odata_key_suffix_sanitizes_and_validates(monkeypatch: pytest.MonkeyPatch, mcp_sdk_stub: Path) -> None:
    monkeypatch.setenv("ONEC_ENTITIES", "Catalog_Goods")
    from miyori_mcp import onec_srv

    importlib.reload(onec_srv)
    guid = "guid'12345678-1234-1234-1234-1234567890ab'"
    assert onec_srv._odata_key_suffix(guid) == f"({guid})"
    assert onec_srv._odata_key_suffix("A 'B'") == "('A%20''B''')"
    for bad in ("../Catalog_Users", "k?x=1", "k#frag", "k\nnewline", "guid'not-a-guid'"):
        with pytest.raises(ValueError):
            onec_srv._odata_key_suffix(bad)


def test_docs_srv_overwrite_normalization_and_html_escape(monkeypatch: pytest.MonkeyPatch, mcp_sdk_stub: Path) -> None:
    from miyori_mcp import docs_srv

    importlib.reload(docs_srv)
    target = mcp_sdk_stub / "report.md"
    target.write_text("existing content", encoding="utf-8")

    # Passing "report" without .md must still detect report.md and refuse overwrite=False.
    res = json.loads(docs_srv.doc_write("report", "new content", format="md", overwrite=False))
    assert res["ok"] is False
    assert "exists" in res["error"].lower()
    assert target.read_text(encoding="utf-8") == "existing content"

    src = mcp_sdk_stub / "xss.txt"
    src.write_text("<script>alert(1)</script>", encoding="utf-8")
    monkeypatch.setattr(
        docs_srv,
        "_converter",
        lambda: types.SimpleNamespace(
            convert=lambda p: types.SimpleNamespace(text_content=Path(p).read_text(encoding="utf-8"))
        ),
    )
    conv = json.loads(docs_srv.doc_convert("xss.txt", "xss.html", overwrite=True))
    assert conv["ok"] is True
    out_html = (mcp_sdk_stub / "xss.html").read_text(encoding="utf-8")
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in out_html
    assert "<script>" not in out_html
