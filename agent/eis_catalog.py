"""Dedicated read-only EIS turns. The model never gets a tool belt or an EIS credential."""
from __future__ import annotations

import asyncio
from datetime import datetime
import json
import os
import re
import time
from urllib.parse import urlencode, urlsplit

import httpx

from . import mcp, observability, security, store, tools
from .catalog_filters import Filters, ModelUnavailable, conflicts, invalid_bounds, model_filters, resolve, rules

CITIES = {"simferopol": "Симферополь", "sevastopol": "Севастополь"}
REASONS = {
    "out_of_stock": "Нет свободного остатка",
    "reserved": "Весь остаток в резерве",
    "unlinked": "Нет связи варианта с учётной системой",
    "stale": "Данные об остатках устарели",
    "no_photo": "Не хватает фото",
    "mismatch": "Данные витрины расходятся с ЕИС",
    "ok": "Ограничений нет",
}
PRIVATE = re.compile(r"закупоч|марж|неопублик|внутренн|себестоим|черновик|\bdraft\b", re.I)
WRITE = re.compile(r"отложи|брон|зарезерв|удал|измени|опублику|исправ|оформи|обнови|добавь|запиши", re.I)


def enabled() -> bool:
    # Even an empty or malformed binding must not open the general tool loop.
    return "MIYORI_EIS_READER_TOKENS" in os.environ


def reader_token(owner: str) -> str:
    try:
        bindings = json.loads(os.environ.get("MIYORI_EIS_READER_TOKENS", ""))
    except ValueError:
        return ""
    token = bindings.get(owner) if owner and isinstance(bindings, dict) else None
    if not isinstance(token, str) or not re.fullmatch(r"[!-~]{1,2048}", token):
        return ""
    # A shared grant cannot identify the employee who requested the card.
    return token if list(bindings.values()).count(token) == 1 else ""


def catalog_url() -> str:
    value = os.environ.get("MIYORI_EIS_CATALOG_URL", "").strip()
    try:
        url = urlsplit(value)
        if (url.scheme == "https" or (url.scheme == "http" and security._is_loopback_host(url.hostname))) and (
            url.hostname and not url.username and not url.password and not url.query and not url.fragment
            and url.path == "/catalog/site" and "\\" not in value
        ):
            return value
    except ValueError:
        pass
    return ""


async def probe(base: str, path: str, token: str = "") -> dict | None:
    if not security.is_local_url(base):
        return None
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        async with httpx.AsyncClient(timeout=2.0, trust_env=False, follow_redirects=False) as client:
            response = await asyncio.wait_for(client.get(base.rstrip("/") + path, headers=headers), 2)
            data = response.json() if response.status_code == 200 else {}
        return data if isinstance(data, dict) else {}
    except (httpx.HTTPError, ValueError, TimeoutError):
        return {}


async def model_ready(model: str) -> bool | None:
    from . import core

    try:
        name = model.strip() or core.default_model()
        if name.startswith("api:"):
            return None
        base, alias, token, _, _ = core.endpoint_info(name)
    except RuntimeError:
        return False
    data = await probe(base, "/v1/models", token)
    if data is None:
        return None
    # A different profile can be serving on the same port after a switch.
    rows = data.get("data")
    return isinstance(rows, list) and any(isinstance(row, dict) and row.get("id") == alias for row in rows)


def _result(action: str, text: str, **fields) -> dict:
    return {"action": action, "text": text, **fields}


def _unknown() -> dict:
    return _result("availability_unknown", "Не удалось подтвердить наличие в ЕИС. Уточните у менеджера.",
                   offer_handoff=True)


