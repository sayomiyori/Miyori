"""EIS HARD-PRO MCP server: diagnostics, catalog/MODX/POS/MP inspection, product image search, and gated management."""

from __future__ import annotations

import html
import json
import re
from typing import Any
from urllib.parse import quote_plus

import httpx
from mcp.server.fastmcp import FastMCP

from .common import clip, env, env_flag, env_int, fail, ok

mcp = FastMCP(
    "miyori-eis",
    host=env("MCP_HOST", "0.0.0.0"),
    port=env_int("EIS_MCP_PORT", 9106),
    stateless_http=True,
)

BASE = env("EIS_BASE_URL").rstrip("/")
TOKEN = env("EIS_AGENT_API_TOKEN")
TIMEOUT = max(5, env_int("EIS_TIMEOUT", 30))
ALLOW_WRITE = env_flag("EIS_ALLOW_WRITE", False)

_WAREHOUSE_ALIASES = {
    "sevastopol": "2c8c5ad8-9b1b-11e9-8950-bc5ff42b2249",
    "севастополь": "2c8c5ad8-9b1b-11e9-8950-bc5ff42b2249",
    "сев": "2c8c5ad8-9b1b-11e9-8950-bc5ff42b2249",
    "simferopol": "e670cac0-a1bb-11eb-a041-0c9d927ffc6e",
    "симферополь": "e670cac0-a1bb-11eb-a041-0c9d927ffc6e",
    "симф": "e670cac0-a1bb-11eb-a041-0c9d927ffc6e",
}
_VALID_STATES = frozenset({"all", "draft", "adopted", "approved", "unpublished"})
_VALID_MOD_ACTIONS = frozenset({"approve", "unpublish", "draft"})
_VALID_MP_VIEWS = frozenset({"overview", "stocks", "orders", "by-barcodes"})
_VQD_RE = re.compile(r'vqd=(?:["\']?)([0-9-]+)(?:["\']?)')
_BING_IUSC_M_RE = re.compile(r'class="iusc"[^>]*\bm=(?:"(\{.*?\})"|\'(\{.*?\})\')')
_BING_MURL_RE = re.compile(r'"murl":"(https?:\\?/\\?/[^"]+)"')
_BING_T_RE = re.compile(r'"t":"([^"]*)"')
_YANDEX_ORIG_RE = re.compile(r'"origUrl":"(https?:\\?/\\?/[^"]+)"')
_YANDEX_SNIPPET_URL_RE = re.compile(r'"snippet":\{[^}]*?"url":"(https?:\\?/\\?/[^"]+)"')
_YANDEX_GENERIC_URL_RE = re.compile(r'"url":"(https?:\\?/\\?/[^"]+)"')
_IMAGE_BAD_DOMAINS = (
    "shutterstock.com",
    "depositphotos.com",
    "istockphoto.com",
    "gettyimages.com",
    "dreamstime.com",
    "123rf.com",
    "alamy.com",
)
_PREFERRED_DOMAINS = (
    "ozone.ru",
    "ozon.ru",
    "wbbasket.ru",
    "wildberries.ru",
    "fightwear",
    "octagon",
    "venum",
    "hard-pro.ru",
)
_CATEGORY_RULES: tuple[tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]], ...] = (
    (
        ("борцовк", "wrestling shoes"),
        ("борцов", "wrestling", "обув", "shoes", "falcon", "боксерк"),
        ("перчатк", "gloves", "шлем", "helmet", "шорты", "shorts", "рашгард", "rashguard", "капа", "mouthguard", "бинт", "wraps"),
    ),
    (
        ("боксерк", "boxing shoes"),
        ("боксерк", "boxing shoes", "shoes", "обув", "борцовк"),
        ("перчатк", "gloves", "шлем", "helmet", "шорты", "shorts", "рашгард", "rashguard", "капа", "mouthguard"),
    ),
    (
        ("перчатк", "шингарт", "краги", "gloves"),
        ("перчатк", "шингарт", "краги", "gloves", "mma"),
        ("борцовк", "боксерк", "шорты", "shorts", "шлем", "helmet", "рюкзак", "backpack", "рашгард", "rashguard"),
    ),
    (
        ("шлем", "helmet", "headgear"),
        ("шлем", "helmet", "headgear"),
        ("перчатк", "gloves", "борцовк", "боксерк", "шорты", "shorts", "рашгард", "rashguard"),
    ),
    (
        ("рашгард", "rashguard"),
        ("рашгард", "rashguard", "компрессион"),
        ("перчатк", "gloves", "борцовк", "боксерк", "шлем", "helmet", "капа", "mouthguard"),
    ),
    (
        ("шорты", "shorts"),
        ("шорт", "shorts"),
        ("перчатк", "gloves", "борцовк", "боксерк", "шлем", "helmet", "капа", "mouthguard"),
    ),
    (
        ("капа", "mouthguard"),
        ("кап", "mouthguard"),
        ("перчатк", "gloves", "борцовк", "шорты", "шлем"),
    ),
    (
        ("бинт", "wraps"),
        ("бинт", "wraps"),
        ("борцовк", "шорты", "шлем", "рюкзак"),
    ),
    (
        ("кимоно", "добок", "gi"),
        ("кимоно", "добок", "дзюдоги", "gi"),
        ("перчатк", "gloves", "борцовк", "шлем", "капа"),
    ),
    (
        ("рюкзак", "сумка", "backpack", "bag"),
        ("рюкзак", "сумк", "баул", "backpack", "bag"),
        ("перчатк", "gloves", "борцовк", "шлем", "капа"),
    ),
    (
        ("щитк", "защита голен", "футы", "shin"),
        ("голен", "щитк", "фут", "shin"),
        ("перчатк", "gloves", "борцовк", "шлем", "рашгард"),
    ),
)


