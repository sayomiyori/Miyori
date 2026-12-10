import asyncio
import inspect
import json

from agent import mcp, skills, status_report, store, tools


def test_store_session_lifecycle(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB", tmp_path / "sessions.sqlite")
    sid = store.new_session("test-model")
    store.append(sid, "user", "hello")
    store.append(sid, "assistant", "hi", {"usage": {"total_tokens": 3}})
    store.touch(sid, "first line")

    sessions = store.sessions()
    assert sessions and sessions[0]["id"] == sid
    assert sessions[0]["title"] == "first line"

    history = store.history(sid)
    assert [m["role"] for m in history] == ["user", "assistant"]
    assert len(store.messages(sid)) == 2

    store.drop(sid)
    assert store.sessions() == []


def test_skills_index_reads_front_matter(tmp_path, monkeypatch):
    skill_dir = tmp_path / "skills" / "demo"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: demo\ndescription: Demo skill\n---\n\nBody line\n", encoding="utf-8")
    monkeypatch.setattr(skills, "SKILLS_DIR", tmp_path / "skills")
    skills.load()
    indexed = skills.index()
    assert indexed == [{"name": "demo", "description": "Demo skill"}]
    assert "Body line" in skills.read("demo")
    assert "demo" in skills.prompt_block()


def test_mcp_load_servers_skips_disabled_and_commandless(tmp_path):
    cfg = {
        "servers": {
            "ok": {"command": "npx", "args": ["-y", "pkg"]},
            "off": {"command": "npx", "disabled": True},
            "broken": {"args": ["x"]},
        }
    }
    path = tmp_path / "mcp.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    servers = mcp.load_servers(path)
    assert [s.name for s in servers] == ["ok"]
    assert servers[0].args == ["-y", "pkg"]


def test_mcp_load_servers_missing_file(tmp_path):
    assert mcp.load_servers(tmp_path / "absent.json") == []


def test_tools_resolve_and_clip(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "WORKSPACE", tmp_path)
    assert tools._resolve("a/b.txt") == tmp_path / "a" / "b.txt"
    absolute = tmp_path / "abs.txt"
    assert tools._resolve(str(absolute)) == absolute

    monkeypatch.setattr(tools, "MAX_OUT", 5)
    assert tools._clip("abcdefgh") .startswith("abcde")
    assert "truncated" in tools._clip("abcdefgh")


def test_tools_reject_unknown_tool():
    result = tools.call("nope", {})
    assert result["ok"] is False
    assert "unknown tool" in result["error"]


def test_tools_schemas_have_unique_names():
    names = [entry["function"]["name"] for entry in tools.schemas()]
    assert len(names) == len(set(names))
    assert {"shell", "read_file", "gpu_status"} <= set(names)


def test_status_report_model_id_is_stable():
    assert status_report.MODEL_ID == "miyori_host_report"
    assert inspect.iscoroutinefunction(status_report.completion)
