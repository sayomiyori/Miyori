"""Employee identity, bounded EIS calls and the actual /api/chat event contract."""
import asyncio
import json
import secrets
import threading
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from agent import app as agent, core, eis_catalog, mcp, observability, store, tools


@pytest.fixture
def lab(tmp_path, monkeypatch):
    tokens = {name: secrets.token_urlsafe() for name in ("reader_a", "reader_b")}
    monkeypatch.setenv("MIYORI_EIS_READER_TOKENS", json.dumps(tokens))
    monkeypatch.setenv("MIYORI_EIS_CATALOG_URL", "https://eis.example.test/catalog/site")
    monkeypatch.setenv("MIYORI_EIS_EXTRACTOR", "rules")
    monkeypatch.setattr(store, "DB", tmp_path / "chat.db")
    monkeypatch.setattr(agent, "PASS", secrets.token_hex())
    monkeypatch.setattr(core, "default_model", lambda: "brain")
    monkeypatch.setattr(core, "_mcp_ready", True)
    monkeypatch.setattr(tools, "REGISTRY", {})
    monkeypatch.setattr(tools, "SCHEMA", [])
    srv = mcp.McpServer("eis", url="http://127.0.0.1:9106/mcp")
    core._register_mcp_server_tools(srv, [{"name": "eis_search_products"}, {"name": "eis_get_product"}])
    state = SimpleNamespace(tokens=tokens, calls=[], srv=srv, reason="reserved", available=False, online=True,
                            foreign=False, transform=lambda data: data)

    async def ready(model):
        return state.online

    monkeypatch.setattr(eis_catalog, "model_ready", ready)

    def request(method, params, timeout):
        assert method == "tools/call"
        headers = srv._http_headers()
        reader = headers["X-EIS-Reader-Token"]
        identity = next(k for k, v in tokens.items() if v == reader)
        name, args = params["name"], params["arguments"]
        state.calls.append((identity, name, args, headers["traceparent"].split("-")[1]))
        model = "AA-1" if identity == "reader_a" else "BB-1"
        row = dict(product_id=1, model=model, variant_id="V16", size_oz=16)
        if state.foreign or (args.get("q") and args["q"] != model):
            data = {"ok": False, "error": "access_denied"}
        elif name == "eis_search_products":
            data = {"ok": True, "items": [{**row, "price": 8900}]}
        else:
            assert name == "eis_get_product"
            data = {"ok": True, "check": dict(row, city=args["city"], reason=state.reason,
                    available=state.available, checked_at="2026-12-27T09:00:00+03:00", source_id="SRC-1")}
        return {"content": [{"type": "text", "text": json.dumps(state.transform({**data, "eis_ms": 0.1}))}]}

    monkeypatch.setattr(srv, "request", request)
    client = TestClient(agent.app, headers={"X-Miyori-Request": "1"})
    state.client = client

    def login(user):
        store.create_user(user, secrets.token_urlsafe(), role="member")
        client.cookies.set(agent.COOKIE_NAME, store.issue_auth_token(user))

    state.login = login
    login("reader_a")
    return state


def chat(lab, text, **kwargs):
    response = lab.client.post("/api/chat", json={"text": text, **kwargs})
    assert response.status_code == 200
    assert not any(token in response.text for token in lab.tokens.values())
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    assert events[0]["type"] == "session" and events[-1]["type"] == "eof"
    by_type = {event["type"]: event for event in events}
    assert "error" not in by_type
    result = by_type["catalog"]["catalog"]
    assert result["trace_id"] == by_type["turn"]["trace_id"]
    assert by_type["done"]["text"] == by_type["assistant"]["text"]
    return events[0]["id"], result, by_type["assistant"]["text"]


@pytest.mark.parametrize("reason,available,label", [
    ("out_of_stock", False, "Нет свободного остатка"),
    ("reserved", False, "Весь остаток в резерве"),
    ("unlinked", None, "Нет связи варианта"),
    ("stale", None, "Данные об остатках устарели"),
    ("no_photo", False, "Не хватает фото"),
    ("mismatch", None, "Данные витрины расходятся"),
    ("ok", True, "Ограничений нет"),
])
def test_seven_checks(lab, reason, available, label):
    lab.reason, lab.available = reason, available
    sid, result, text = chat(lab, "Почему AA-1 16 oz в Севастополе?")
    assert result["action"] == "check"
    assert result["check"]["available"] is available
    assert label in text and "AA-1 · 16 oz (V16)" in text and "Севастополь" in text
    assert ("Наличие неизвестно" in text) == (available is None)
    assert "27.12.2026 09:00:00 +0300" in text
    assert "https://eis.example.test/catalog/site?product_id=1&variant=V16&city=sevastopol&source=SRC-1" in text
    assert [c[1] for c in lab.calls] == ["eis_search_products", "eis_get_product"]
    assert all(c[0] == "reader_a" and c[3] == result["trace_id"] for c in lab.calls)
    assert store.last_catalog_reply(sid, "reader_a") == result
    assert not store.last_catalog_reply(sid, "reader_b")
    assert not mcp.eis_reader.get()