def _base_url() -> str:
    return (env("EIS_BASE_URL") or BASE).rstrip("/")


def _token() -> str:
    return env("EIS_AGENT_API_TOKEN") or TOKEN


def _allow_write() -> bool:
    return env_flag("EIS_ALLOW_WRITE", ALLOW_WRITE)


def _timeout() -> int:
    return max(5, env_int("EIS_TIMEOUT", TIMEOUT))


def _resolve_warehouse(raw: str) -> str:
    clean = (raw or "").strip().lower()
    if not clean:
        return _WAREHOUSE_ALIASES["sevastopol"]
    return _WAREHOUSE_ALIASES.get(clean, (raw or "").strip())


def _call_eis(
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    payload: dict[str, Any] | None = None,
    timeout: float | None = None,
) -> tuple[bool, Any]:
    base = _base_url()
    tok = _token()
    if not base or not tok:
        return False, "EIS MCP is not configured (set EIS_BASE_URL and EIS_AGENT_API_TOKEN)"
    url = f"{base}/api/v1/agent/eis/{path.lstrip('/')}"
    headers = {
        "X-EIS-Agent-Token": tok,
        "Accept": "application/json",
    }
    clean_params = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
    try:
        with httpx.Client(timeout=timeout or _timeout(), follow_redirects=False) as client:
            resp = client.request(method.upper(), url, params=clean_params or None, json=payload, headers=headers)
    except httpx.HTTPError as exc:
        return False, f"EIS connection error: {type(exc).__name__}"

    try:
        data = resp.json()
    except ValueError:
        data = {"raw": clip(resp.text, 4000)}

    if resp.status_code >= 400:
        detail = data.get("detail") if isinstance(data, dict) else None
        return False, f"EIS HTTP {resp.status_code}: {detail or str(data)[:400]}"
    return True, data


def _require_write_gate() -> str | None:
    if not _allow_write():
        return "EIS writes are disabled (set EIS_ALLOW_WRITE=1 to allow catalog updates)"
    return None


def _is_usable_image_url(url: str) -> bool:
    low = (url or "").strip().lower()
    if not (low.startswith("https://") or low.startswith("http://")):
        return False
    if low.endswith(".svg") or ".svg?" in low:
        return False
    if any(bad in low for bad in _IMAGE_BAD_DOMAINS):
        return False
    return True


