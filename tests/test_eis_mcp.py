"""Tests for Miyori EIS MCP sidecar (config/mcp/miyori_mcp/eis_srv.py) and EIS prompt profile."""

from __future__ import annotations

import asyncio
import contextvars
import importlib
import inspect
import json
from pathlib import Path
import sys
import threading
import types

import pytest

from agent import core, prompts as prompts_mod


@pytest.fixture()
def eis_srv_mod(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    ws = tmp_path / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("WORKSPACE", str(ws))
    monkeypatch.setenv("EIS_BASE_URL", "https://eis.example.test")
    monkeypatch.setenv("EIS_AGENT_API_TOKEN", "eis-secret-token")
    monkeypatch.setenv("EIS_ALLOW_WRITE", "0")

    class _FakeFastMCP:
        def __init__(self, name: str, **kwargs) -> None:
            self.name = name
            self.kwargs = kwargs
            self.tools = {}

        def tool(self):
            def _dec(fn):
                self.tools[fn.__name__] = fn
                return fn
            return _dec

        def run(self, **kwargs) -> None:
            return None

    mcp_mod = types.ModuleType("mcp")
    srv_mod = types.ModuleType("mcp.server")
    fmcp_mod = types.ModuleType("mcp.server.fastmcp")
    fmcp_mod.FastMCP = _FakeFastMCP  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "mcp", mcp_mod)
    monkeypatch.setitem(sys.modules, "mcp.server", srv_mod)
    monkeypatch.setitem(sys.modules, "mcp.server.fastmcp", fmcp_mod)

    pkg_root = str(Path(__file__).resolve().parents[1] / "config" / "mcp")
    monkeypatch.syspath_prepend(pkg_root)
    from miyori_mcp import eis_srv

    importlib.reload(eis_srv)
    return eis_srv


def test_catalog_http_does_not_block_the_mcp_event_loop(monkeypatch, eis_srv_mod):
    srv = eis_srv_mod
    loop_thread = threading.get_ident()
    scoped = contextvars.ContextVar("reader_scope")
    seen = []

    def call(*args, **kwargs):
        seen.append((threading.get_ident(), scoped.get()))
        return False, "access_denied"

    monkeypatch.setattr(srv, "_call_eis", call)

    async def invoke(name, marker, **kwargs):
        scoped.set(marker)
        tool = srv.mcp.tools[name]
        assert inspect.iscoroutinefunction(tool)
        assert inspect.signature(tool) == inspect.signature(getattr(srv, name))
        assert json.loads(await tool(**kwargs))["error"] == "access_denied"

    async def run():
        await asyncio.gather(
            invoke("eis_get_product", "a", product_id=12, city="simferopol", variant_id="A16"),
            invoke("eis_search_products", "b", city="simferopol"),
        )

    asyncio.run(run())
    assert sorted(owner for _, owner in seen) == ["a", "b"]
    assert all(thread != loop_thread for thread, _ in seen)


