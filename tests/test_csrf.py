"""CSRF protection on browser-facing state-changing endpoints."""
import importlib

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.requests import Request


def make_request(method="POST", headers=None, path="/"):
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "query_string": b"",
        "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()],
    }
    return Request(scope)


def test_safe_methods_do_not_need_the_header():
    from agent.security import check_csrf

    for method in ("GET", "HEAD", "OPTIONS"):
        check_csrf(make_request(method))


def test_post_without_header_is_rejected():
    from agent.security import check_csrf

    with pytest.raises(HTTPException) as exc:
        check_csrf(make_request("POST"))
    assert exc.value.status_code == 403


def test_post_with_header_passes():
    from agent.security import check_csrf

    check_csrf(make_request("POST", {"X-Miyori-Request": "1"}))


def test_cross_site_origin_is_rejected():
    from agent.security import check_csrf

    with pytest.raises(HTTPException) as exc:
        check_csrf(make_request("POST", {"X-Miyori-Request": "1",
                                         "Origin": "http://evil.example",
                                         "Host": "127.0.0.1:9444"}))
    assert exc.value.status_code == 403


def test_same_origin_is_accepted():
    from agent.security import check_csrf

    check_csrf(make_request("POST", {"X-Miyori-Request": "1",
                                     "Origin": "http://127.0.0.1:9444",
                                     "Host": "127.0.0.1:9444"}))


def test_allowlisted_origin_is_accepted(monkeypatch):
    from agent import security

    monkeypatch.setenv("MIYORI_ALLOWED_ORIGINS", "https://ui.example")
    security.check_csrf(make_request("POST", {"X-Miyori-Request": "1",
                                              "Origin": "https://ui.example",
                                              "Host": "127.0.0.1:9444"}))


def test_hub_state_change_requires_header(monkeypatch, tmp_path):
    monkeypatch.setenv("MIYORI_PASS", "secret")
    monkeypatch.setenv("MIYORI_USER", "user")
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_BENCH_DB", str(tmp_path / "bench.sqlite"))
    monkeypatch.setenv("MIYORI_MODELS_FILE", str(tmp_path / "profiles.json"))
    (tmp_path / "profiles.json").write_text('{"profiles": {}, "roles": {}}', encoding="utf-8")

    import hub.app as hub
    importlib.reload(hub)
    client = TestClient(hub.app)

    blocked = client.post("/api/models/stop", auth=("user", "secret"), json={"model": "x"})
    assert blocked.status_code == 403

    allowed = client.post("/api/models/stop", auth=("user", "secret"),
                          headers={"X-Miyori-Request": "1"}, json={"model": "x"})
    assert allowed.status_code != 403


def test_agent_session_create_requires_header(monkeypatch, tmp_path):
    monkeypatch.setenv("MIYORI_PASS", "secret")
    monkeypatch.setenv("MIYORI_USER", "user")
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(tmp_path / "sessions.sqlite"))

    import agent.app as agent_app
    importlib.reload(agent_app)
    client = TestClient(agent_app.app)

    blocked = client.post("/api/sessions", auth=("user", "secret"))
    assert blocked.status_code == 403

    allowed = client.post("/api/sessions", auth=("user", "secret"),
                          headers={"X-Miyori-Request": "1"})
    assert allowed.status_code == 200


def test_ui_html_and_hub_send_csrf_header_and_support_seppia(monkeypatch, tmp_path):
    from pathlib import Path

    ui_text = (Path(__file__).resolve().parents[1] / "agent" / "ui.html").read_text(encoding="utf-8")
    assert ui_text.count("X-Miyori-Request") >= 2
    assert "ResizeObserver" in ui_text
    assert "ctxmeter" in ui_text and "524288" in ui_text
    assert "toolband" in ui_text
    assert "preventDefault" in ui_text

    monkeypatch.setenv("MIYORI_PASS", "secret")
    monkeypatch.setenv("MIYORI_USER", "user")
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_BENCH_DB", str(tmp_path / "bench.sqlite"))
    monkeypatch.setenv("MIYORI_MODELS_FILE", str(tmp_path / "profiles.json"))
    (tmp_path / "profiles.json").write_text('{"profiles": {}, "roles": {}}', encoding="utf-8")

    import hub.app as hub
    importlib.reload(hub)
    assert hub.PAGE.count("X-Miyori-Request") >= 2
    assert hub.PAGE.count("X-Miyori-Request") >= hub.PAGE.count("fetch(")
    assert '"delete</button>' not in hub.PAGE
    assert "m.backend !== 'external'" in hub.PAGE