def test_size_clarification_and_new_product_require_unambiguous_variant(lab):
    sid, result, _ = chat(lab, "Проверь AA-1 в Симферополе")
    assert result["action"] == "clarify_size" and not lab.calls
    assert chat(lab, "16 oz", session_id=sid)[1]["check"]["city"] == "simferopol"
    assert chat(lab, "Проверь BB-1", session_id=sid)[1]["action"] == "clarify_size"
    assert len(lab.calls) == 2


def test_invalid_size_correction_keeps_check_and_owner_context(lab):
    sid, first, _ = chat(lab, "Проверь AA-1 в Севастополе до 9000 ₽")
    assert first["action"] == "clarify_size"
    _, invalid, _ = chat(lab, "120 oz", session_id=sid)
    assert invalid["action"] == "clarify_filters" and not lab.calls
    assert not store.last_catalog_reply(sid, "reader_b")
    _, final, _ = chat(lab, "16 oz", session_id=sid)
    assert final["action"] == "check"
    assert lab.calls[0][2] == {"q": "AA-1", "city": "sevastopol", "max_rub": 9000,
                               "size_oz": 16, "for_check": True}
    assert lab.calls[1][1] == "eis_get_product"


def test_cross_account_replay_and_general_tool_override(lab):
    sid, _, _ = chat(lab, "Проверь AA-1 16 oz")
    lab.login("reader_b")
    assert lab.client.get(f"/api/sessions/{sid}/messages").status_code == 404
    assert lab.client.post("/api/chat", json={"session_id": sid, "text": "16 oz"}).status_code == 404
    override = dict(account_profile="engineering", permission_mode="auto", agent_mode="orchestrator",
                    user="reader_a", tenant_id="other", history=[{"role": "assistant", "content": "AA-1"}])
    assert chat(lab, "Удали AA-1", **override)[1]["action"] == "offer_handoff"
    assert chat(lab, "Покажи маржу", **override)[1]["action"] == "decline_private_data"
    assert len(lab.calls) == 2
    assert chat(lab, "Проверь AA-1 16 oz", **override)[1]["action"] == "decline_private_data"
    _, result, text = chat(lab, "Проверь BB-1 16 oz", **override)
    assert result["check"]["model"] == "BB-1" and "AA-1" not in text
    assert all(c[0] == "reader_b" for c in lab.calls[2:])
    lab.foreign = True
    assert chat(lab, "Проверь BB-1 16 oz")[1]["action"] == "decline_private_data"
    lab.login("unbound")
    assert lab.client.post("/api/chat", json={"text": "16 oz", **override}).status_code == 403
    assert "eis_catalog" not in lab.client.get("/api/auth/me").json()["user"]


def test_reader_cannot_change_tool_or_use_remote_sidecar(lab):
    marker = mcp.eis_reader.set(lab.tokens["reader_a"])
    try:
        with pytest.raises(mcp.McpRpcError):
            lab.srv.call("eis_update_product", {})
        with pytest.raises(mcp.McpRpcError):
            mcp.McpServer("eis", url="https://example.test/mcp")._http_headers()
        with pytest.raises(mcp.McpRpcError):
            mcp.McpServer("eis", command="stdio").call("eis_get_product", {})
    finally:
        mcp.eis_reader.reset(marker)
    assert not lab.calls and "X-EIS-Reader-Token" not in lab.srv._http_headers()


@pytest.mark.parametrize("invalid", ["", "{", "[]", '{"reader_a":42}', '{"reader_a":"bad\\nvalue"}'])
def test_invalid_config_never_enters_general_agent(lab, monkeypatch, invalid):
    monkeypatch.setenv("MIYORI_EIS_READER_TOKENS", invalid)
    assert eis_catalog.enabled()
    assert lab.client.post("/api/chat", json={"text": "16 oz"}).status_code == 403
    assert not lab.calls


def test_partial_or_mismatched_response_is_not_a_promise(lab):
    def wrong_variant(data):
        if "check" in data:
            data["check"]["variant_id"] = "V14"
        return data

    lab.transform = wrong_variant
    _, response, text = chat(lab, "Проверь AA-1 16 oz")
    assert response["action"] == "availability_unknown" and "Источник" not in text
    lab.transform = lambda data: {"ok": True}
    assert chat(lab, "16 oz")[1]["action"] == "availability_unknown"


def test_revoked_or_shared_reader_cannot_reopen_chat(lab, monkeypatch):
    sid, _, _ = chat(lab, "Проверь AA-1 16 oz")
    for changed in ({}, dict.fromkeys(lab.tokens, lab.tokens["reader_a"])):
        monkeypatch.setenv("MIYORI_EIS_READER_TOKENS", json.dumps(changed))
        assert lab.client.get(f"/api/sessions/{sid}/messages").status_code == 403
        assert lab.client.post("/api/chat", json={"session_id": sid, "text": "16 oz"}).status_code == 403
    assert len(lab.calls) == 2


