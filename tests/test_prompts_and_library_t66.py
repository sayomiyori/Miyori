"""T-6.6 tests: account/per-model system prompts, multiline skills/plugins, library importer, and MCP catalog."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from fastapi.testclient import TestClient

from agent import app as agent_app
from agent import core, prompts as prompts_mod, skills as skills_mod

HERE = Path(__file__).resolve().parent.parent


def _load_importer():
    spec = importlib.util.spec_from_file_location("miyori_library_import", HERE / "bin" / "miyori-library-import.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_account_profile_and_per_model_system_prompts(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("MIYORI_PROMPTS_FILE", str(tmp_path / "prompts.json"))
    agents_md = tmp_path / "AGENTS.md"
    agents_md.write_text("INTERNAL_REPO_RULE_MARKER", encoding="utf-8")

    assert prompts_mod.resolve_account_profile("auto", owner="team", user_role="admin") == "team"
    assert prompts_mod.resolve_account_profile("auto", owner="alice", user_role="member") == "team"
    assert prompts_mod.resolve_account_profile("auto", owner="hardpro", user_role="admin", admin_user="hardpro") == "engineering"
    assert prompts_mod.resolve_account_profile("engineering", owner="team", user_role="member") == "engineering"

    prompts_mod.save_server_prompts(
        account_prompts={"team": "Всегда используй стандарты HARD-PRO."},
        model_prompts={"qwen4-35b-a3b": "Отвечай сперва кратким выводом."},
    )

    p_team_qwen = prompts_mod.build_system_prompt(
        brand={"brand_name": "HARD-PRO Studio", "agent_name_ru": "Miyori", "agent_name_en": "Miyori"},
        workspace=tmp_path,
        agents_md=agents_md,
        agents_md_max_chars=4000,
        tone_presets={},
        owner="team",
        user_role="admin",
        model_id="qwen4-35b-a3b",
        model_prompts={"qwen4-35b-a3b": "User extra directive"},
    )
    assert "[Account profile: team]" in p_team_qwen
    assert "Всегда используй стандарты HARD-PRO." in p_team_qwen
    assert "Отвечай сперва кратким выводом." in p_team_qwen
    assert "User extra directive" in p_team_qwen
    assert "Qwen4-35B-A3B seppia 512K" in p_team_qwen
    assert "INTERNAL_REPO_RULE_MARKER" not in p_team_qwen
    assert str(tmp_path) not in p_team_qwen

    p_eng_ds = prompts_mod.build_system_prompt(
        brand={"brand_name": "HARD-PRO Studio", "agent_name_ru": "Miyori", "agent_name_en": "Miyori"},
        workspace=tmp_path,
        agents_md=agents_md,
        agents_md_max_chars=4000,
        tone_presets={},
        owner="hardpro",
        user_role="admin",
        admin_user="hardpro",
        model_id="api:opencode-go/deepseek-v4.1-flash",
    )
    assert "[Account profile: engineering]" in p_eng_ds
    assert "Model guidance (DeepSeek):" in p_eng_ds
    assert "INTERNAL_REPO_RULE_MARKER" in p_eng_ds

    p_vllm = prompts_mod.resolve_model_adapter("qwen3.5-9b-vllm")
    p_sc117 = prompts_mod.resolve_model_adapter("qwen4-35b-a3b-sc117")
    p_glm = prompts_mod.resolve_model_adapter("api:opencode-go/glm-5.4")
    assert p_vllm["key"] == "qwen3.5-9b-vllm"
    assert p_sc117["key"] == "qwen4-35b-a3b-sc117"
    assert p_glm["key"] == "glm"


def test_multiline_front_matter_plugins_toggle_and_routes(monkeypatch, tmp_path: Path) -> None:
    sdir = tmp_path / "skills"
    pdir = tmp_path / "plugins"
    (sdir / "ponytail").mkdir(parents=True)
    (sdir / "ponytail" / "SKILL.md").write_text(
        "---\nname: ponytail\nplugin: ponytail\ndescription: >\n  Lazy senior dev mode:\n  smallest change.\n---\n\n# Body\n",
        encoding="utf-8",
    )
    (sdir / "seo-audit").mkdir(parents=True)
    (sdir / "seo-audit" / "SKILL.md").write_text(
        "---\nname: seo-audit\nplugin: claude-seo\ndescription: Audit site SEO\n---\n\n# SEO\n",
        encoding="utf-8",
    )
    pdir.mkdir(parents=True)
    (pdir / "catalog.json").write_text(
        json.dumps({"plugins": [{"id": "ponytail", "name": "ponytail", "description": "Minimalist", "skills_count": 1}]}),
        encoding="utf-8",
    )

    monkeypatch.setattr(skills_mod, "SKILLS_DIR", sdir)
    monkeypatch.setattr(skills_mod, "PLUGINS_DIR", pdir)
    monkeypatch.setenv("MIYORI_PLUGINS_DIR", str(pdir))
    skills_mod.load()

    all_idx = skills_mod.index()
    assert len(all_idx) == 2
    pt_entry = next(x for x in all_idx if x["name"] == "ponytail")
    assert "Lazy senior dev mode: smallest change." in pt_entry["description"]
    assert len(skills_mod.index(query="seo")) == 1
    assert len(skills_mod.index(plugin="ponytail")) == 1
    assert "Plugin packs:" in skills_mod.prompt_block()

    skills_mod.set_plugin_enabled("ponytail", False)
    assert [x["name"] for x in skills_mod.index()] == ["seo-audit"]
    skills_mod.set_plugin_enabled("ponytail", True)
    assert len(skills_mod.index()) == 2

    monkeypatch.setenv("MIYORI_PROMPTS_FILE", str(tmp_path / "prompts.json"))
    monkeypatch.setattr(core, "WORKSPACE", tmp_path)
    mcp_ws = tmp_path / "mcp"
    mcp_ws.mkdir(parents=True)
    (mcp_ws / "servers.json").write_text(
        json.dumps({"servers": {"docs": {"transport": "streamable-http", "url": "http://127.0.0.1:9101/mcp"}}}),
        encoding="utf-8",
    )

    agent_app.app.dependency_overrides[agent_app.auth] = lambda: "qa_admin"
    agent_app.app.dependency_overrides[agent_app.auth_info] = lambda: {"username": "qa_admin", "role": "admin"}
    try:
        client = TestClient(agent_app.app)
        r_prompts = client.get("/api/prompts?model=qwen4-35b-a3b&account_profile=team")
        assert r_prompts.status_code == 200
        assert "[Account profile: team]" in r_prompts.json().get("preview", "")

        r_plugs = client.get("/api/plugins")
        assert r_plugs.status_code == 200
        assert any(p["id"] == "ponytail" for p in r_plugs.json()["plugins"])

        r_cat = client.get("/api/mcp/catalog")
        assert r_cat.status_code == 200
        assert r_cat.json()["servers"][0]["name"] == "docs"
    finally:
        agent_app.app.dependency_overrides.pop(agent_app.auth, None)
        agent_app.app.dependency_overrides.pop(agent_app.auth_info, None)


def test_library_importer_export_and_apply_roundtrip(tmp_path: Path) -> None:
    imp = _load_importer()
    fake_plugins = tmp_path / "src_plugins"
    sk_dir = fake_plugins / "migrated-settings" / "skills" / "demo-skill"
    sk_dir.mkdir(parents=True)
    (sk_dir / "SKILL.md").write_text(
        "---\nname: demo-skill\ndescription: >\n  Demo skill line.\n---\n\nRefs: E:\\Work\\Tools\\awesome-design-md\\design-md\n",
        encoding="utf-8",
    )
    (sk_dir / "helper.py").write_text("print('ok')\n", encoding="utf-8")
    (sk_dir / ".env").write_text("SECRET=leak\n", encoding="utf-8")

    fake_design = tmp_path / "design-md" / "stripe"
    fake_design.mkdir(parents=True)
    (fake_design / "DESIGN.md").write_text("# Stripe Design\n", encoding="utf-8")

    bundle = tmp_path / "bundle.tar.gz"
    exp = imp.export_bundle(
        bundle,
        plugins_root=fake_plugins,
        extra_sources=[],
        design_md_dir=tmp_path / "design-md",
    )
    assert exp["skills_exported"] == 1
    assert exp["brand_designs_exported"] == 1

    target_ws = tmp_path / "target_ws"
    app_res = imp.apply_bundle(bundle, target_ws, git_commit=False)
    assert app_res["skills_imported"] == 1
    assert app_res["brand_designs_imported"] == 1
    assert app_res["mcp_servers_total"] >= 14

    imported_md = (target_ws / "skills" / "demo-skill" / "SKILL.md").read_text(encoding="utf-8")
    assert "plugin: migrated-settings" in imported_md
    assert "/srv/models/miyori-workspaces/references/awesome-design-md" in imported_md
    assert not (target_ws / "skills" / "demo-skill" / ".env").exists()
    assert (target_ws / "references" / "awesome-design-md" / "stripe" / "DESIGN.md").is_file()

    mcp_txt = (target_ws / "mcp" / "servers.json").read_text(encoding="utf-8")
    assert "HardPro-12345" not in mcp_txt
    assert "${HARDPRO_SSH_PASSWORD}" in mcp_txt