def _search_ddg_images(query: str, max_results: int) -> list[dict[str, Any]]:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
    }
    with httpx.Client(timeout=20.0, follow_redirects=True, headers=headers) as client:
        r0 = client.get(f"https://duckduckgo.com/?q={quote_plus(query)}&iax=images&ia=images")
        m = _VQD_RE.search(r0.text)
        if not m:
            return []
        vqd = m.group(1)
        r1 = client.get(
            "https://duckduckgo.com/i.js",
            params={"l": "ru-ru", "o": "json", "q": query, "vqd": vqd, "f": ",,,", "p": "1"},
            headers={**headers, "Referer": "https://duckduckgo.com/"},
        )
        if r1.status_code != 200:
            return []
        data = r1.json()
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in data.get("results") or []:
        img = str(row.get("image") or "").strip()
        if not _is_usable_image_url(img) or img in seen:
            continue
        w = int(row.get("width") or 0)
        h = int(row.get("height") or 0)
        if (w and w < 250) or (h and h < 250):
            continue
        seen.add(img)
        out.append({
            "title": str(row.get("title") or "").strip()[:160],
            "image_url": img,
            "source_url": str(row.get("url") or "").strip(),
            "width": w or None,
            "height": h or None,
        })
        if len(out) >= max_results:
            break
    return out


def _norm_search_text(raw: str) -> str:
    return (raw or "").casefold().replace("ё", "е")


def _parse_bing_iusc_items(body: str, max_raw: int = 36) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for m in _BING_IUSC_M_RE.finditer(body):
        raw_json = m.group(1) or m.group(2) or ""
        try:
            meta = json.loads(raw_json)
        except ValueError:
            continue
        raw_url = str(meta.get("murl") or "").replace("\\/", "/").strip()
        if not _is_usable_image_url(raw_url) or raw_url in seen:
            continue
        seen.add(raw_url)
        out.append({
            "title": str(meta.get("t") or "").strip()[:160],
            "image_url": raw_url,
            "source_url": str(meta.get("purl") or "").strip(),
            "width": None,
            "height": None,
        })
        if len(out) >= max_raw:
            break
    if out:
        return out
    for m in _BING_MURL_RE.finditer(body):
        raw_url = m.group(1).replace("\\/", "/").strip()
        if not _is_usable_image_url(raw_url) or raw_url in seen:
            continue
        seen.add(raw_url)
        window = body[max(0, m.start() - 120): min(len(body), m.end() + 240)]
        tm = _BING_T_RE.search(window)
        out.append({
            "title": tm.group(1).strip()[:160] if tm else "",
            "image_url": raw_url,
            "source_url": "",
            "width": None,
            "height": None,
        })
        if len(out) >= max_raw:
            break
    return out


def _search_bing_images(query: str, max_results: int) -> list[dict[str, Any]]:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8",
    }
    url = f"https://www.bing.com/images/search?q={quote_plus(query)}&mkt=ru-RU&setlang=ru&cc=RU&form=HDRSC3"
    with httpx.Client(timeout=20.0, follow_redirects=True, headers=headers) as client:
        r = client.get(url)
        if r.status_code != 200:
            return []
        body = html.unescape(r.text)
    return _parse_bing_iusc_items(body, max_raw=max(max_results * 5, 24))


def _search_yandex_images(query: str, max_results: int) -> list[dict[str, Any]]:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8",
    }
    with httpx.Client(timeout=20.0, follow_redirects=True, headers=headers) as client:
        r = client.get(f"https://yandex.ru/images/search?text={quote_plus(query)}")
        if r.status_code != 200 or "captcha" in r.text.lower():
            return []
        body = html.unescape(r.text)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for m in _YANDEX_ORIG_RE.finditer(body):
        raw_url = m.group(1).replace("\\/", "/").strip()
        if not _is_usable_image_url(raw_url) or raw_url in seen:
            continue
        seen.add(raw_url)
        window = body[max(0, m.start() - 600): min(len(body), m.end() + 600)]
        source_url = ""
        sm = _YANDEX_SNIPPET_URL_RE.search(window)
        if sm:
            cand_src = sm.group(1).replace("\\/", "/").strip()
            if cand_src.startswith(("http://", "https://")):
                source_url = cand_src
        if not source_url:
            for gm in _YANDEX_GENERIC_URL_RE.finditer(window):
                cand_src = gm.group(1).replace("\\/", "/").strip()
                low_src = cand_src.lower()
                if (
                    cand_src != raw_url
                    and cand_src.startswith(("http://", "https://"))
                    and "yandex." not in low_src
                    and not low_src.endswith((".jpg", ".jpeg", ".png", ".webp", ".gif"))
                ):
                    source_url = cand_src
                    break
        out.append({
            "title": "",
            "image_url": raw_url,
            "source_url": source_url,
            "width": None,
            "height": None,
        })
        if len(out) >= max(max_results * 4, 16):
            break
    return out