def _checked(row: dict, filters: Filters, data: dict) -> dict:
    check = data.get("check")
    if (not isinstance(check, dict) or check.get("city") != filters.city
            or any(check.get(k) != row[k] for k in ("product_id", "variant_id", "size_oz", "model"))
            or check.get("reason") not in REASONS or not catalog_url()):
        return _unknown()
    when = datetime.fromisoformat(check["checked_at"])
    source = check["source_id"]
    if when.tzinfo is None or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_#.-]{0,95}", source):
        return _unknown()
    check = {k: check[k] for k in ("product_id", "variant_id", "model", "size_oz", "city",
                                   "checked_at", "source_id", "reason", "available")}
    query = urlencode({"product_id": row["product_id"], "variant": row["variant_id"],
                       "city": filters.city, "source": source})
    state = {True: "В наличии", False: "Недоступно", None: "Наличие неизвестно"}[check["available"]]
    label = f"{row['model']} · {row['size_oz']} oz ({row['variant_id']})"
    text = (f"**{label}** · {CITIES[filters.city]}\n\n{state}. {REASONS[check['reason']]}.\n\n"
            f"Проверено {when:%d.%m.%Y %H:%M:%S %z} · [Источник ЕИС {source}]({catalog_url()}?{query})")
    return _result("check", text, check=check)


async def _read(name: str, args: dict, token: str, cancel: asyncio.Event) -> dict:
    if cancel.is_set():
        raise asyncio.CancelledError
    scope = mcp.eis_reader.set(token)
    try:
        raw = await asyncio.to_thread(tools.call, "mcp__eis__" + name, args)
    finally:
        mcp.eis_reader.reset(scope)
    if cancel.is_set():
        raise asyncio.CancelledError
    if not raw.get("ok"):
        return {}
    return json.loads(raw["content"])


async def search(filters: Filters, check: bool, read) -> dict:
    """The same authorized query is used for both extraction methods."""
    if (check and not filters.oz) or (filters.usage and not filters.oz):
        return _result("clarify_size", "Какой размер перчаток проверить? Укажите вес в унциях, например 16 oz.")
    args = {"city": filters.city, "q": filters.model or "", "size_oz": filters.oz,
            "max_rub": filters.max_rub, "for_check": check}
    data = await read("eis_search_products", args)
    rows = data.get("items")
    if not isinstance(rows, list):
        return _unknown()
    for row in rows:
        if ((filters.oz and row["size_oz"] != filters.oz)
                or (filters.model and row["model"].casefold() != filters.model.casefold())
                or (filters.max_rub and row["price"] > filters.max_rub)):
            return _unknown()
    if not rows:
        return _result("no_match", "В выбранном городе по этим условиям совпадений нет.")
    if check:
        if len(rows) != 1:
            return _result("clarify_model", "Нашлось несколько вариантов. Какую модель проверить?")
        row = rows[0]
        card = await read("eis_get_product", {"product_id": row["product_id"],
                                              "variant_id": row["variant_id"], "city": filters.city})
        return _checked(row, filters, card)
    lines = [f"- {r['model']} · {r['size_oz']} oz ({r['variant_id']}) — {r['price']} ₽" for r in rows]
    return _result("search", "В наличии · " + CITIES[filters.city] + "\n\n" + "\n".join(lines),
                   sku_set=[r["variant_id"] for r in rows],
                   choices=[{"model": r["model"], "oz": r["size_oz"]} for r in rows])