def test_eis_srv_read_and_write_gates(monkeypatch: pytest.MonkeyPatch, eis_srv_mod) -> None:
    calls: list[dict] = []

    class _FakeResp:
        def __init__(self, payload: dict, status_code: int = 200) -> None:
            self.status_code = status_code
            self._payload = payload
            self.text = json.dumps(payload)

        def json(self):
            return self._payload

    class _FakeClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def request(self, method, url, params=None, json=None, headers=None):
            calls.append({"method": method, "url": url, "params": params, "json": json, "headers": headers})
            return _FakeResp({"ok": True, "echo_url": url})

    monkeypatch.setattr(eis_srv_mod.httpx, "Client", _FakeClient)

    res = json.loads(eis_srv_mod.eis_overview())
    assert res["ok"] is True
    assert calls[-1]["url"] == "https://eis.example.test/api/v1/agent/eis/overview"
    assert calls[-1]["headers"]["X-EIS-Agent-Token"] == "eis-secret-token"

    res_pos = json.loads(eis_srv_mod.eis_pos(action="lookup", warehouse="симферополь", code="460001"))
    assert res_pos["ok"] is True
    assert calls[-1]["params"]["warehouse_uuid"] == "e670cac0-a1bb-11eb-a041-0c9d927ffc6e"

    # Writes are blocked by default (EIS_ALLOW_WRITE=0)
    res_block = json.loads(eis_srv_mod.eis_update_product(12, site_title="Новое название"))
    assert res_block["ok"] is False
    assert "disabled" in res_block["error"].lower()

    res_block_media = json.loads(
        eis_srv_mod.eis_manage_media(action="attach_url", product_id=12, image_url="https://cdn.example.com/a.jpg")
    )
    assert res_block_media["ok"] is False

    # Enable writes
    monkeypatch.setenv("EIS_ALLOW_WRITE", "1")
    monkeypatch.setattr(
        eis_srv_mod.socket,
        "getaddrinfo",
        lambda host, port, *a, **kw: [(eis_srv_mod.socket.AF_INET, eis_srv_mod.socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))],
    )
    res_ok = json.loads(eis_srv_mod.eis_moderate_product(12, "approve"))
    assert res_ok["ok"] is True
    assert calls[-1]["method"] == "POST"
    assert calls[-1]["url"].endswith("/products/12/moderate")
    assert calls[-1]["json"]["action"] == "approve"

    res_media = json.loads(
        eis_srv_mod.eis_manage_media(action="attach_url", product_id=12, image_url="https://cdn.example.com/a.jpg")
    )
    assert res_media["ok"] is True
    assert calls[-1]["url"].endswith("/products/12/media-from-url")
    assert calls[-1]["json"]["remove_bg"] is True

    res_gallery = json.loads(
        eis_srv_mod.eis_manage_media(
            action="attach_page_gallery",
            product_id=12,
            page_url="https://brand.example.com/p/1",
            remove_bg=False,
        )
    )
    assert res_gallery["ok"] is True
    assert calls[-1]["url"].endswith("/products/12/media-from-page")
    assert calls[-1]["json"]["page_url"] == "https://brand.example.com/p/1"
    assert calls[-1]["json"]["remove_bg"] is False

    res_rmbg = json.loads(eis_srv_mod.eis_manage_media(action="remove_bg_media", media_id=77))
    assert res_rmbg["ok"] is True
    assert calls[-1]["method"] == "POST"
    assert calls[-1]["url"].endswith("/media/77/remove-bg")


def test_eis_employee_reads_are_scoped_and_never_use_the_service_token(monkeypatch, eis_srv_mod):
    import secrets

    srv = eis_srv_mod
    reader = secrets.token_urlsafe()
    trace = "00-" + "a" * 32 + "-" + "b" * 16 + "-01"
    headers = {"traceparent": trace}
    request = types.SimpleNamespace(headers=headers)
    ctx = types.SimpleNamespace(request_context=types.SimpleNamespace(request=request))
    monkeypatch.setattr(srv.mcp, "get_context", lambda: ctx, raising=False)
    record = dict(product_id=12, variant_id="A16", city="simferopol", model="BGV1", size_oz=16,
                  reason="reserved", available=False, checked_at="2026-12-27T09:00:00+03:00", source_id="R-2")
    seen = []

    def handle(req):
        seen.append(req)
        assert req.method == "GET"
        assert "X-EIS-Agent-Token" not in req.headers
        assert req.headers["X-EIS-Reader-Token"] == reader
        assert req.headers["traceparent"] == trace
        if req.url.path.endswith("/selection"):
            return srv.httpx.Response(200, json={"items": [{**record, "price": 8900, "available": True,
                                                           "private": "hidden"}]})
        if req.url.path.endswith("/products/12/availability"):
            return srv.httpx.Response(200, json={**record, "private": "hidden"})
        return srv.httpx.Response(403, json={"detail": "hidden"})

    client = srv.httpx.Client
    monkeypatch.setattr(srv.httpx, "Client", lambda **kw: client(transport=srv.httpx.MockTransport(handle), **kw))
    assert not json.loads(srv.eis_get_product(12, city="simferopol", variant_id="A16"))["ok"]
    assert not seen
    headers["x-eis-reader-token"] = reader
    result = srv.eis_get_product(12, city="simferopol", variant_id="A16")
    parsed = json.loads(result)
    assert parsed.pop("eis_ms") >= 0
    assert parsed == {"ok": True, "check": record}
    assert seen[-1].url.params["variant_id"] == "A16"
    assert seen[-1].url.params["city"] == "simferopol"
    selection = srv.eis_search_products(city="simferopol", size_oz=16, max_rub=8900)
    assert "hidden" not in selection and json.loads(selection)["items"][0]["variant_id"] == "A16"
    assert json.loads(selection)["eis_ms"] >= 0
    denied = srv.eis_get_product(13, city="simferopol", variant_id="A16")
    assert not json.loads(denied)["ok"] and "hidden" not in denied
    assert json.loads(denied)["eis_ms"] >= 0
    assert reader not in result + denied
    monkeypatch.setenv("EIS_ALLOW_WRITE", "1")
    assert not json.loads(srv.eis_update_product(12, site_title="blocked"))["ok"]
    assert not json.loads(srv.eis_get_product(12))["ok"]
    assert len(seen) == 3