def _filter_and_rank_images(
    query: str,
    candidates: list[dict[str, Any]],
    max_results: int,
) -> list[dict[str, Any]]:
    q_norm = _norm_search_text(query)
    tokens = [tok for tok in re.findall(r"[a-zа-я0-9]{2,}", q_norm) if tok not in {"для", "фото", "купить", "цена"}]

    expected_terms: tuple[str, ...] = ()
    conflict_terms: tuple[str, ...] = ()
    for q_triggers, exp, conf in _CATEGORY_RULES:
        if any(tr in q_norm for tr in q_triggers):
            expected_terms = exp
            conflict_terms = conf
            break

    scored: list[tuple[int, int, dict[str, Any]]] = []
    seen_base: set[str] = set()
    for idx, item in enumerate(candidates):
        url = str(item.get("image_url") or "").strip()
        if not _is_usable_image_url(url):
            continue
        base_url = url.split("?", 1)[0].lower()
        if base_url in seen_base:
            continue
        seen_base.add(base_url)

        hay = _norm_search_text(f"{item.get('title') or ''} {item.get('source_url') or ''} {url}")
        if conflict_terms:
            has_conflict = any(cf in hay for cf in conflict_terms)
            has_expected = any(ex in hay for ex in expected_terms)
            if has_conflict and not has_expected:
                continue

        score = 0
        for tok in tokens:
            if tok in hay:
                score += 4
        if expected_terms and any(ex in hay for ex in expected_terms):
            score += 6
        if any(dom in url.lower() for dom in _PREFERRED_DOMAINS):
            score += 3
        scored.append((score, -idx, item))

    scored.sort(key=lambda pair: (pair[0], pair[1]), reverse=True)
    return [item for _, _, item in scored[:max_results]]


@mcp.tool()
def eis_overview() -> str:
    """Get EIS HARD-PRO operational overview: 1C sync health, catalog moderation counts, CommerceML exchange state, WB/Ozon summary, and active alerts."""
    success, data = _call_eis("GET", "/overview")
    if not success:
        return fail(str(data))
    return ok(overview=data)


@mcp.tool()
def eis_diagnostics(limit: int = 20) -> str:
    """Diagnose EIS errors and mismatches: quarantined stock snapshots, pending/shortage outbox orders, title/description conflicts, in-stock products missing media, awaiting moderation, failed CommerceML exchanges, and WB/Ozon error buckets."""
    lim = max(1, min(int(limit or 20), 50))
    success, data = _call_eis("GET", "/diagnostics", params={"limit": lim})
    if not success:
        return fail(str(data))
    return ok(diagnostics=data)


@mcp.tool()
def eis_search_products(
    q: str = "",
    state: str = "all",
    in_stock_only: bool = False,
    missing_media: bool = False,
    has_media: bool = False,
    content_conflict: bool = False,
    limit: int = 20,
    offset: int = 0,
) -> str:
    """Search and filter EIS site catalog products by query (name/article/barcode), moderation state (all|draft|adopted|approved|unpublished), stock, media presence, or content conflicts."""
    st = (state or "all").strip().lower()
    if st not in _VALID_STATES:
        return fail(f"invalid state '{state}'; expected one of: {', '.join(sorted(_VALID_STATES))}")
    params = {
        "q": (q or "").strip()[:128],
        "state": st,
        "in_stock_only": str(bool(in_stock_only)).lower(),
        "missing_media": str(bool(missing_media)).lower(),
        "has_media": str(bool(has_media)).lower(),
        "content_conflict": str(bool(content_conflict)).lower(),
        "limit": max(1, min(int(limit or 20), 100)),
        "offset": max(0, int(offset or 0)),
    }
    success, data = _call_eis("GET", "/products", params=params)
    if not success:
        return fail(str(data))
    return ok(result=data)