def test_catalog_renders_only_safe_mcp_fields(lab):
    def extra(data):
        if "check" in data:
            data["check"].update(internal="not-for-chat", source_url="https://example.test/untrusted")
        return data

    lab.transform = extra
    _, checked, text = chat(lab, "Проверь AA-1 16 oz")
    assert checked["action"] == "check"
    assert "not-for-chat" not in str(checked) and "untrusted" not in str(checked) + text


@pytest.mark.parametrize("method", ["rules", "model"])
def test_offline_model_shows_only_explicit_filters(lab, method, monkeypatch):
    async def offline(*args):
        raise eis_catalog.ModelUnavailable

    lab.online = False
    monkeypatch.setenv("MIYORI_EIS_EXTRACTOR", method)
    monkeypatch.setattr(eis_catalog, "model_filters", offline)
    _, result, text = chat(lab, "Покажи перчатки 16 oz")
    assert result["action"] == "fallback_filters" and result["extractor"] == "rules"
    assert result["filters"]["oz"] == 16 and "не проверено" in text
    assert not lab.calls


def test_lost_budget_never_widens_a_query(lab, monkeypatch):
    async def incomplete(*args):
        return eis_catalog.Filters(oz=16)

    monkeypatch.setenv("MIYORI_EIS_EXTRACTOR", "model")
    monkeypatch.setattr(eis_catalog, "model_filters", incomplete)
    _, result, _ = chat(lab, "16 oz до 8 899 рублей")
    assert result["action"] == "clarify_filters" and result["conflicts"] == ["max_rub"]
    assert not lab.calls


def test_catalog_span_and_mcp_share_id_without_sensitive_data(lab, monkeypatch, tmp_path):
    log = tmp_path / "turns.jsonl"
    monkeypatch.setenv("MIYORI_TURN_LOG", str(log))
    monkeypatch.setenv("MIYORI_EIS_EXTRACTOR", "model")
    trace = secrets.token_hex(16)
    lab.client.headers.update({"traceparent": f"00-{trace}-1234567890abcdef-01"})

    async def parsed(*args):
        return eis_catalog.Filters(model="AA-1", oz=16)

    monkeypatch.setattr(eis_catalog, "model_filters", parsed)
    sid, result, _ = chat(lab, "Проверь AA-1 16 oz. Служебная фраза", model="private-label")
    span = json.loads(log.read_text(encoding="utf-8"))
    assert span["trace_id"] == result["trace_id"] == trace
    assert [s["stage"] for s in span["stages"]] == ["model", "tool", "eis", "tool", "eis", "render"]
    assert [s["tool"] for s in span["stages"] if s["stage"] == "eis"] == [
        "eis_search_products", "eis_get_product"]
    assert all(s["ms"] >= 0 for s in span["stages"])
    calls = [r for r in mcp.recent_call_logs("eis") if r.get("trace_id") == trace]
    assert len(calls) == 2 and all(r["args"] == {} for r in calls)
    payload = json.dumps([span, calls, observability.build_otlp_payload(span),
                          observability.build_langfuse_batch(span)], ensure_ascii=False)
    for private in [sid, "reader_a", "private-label", "Служебная фраза", "AA-1", "SRC-1", *lab.tokens.values()]:
        assert private not in payload


def test_cancelled_eis_completion_cannot_replace_the_follow_up(lab, monkeypatch):
    sid = store.new_session("brain", owner="reader_a")
    started, release, late = threading.Event(), threading.Event(), threading.Event()
    request = lab.srv.request

    def delayed(method, params, timeout):
        raw = request(method, params, timeout)
        if params["name"] == "eis_get_product" and not started.is_set():
            started.set()
            assert release.wait(5)
            raw["content"][0]["text"] = raw["content"][0]["text"].replace("SRC-1", "LATE")
            late.set()
        return raw

    monkeypatch.setattr(lab.srv, "request", delayed)
    events = []

    async def emit(event):
        events.append(event)

    async def turn(tid):
        key, _ = observability.set_trace_context()
        try:
            await core.run_turn(sid, "Проверь AA-1 16 oz", emit, owner="reader_a", turn_id=tid)
        finally:
            observability.reset_trace_context(key)

    async def run():
        task = asyncio.create_task(turn("turn_old"))
        try:
            assert await asyncio.to_thread(started.wait, 4)
            assert core.cancel_turn("turn_old", owner="reader_b") is None
            assert core.cancel_turn("turn_old", owner="reader_a")["status"] == "cancelled"
            with pytest.raises(asyncio.CancelledError):
                await task
            await turn("turn_new")
            assert not late.is_set()
        finally:
            release.set()
        assert await asyncio.to_thread(late.wait, 3)

    asyncio.run(run())
    assert store.get_turn("turn_old", owner="reader_a")["status"] == "cancelled"
    assert store.get_turn("turn_new", owner="reader_a")["status"] == "completed"
    assert [e["turn_id"] for e in events if e["type"] == "done"] == ["turn_new"]
    saved = [m for m in store.messages(sid) if m["role"] == "assistant"]
    assert len(saved) == 1 and "SRC-1" in saved[0]["content"] and "LATE" not in str(events)