def test_employee_selection_requires_current_explicit_city_and_stock(monkeypatch, eis_srv_mod):
    srv = eis_srv_mod
    item = dict(product_id=12, variant_id="A16", city="simferopol", model="BGV1",
                size_oz=16, price=8900, available=True)
    for bad in ({"available": None}, {"available": False}, {"available": 1}, {"city": "sevastopol"},
                {"price": -1}, {"size_oz": 14}, {"model": "BGV2"}, {"price": 9000}):
        monkeypatch.setattr(srv, "_call_eis", lambda *a, **kw: (True, {"items": [{**item, **bad}]}))
        assert not json.loads(srv.eis_search_products(q="BGV1", city="simferopol", size_oz=16, max_rub=8900))["ok"]
    monkeypatch.setattr(srv, "_call_eis", lambda *a, **kw: (True, {"items": [{**item, "available": None}]}))
    assert json.loads(srv.eis_search_products(city="simferopol", for_check=True))["ok"]


def test_eis_check_refuses_mismatched_card_and_unsafe_source(monkeypatch, eis_srv_mod):
    srv = eis_srv_mod
    card = dict(product_id=12, variant_id="A16", city="simferopol", model="BGV1", size_oz=16,
                reason="stale", available=None, checked_at="2026-12-27T09:00:00+03:00", source_id="X-1")
    for bad in ({"product_id": 13}, {"variant_id": "A14"}, {"city": "sevastopol"},
                {"source_id": "https://example.org"}, {"checked_at": "yesterday"}, {"available": True},
                {"reason": "guess"}, {"model": "[link](http://example.org)"}, {"size_oz": True}):
        monkeypatch.setattr(srv, "_call_eis", lambda *a, **kw: (True, {**card, **bad}))
        assert not json.loads(srv.eis_get_product(12, city="simferopol", variant_id="A16"))["ok"]
    monkeypatch.setattr(srv, "_call_eis", lambda *a, **kw: (True, card))
    assert json.loads(srv.eis_get_product(12, city="simferopol", variant_id="A16"))["check"]["available"] is None


def test_eis_srv_search_images_filters_stock_and_falls_back(monkeypatch: pytest.MonkeyPatch, eis_srv_mod) -> None:
    monkeypatch.setattr(eis_srv_mod, "_search_bing_images", lambda q, lim: [])
    monkeypatch.setattr(
        eis_srv_mod,
        "_search_yandex_images",
        lambda q, lim: [
            {"title": "Venum Gloves", "image_url": "https://cdn.brand.com/venum.jpg", "source_url": "", "width": None, "height": None}
        ],
    )
    monkeypatch.setattr(eis_srv_mod, "_search_ddg_images", lambda q, lim: [])
    res = json.loads(eis_srv_mod.eis_search_images("Venum Challenger 3.0", max_results=4))
    assert res["ok"] is True
    assert res["provider"] == "yandex"
    assert res["count"] == 1
    assert not eis_srv_mod._is_usable_image_url("https://www.shutterstock.com/img.jpg")
    assert not eis_srv_mod._is_usable_image_url("https://cdn.example.com/icon.svg")
    assert eis_srv_mod._is_usable_image_url("https://cdn.example.com/gloves.webp")


def test_eis_srv_bing_iusc_parsing_and_category_conflict_filter(eis_srv_mod) -> None:
    sample_html = (
        '<a class="iusc" m=\'{"murl":"https://fightwearstore.co.uk/gloves.jpg","t":"Raptor RAGE Boxing Gloves","purl":"https://fightwearstore.co.uk"}\'></a>'
        '<a class="iusc" m=\'{"murl":"https://cdn1.ozone.ru/s3/multimedia-9/c600/6720596073.jpg","t":"Борцовки RAGE FALCON черные","purl":"https://www.ozon.ru/product/1"}\'></a>'
        '<a class="iusc" m=\'{"murl":"https://cdn1.ozone.ru/s3/multimedia-9/c600/6720596073.jpg?v=2","t":"Дубль борцовок","purl":"https://www.ozon.ru/product/1"}\'></a>'
    )
    parsed = eis_srv_mod._parse_bing_iusc_items(sample_html, max_raw=10)
    assert len(parsed) == 3
    ranked = eis_srv_mod._filter_and_rank_images("Борцовки RAGE FALCON", parsed, max_results=6)
    assert len(ranked) == 1
    assert ranked[0]["image_url"] == "https://cdn1.ozone.ru/s3/multimedia-9/c600/6720596073.jpg"
    assert ranked[0]["source_url"] == "https://www.ozon.ru/product/1"
    assert ranked[0]["source_kind"] == "marketplace"