@mcp.tool()
def eis_get_product(product_id: int) -> str:
    """Get full EIS product card by product_id: 1C fields, site title/description overrides, variants (barcodes, sizes, colors, retail prices, Sevastopol/Simferopol ATP stock), EIS media, MODX site gallery, publication blockers, and content conflict warning."""
    pid = int(product_id)
    if pid <= 0:
        return fail("product_id must be a positive integer")
    success, data = _call_eis("GET", f"/products/{pid}")
    if not success:
        return fail(str(data))
    return ok(product=data)


@mcp.tool()
def eis_exchanges(limit: int = 15) -> str:
    """Inspect 1C CommerceML exchange status, last successful import, staleness, warnings, and missing barcode counts."""
    lim = max(1, min(int(limit or 15), 50))
    success, data = _call_eis("GET", "/exchanges", params={"limit": lim})
    if not success:
        return fail(str(data))
    return ok(exchanges=data)


@mcp.tool()
def eis_pos(action: str = "sales", warehouse: str = "sevastopol", code: str = "", limit: int = 20) -> str:
    """Inspect Blackout POS: action='sales' lists recent POS checks and their 1C sync status; action='lookup' searches barcode/article stock in warehouse ('sevastopol' or 'simferopol' or UUID)."""
    act = (action or "sales").strip().lower()
    if act == "sales":
        lim = max(1, min(int(limit or 20), 100))
        success, data = _call_eis("GET", "/pos/sales", params={"limit": lim})
    elif act == "lookup":
        if not (code or "").strip():
            return fail("code (barcode or article) is required for action='lookup'")
        wh = _resolve_warehouse(warehouse)
        success, data = _call_eis("GET", "/pos/lookup", params={"warehouse_uuid": wh, "code": code.strip()})
    else:
        return fail("action must be 'sales' or 'lookup'")
    if not success:
        return fail(str(data))
    return ok(pos=data)


@mcp.tool()
def eis_marketplaces(
    view: str = "overview",
    q: str = "",
    marketplace: str = "all",
    status_filter: str = "all",
    barcodes: str = "",
    reserved_only: bool = False,
    limit: int = 25,
) -> str:
    """Inspect WB and Ozon marketplace state via mp-bridge: view='overview'|'stocks'|'orders'|'by-barcodes'."""
    vw = (view or "overview").strip().lower()
    if vw not in _VALID_MP_VIEWS:
        return fail(f"invalid view '{view}'; expected overview|stocks|orders|by-barcodes")
    mp = (marketplace or "all").strip().lower()
    if mp not in {"all", "wb", "ozon"}:
        return fail("marketplace must be all|wb|ozon")
    params = {
        "view": vw,
        "q": (q or "").strip()[:128],
        "marketplace": mp,
        "status_filter": (status_filter or "all").strip()[:32],
        "barcodes": (barcodes or "").strip()[:1024],
        "reserved_only": str(bool(reserved_only)).lower(),
        "limit": max(1, min(int(limit or 25), 100)),
    }
    success, data = _call_eis("GET", "/marketplaces", params=params)
    if not success:
        return fail(str(data))
    return ok(marketplaces=data)


@mcp.tool()
def eis_search_images(query: str, max_results: int = 6) -> str:
    """Search Russian and global web images for a product by Russian name, brand, and model. Filters out mismatched categories and stock watermarks. Call at most 1-2 times per product."""
    q = (query or "").strip()
    if not q:
        return fail("query is required")
    lim = max(1, min(int(max_results or 6), 12))
    collected: list[dict[str, Any]] = []
    providers_used: list[str] = []
    errors: list[str] = []
    for name, fn in (
        ("bing_ru", _search_bing_images),
        ("yandex", _search_yandex_images),
        ("duckduckgo", _search_ddg_images),
    ):
        try:
            batch = fn(q, lim)
            if batch:
                providers_used.append(name)
                collected.extend(batch)
                ranked = _filter_and_rank_images(q, collected, lim)
                if len(ranked) >= lim:
                    return ok(
                        query=q,
                        provider="+".join(providers_used),
                        count=len(ranked),
                        images=ranked,
                        note="Show relevant images in Markdown and stop searching.",
                    )
        except Exception as exc:
            errors.append(f"{name}: {type(exc).__name__}")

    ranked = _filter_and_rank_images(q, collected, lim)
    if ranked:
        return ok(
            query=q,
            provider="+".join(providers_used) or "none",
            count=len(ranked),
            images=ranked,
            note="Show relevant images in Markdown and stop searching.",
        )
    return ok(
        query=q,
        provider="none",
        count=0,
        images=[],
        note="No matching product photos found; refine once with brand+model or inform the user"
        + (f" ({'; '.join(errors)})" if errors else ""),
    )