async def answer(text: str, previous: dict, extract, read) -> dict:
    if PRIVATE.search(text):
        return _result("decline_private_data", "Закрытые данные недоступны.")
    if WRITE.search(text):
        return _result("offer_handoff", "Чат работает только на чтение. Для изменений обратитесь к менеджеру.",
                       reservation_created=False)
    check = bool(re.search(r"\b(?:почему|причин\w*|проверь|что мешает)\b", text, re.I)
                 or previous.get("action") in ("clarify_size", "clarify_model", "clarify_filters", "fallback_filters")
                 and previous.get("for_check"))
    pending = set(previous.get("pending_filters", []))
    ambiguous_size = re.search(r"\b\d+\s*(?:oz|унци\w*)?\s*(?:или|/)\s*\d+\s*(?:oz|унци\w*)\b", text, re.I)
    try:
        change = await extract(text)
    except ModelUnavailable:
        literal = rules(text)
        filters = resolve(literal, previous.get("filters", {}), text, check=check)
        pending.difference_update(literal.model_dump(exclude_none=True))
        pending.update(invalid_bounds(text))
        if ambiguous_size:
            pending.add("oz")
        return _result("fallback_filters", "Модель недоступна. Показываю условия по правилам. "
                       "Наличие не проверено. Откройте каталог или повторите запрос.",
                       filters=filters.model_dump(exclude_none=True, exclude=pending), extractor="rules",
                       for_check=check, pending_filters=sorted(pending))
    parsed = change.model_dump(exclude_none=True)
    bad_bounds = invalid_bounds(text)
    rejected = set(bad_bounds) | set(conflicts(text, change))
    if ambiguous_size:
        rejected.discard("oz")
        pending.discard("oz")
    pending -= parsed.keys() - rejected
    if rejected or pending:
        # Only user-stated constraints require correction. An invented model
        # field must neither overwrite a valid filter nor become mandatory.
        pending.update(bad_bounds)
        pending.update(rejected.intersection(rules(text).model_dump(exclude_none=True)))
        if ambiguous_size:
            pending.add("oz")
        accepted = Filters.model_validate(change.model_dump(exclude=rejected | pending))
        filters = resolve(accepted, previous.get("filters", {}), text, check=check)
        labels = {"model": "модель", "city": "город", "max_rub": "бюджет", "oz": "размер в oz",
                  "weight_kg": "вес в кг", "usage": "назначение"}
        fields = ", ".join(labels[key] for key in sorted(pending or rejected))
        return _result("clarify_filters", f"Для поиска уточните {fields}.",
                       filters=filters.model_dump(exclude_none=True, exclude=pending), parsed=parsed,
                       conflicts=sorted(rejected | pending), pending_filters=sorted(pending), for_check=check)
    if ambiguous_size:
        return _result("clarify_size", "Укажите один размер перчаток для проверки.",
                       filters=resolve(change, previous.get("filters", {}), text, check=check).model_dump(
                           exclude_none=True, exclude={"oz"}), for_check=check)
    ordinal = re.search(r"\b(перв|втор)\w*", text, re.I)
    if ordinal and not change.model:
        choices = previous.get("choices", [])
        index = int(ordinal[1].lower() == "втор")
        raw_choice = choices[index] if index < len(choices) and isinstance(choices[index], dict) else {}
        choice_fields: dict[str, object] = {}
        c_model = str(raw_choice.get("model") or "").strip()
        if c_model and len(c_model) <= 200 and not any(ord(ch) < 32 or ord(ch) == 127 for ch in c_model):
            choice_fields["model"] = c_model
        c_oz = raw_choice.get("oz")
        if isinstance(c_oz, int) and not isinstance(c_oz, bool) and 1 <= c_oz <= 100:
            choice_fields["oz"] = c_oz
        if "model" not in choice_fields:
            filters = resolve(change, previous.get("filters", {}), text, check=check)
            exclude = {"model"} if change.oz else {"model", "oz"}
            return _result("clarify_model", "Уточните, какую модель вы имеете в виду.",
                           filters=filters.model_dump(exclude_none=True, exclude=exclude),
                           pending_filters=["model"], for_check=check)
        change = Filters.model_validate({**choice_fields, **parsed})
    filters = resolve(change, previous.get("filters", {}), text, check=check)
    if re.search(r"где магазин|адрес|контакт", text, re.I):
        result = _result("contacts", f"Контакты магазина · {CITIES[filters.city]}")
    elif re.search(r"тот же размер", text, re.I) and not filters.oz:
        result = _result("clarify_size", "Какой размер перчаток проверить?")
    else:
        try:
            result = await search(filters, check, read)
        except PermissionError:
            return _result("decline_private_data", "Карточка недоступна для вашей учётной записи.")
        except (ValueError, KeyError, TypeError, AttributeError):
            result = _unknown()
    return {**result, "filters": filters.model_dump(exclude_none=True), "parsed": parsed, "for_check": check}


