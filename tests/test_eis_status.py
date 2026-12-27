"""The EIS widget must distinguish agent liveness from its dependencies."""
import secrets

import httpx
import pytest
from fastapi.testclient import TestClient

from agent import app as agent_app


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(agent_app, "PASS", secrets.token_hex())
    monkeypatch.setattr(agent_app.store, "DB", tmp_path / "sessions.sqlite")
    monkeypatch.setattr(agent_app.core, "default_model", lambda: "brain")
    monkeypatch.setattr(agent_app.core, "endpoint_info", lambda name: (
        "http://127.0.0.1:8003", name, "", "local", None,
    ))
    monkeypatch.setenv("MIYORI_BG_WORKER_URL", "http://127.0.0.1:8189")
    c = TestClient(agent_app.app)
    c.auth = (agent_app.USER, agent_app.PASS)
    return c


@pytest.mark.parametrize("down", ["model", "photos", "both", "alias", "timeout", "malformed"])
def test_eis_services_fail_independently_and_recover(client, monkeypatch, down):
    seen = []

    async def get(self, url, **kwargs):
        seen.append(url)
        if url.endswith("/health"):
            if down == "timeout":
                raise httpx.ReadTimeout("private endpoint")
            return httpx.Response(200, json={"ok": down not in ("photos", "both"), "loaded": False})
        assert url == "http://127.0.0.1:8003/v1/models"
        if down == "malformed":
            return httpx.Response(200, text="internal error details")
        if down in ("model", "both"):
            return httpx.Response(503)
        return httpx.Response(200, json={"data": [{"id": "other" if down == "alias" else "brain"}]})

    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    assert client.get("/healthz").json()["ok"] is True
    assert not seen
    response = client.get("/api/eis/status")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "model": down not in ("model", "both", "alias", "malformed"),
        "photos": down not in ("photos", "both", "timeout"),
    }
    assert len(seen) == 2
    down = ""
    assert client.get("/api/eis/status?model=brain").json() == {"model": True, "photos": True}


def test_eis_status_requires_auth_and_never_probes_external_targets(client, monkeypatch):
    async def unexpected(*args, **kwargs):
        pytest.fail("No network calls for unauthorized requests or public URLs")

    monkeypatch.setattr(httpx.AsyncClient, "get", unexpected)
    assert client.get("/api/eis/status", auth=None).status_code == 401
    monkeypatch.setenv("MIYORI_BG_WORKER_URL", "https://example.org")
    monkeypatch.setattr(agent_app.core, "endpoint_info", lambda name: (
        "https://example.org", name, "", "local", None,
    ))
    assert client.get("/api/eis/status").json() == {"model": None, "photos": None}
    assert client.get("/api/eis/status?model=api:example/foo").json()["model"] is None