@mcp.tool()
def eis_update_product(
    product_id: int,
    site_title: str | None = None,
    site_description: str | None = None,
) -> str:
    """Update a product's site_title and/or site_description in EIS (requires EIS_ALLOW_WRITE=1). Respects MODX template guards."""
    err = _require_write_gate()
    if err:
        return fail(err)
    pid = int(product_id)
    if pid <= 0:
        return fail("product_id must be a positive integer")
    if site_title is None and site_description is None:
        return fail("provide site_title and/or site_description")
    payload: dict[str, Any] = {}
    if site_title is not None:
        payload["site_title"] = site_title
    if site_description is not None:
        payload["site_description"] = site_description
    success, data = _call_eis("PATCH", f"/products/{pid}/content", payload=payload)
    if not success:
        return fail(str(data))
    return ok(updated=data)


@mcp.tool()
def eis_moderate_product(
    product_id: int,
    action: str,
    modx_parent_id: int | None = None,
) -> str:
    """Change product moderation state in EIS: action='approve' (publish to hard-pro.ru), 'unpublish', or 'draft' (requires EIS_ALLOW_WRITE=1)."""
    err = _require_write_gate()
    if err:
        return fail(err)
    pid = int(product_id)
    if pid <= 0:
        return fail("product_id must be a positive integer")
    act = (action or "").strip().lower()
    if act not in _VALID_MOD_ACTIONS:
        return fail("action must be approve|unpublish|draft")
    payload: dict[str, Any] = {"action": act, "actor": "miyori-agent"}
    if modx_parent_id is not None:
        payload["modx_parent_id"] = int(modx_parent_id)
    success, data = _call_eis("POST", f"/products/{pid}/moderate", payload=payload)
    if not success:
        return fail(str(data))
    return ok(moderated=data)


@mcp.tool()
def eis_manage_media(
    action: str,
    product_id: int | None = None,
    variant_id: int | None = None,
    image_url: str = "",
    media_id: int | None = None,
    site_gallery_url: str = "",
    clear_site_gallery: bool = False,
    filename: str = "",
) -> str:
    """Manage EIS product photos (requires EIS_ALLOW_WRITE=1): action='attach_url' downloads a public image URL into EIS product/variant; action='delete_eis_media' deletes an EIS media asset by media_id; action='remove_site_gallery' removes an old MODX gallery photo."""
    err = _require_write_gate()
    if err:
        return fail(err)
    act = (action or "").strip().lower()
    if act == "attach_url":
        if not product_id or int(product_id) <= 0:
            return fail("product_id is required for attach_url")
        if not (image_url or "").strip():
            return fail("image_url is required for attach_url")
        payload: dict[str, Any] = {"url": image_url.strip()}
        if variant_id is not None:
            payload["variant_id"] = int(variant_id)
        if filename.strip():
            payload["filename"] = filename.strip()[:120]
        success, data = _call_eis("POST", f"/products/{int(product_id)}/media-from-url", payload=payload, timeout=45.0)
    elif act == "delete_eis_media":
        if not media_id or int(media_id) <= 0:
            return fail("media_id is required for delete_eis_media")
        success, data = _call_eis("DELETE", f"/media/{int(media_id)}")
    elif act == "remove_site_gallery":
        if not product_id or int(product_id) <= 0:
            return fail("product_id is required for remove_site_gallery")
        payload = {"clear_all": bool(clear_site_gallery)}
        if site_gallery_url.strip():
            payload["url"] = site_gallery_url.strip()
        success, data = _call_eis("POST", f"/products/{int(product_id)}/site-gallery/remove", payload=payload)
    else:
        return fail("action must be attach_url|delete_eis_media|remove_site_gallery")
    if not success:
        return fail(str(data))
    return ok(media=data)


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