def test_eis_srv_prefers_official_and_stores_and_decodes_yandex_punycode(eis_srv_mod) -> None:
    candidates = [
        {"title": "Перчатки Rage", "image_url": "https://cdn1.ozone.ru/1.jpg", "source_url": "https://www.ozon.ru/product/1"},
        {"title": "Перчатки Rage", "image_url": "https://cdn1.ozone.ru/2.jpg", "source_url": "https://www.ozon.ru/product/2"},
        {"title": "Перчатки Rage", "image_url": "https://realpuncher.ru/1.jpg", "source_url": "https://realpuncher.ru/p/1"},
        {"title": "Перчатки Rage", "image_url": "https://sportmile.ru/1.jpg", "source_url": "https://sportmile.ru/p/1"},
        {"title": "Перчатки Rage", "image_url": "https://ragefightgear.ru/1.jpg", "source_url": "https://ragefightgear.ru/p/1"},
    ]
    ranked = eis_srv_mod._filter_and_rank_images("Перчатки крабы Rage", candidates, max_results=4)
    assert ranked[0]["source_domain"] == "ragefightgear.ru"
    assert ranked[0]["source_kind"] == "official"
    mp_count = sum(1 for item in ranked if item["source_kind"] == "marketplace")
    assert mp_count <= 1

    # Yandex snippet parser extracts title, source_url, and decoded Cyrillic domain
    yandex_html = (
        '{"origUrl":"https:\\/\\/xn--80aklsehdbmct.xn--p1ai\\/img\\/1.jpg",'
        '"snippet":{"title":"Перчатки крабы Rage","url":"https:\\/\\/xn--80aklsehdbmct.xn--p1ai\\/p\\/1","domain":"xn--80aklsehdbmct.xn--p1ai"}}'
    )
    assert eis_srv_mod._decode_domain("https://xn--80aklsehdbmct.xn--p1ai/p/1") == "спортфайтер.рф"
    assert eis_srv_mod._YANDEX_SNIPPET_TITLE_RE.search(yandex_html).group(1) == "Перчатки крабы Rage"


def test_eis_prompt_profile_and_tool_risk_classification(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("MIYORI_PROMPTS_FILE", str(tmp_path / "prompts.json"))
    agents_md = tmp_path / "AGENTS.md"
    agents_md.write_text("SECRET_HOST_AGENTS_MD", encoding="utf-8")

    assert prompts_mod.resolve_account_profile("eis", owner="miyori", user_role="admin") == "eis"
    prompt = prompts_mod.build_system_prompt(
        brand={"brand_name": "HARD-PRO Studio", "agent_name_ru": "Miyori", "agent_name_en": "Miyori"},
        workspace=tmp_path,
        agents_md=agents_md,
        agents_md_max_chars=4000,
        tone_presets={},
        owner="miyori",
        user_role="admin",
        account_profile="eis",
        about_user="Текущий экран ЕИС: Сайт и остатки",
    )
    assert "[Account profile: eis]" in prompt
    assert "mcp__eis__eis_diagnostics" in prompt
    assert "mcp__onec__onec_search" in prompt
    assert "source_url" in prompt
    assert "filler pre-tool narration" in prompt
    assert "variant_uuid" in prompt
    assert "SECRET_HOST_AGENTS_MD" not in prompt
    assert str(tmp_path) not in prompt

    # Risk classification: read tools vs mutating tools
    for tool_name in (
        "mcp__eis__eis_overview",
        "mcp__eis__eis_diagnostics",
        "mcp__eis__eis_search_products",
        "mcp__eis__eis_get_product",
        "mcp__eis__eis_exchanges",
        "mcp__eis__eis_pos",
        "mcp__eis__eis_marketplaces",
        "mcp__eis__eis_search_images",
    ):
        assert core.classify_tool_risk(tool_name) == "read", f"expected read for {tool_name}"

    for write_tool in (
        "mcp__eis__eis_update_product",
        "mcp__eis__eis_moderate_product",
        "mcp__eis__eis_manage_media",
    ):
        assert core.classify_tool_risk(write_tool) in {"write", "dangerous"}