async def run(session_id, text, emit, *, owner, model, tid, cancel, ephemeral, metrics, disabled):
    from . import core

    token = reader_token(owner)
    if not token or (not ephemeral and not store.get_session(session_id, owner=owner)):
        await emit({"type": "error", "text": "Нет доступа к каталогу."})
        return "failed", "access_denied"
    if not catalog_url():
        await emit({"type": "error", "text": "Адрес каталога ЕИС не настроен."})
        return "failed", "catalog_not_configured"
    method = os.environ.get("MIYORI_EIS_EXTRACTOR", "rules")
    if method not in {"rules", "model"}:
        await emit({"type": "error", "text": "Способ разбора условий не настроен."})
        return "failed", "invalid_extractor"
    if not text.strip() or len(text) > 2000:
        await emit({"type": "error", "text": "Для проверки товара введите от 1 до 2000 символов."})
        return "failed", "invalid_query"
    previous = {} if ephemeral else store.last_catalog_reply(session_id, owner)
    if not ephemeral:
        store.append(session_id, "user", text, {"eis_turn_id": tid})
        store.touch(session_id, "Каталог ЕИС")
    stages = metrics["stages"] = []

    async def stage(name, tool=""):
        if cancel.is_set():
            raise asyncio.CancelledError
        if tid in core._active_turns:
            core._active_turns[tid]["catalog_stage"] = name
        await emit({"type": "stage", "stage": name, "tool": tool})
        return time.perf_counter()

    def finish(name, start, tool=""):
        stages.append({"stage": name, "tool": tool, "ms": round((time.perf_counter() - start) * 1000, 2)})

    async def extract(query):
        # Both modes must stop at filters when the employee service is offline.
        # Model extraction checks availability through its own inference request.
        if method == "rules":
            start = await stage("status")
            try:
                if not await model_ready(model):
                    raise ModelUnavailable
            finally:
                finish("status", start)
        start = await stage(method)
        try:
            if method == "model":
                return await model_filters(query, model, cancel)
            return rules(query)
        finally:
            finish(method, start)

    async def read(name, args):
        if "mcp__eis__" + name in disabled or reader_token(owner) != token:
            raise PermissionError
        start = await stage("tool", name)
        try:
            await core.init_mcp()
            await stage("eis", name)
            data = await _read(name, args, token, cancel)
        finally:
            finish("tool", start, name)
        # Nested EIS time is part of the tool duration, never add them together.
        if "eis_ms" in data:
            stages.append({"stage": "eis", "tool": name, "ms": data["eis_ms"]})
        if data.get("error") == "access_denied":
            raise PermissionError
        return data if data.get("ok") is True else {}

    try:
        result = await answer(text, previous, extract, read)
    except ValueError as exc:
        message = {"local_model_required": "Для разбора условий выберите локальную модель.",
                   "context_exceeds_model_limit": "Запрос не помещается в контекст модели."}
        await emit({"type": "error", "text": message.get(str(exc), "Не удалось разобрать условия. Уточните запрос.")})
        return "failed", "invalid_filters"
    start = await stage("render")
    content = result.pop("text")
    result.setdefault("extractor", method)
    result["trace_id"] = observability.current_trace_id()
    if cancel.is_set() or reader_token(owner) != token:
        raise asyncio.CancelledError
    if not ephemeral:
        store.append(session_id, "assistant", content, {"eis_turn_id": tid, "catalog": result})
        # A disconnect after the durable append must not turn a saved answer
        # into a cancelled turn while the last SSE frames are in flight.
        if tid in core._active_turns:
            core._active_turns[tid]["eis_reply_saved"] = True
    finish("render", start)
    await emit({"type": "catalog", "catalog": result})
    await emit({"type": "assistant", "text": content})
    await emit({"type": "done", "text": content, "turn_id": tid, "model": model,
                "wall_s": round(time.perf_counter() - metrics["started_perf"], 3)})
    return "completed", ""
