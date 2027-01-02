"""Literal constraints, conversation state and isolation of the model round."""
import asyncio

import pytest

from agent import catalog_filters as cf, core, eis_catalog


@pytest.mark.parametrize("text,expected", [
    ("Перчатки до 10 000 рублей", {"max_rub": 10000}),
    ("Перчатки 14 oz, вешу 75 кг, до 9000 руб.", {"weight_kg": 75, "oz": 14, "max_rub": 9000}),
    ("Перчатки для мешка, 75 кг", {"usage": "bag", "weight_kg": 75}),
    ("Перчатки до 10 000 ₽ для спортсмена до 75 кг", {"max_rub": 10000, "weight_kg": 75}),
    ("Спортсмену до 120kg", {"weight_kg": 120}),
    ("Размер до 16 OZ", {"oz": 16}),
    ("До 16 унций, до 75 кг и до 9500", {"oz": 16, "weight_kg": 75, "max_rub": 9500}),
    ("Сравни перчатки BGV1 и BGVL-3, покажи вторые", {"model": "BGVL-3"}),
    ("В Севастополе есть 16 унций до 10\u202f000 ₽?", {"city": "sevastopol", "oz": 16, "max_rub": 10000}),
    ("Challenger 3.0 не дороже 11\u00a0500", {"model": "Challenger 3.0", "max_rub": 11500}),
])
def test_explicit_values_have_distinct_units(text, expected):
    assert cf.rules(text).model_dump(exclude_none=True) == expected


def answer(query, previous=None, predicted=None):
    async def extract(text):
        return cf.rules(text) if predicted is None else cf.Filters(**predicted)

    calls = []

    async def read(tool, params):
        calls.append((tool, params))
        return {"items": []}

    return asyncio.run(eis_catalog.answer(query, previous or {}, extract, read)), calls


def test_city_change_and_product_reference_use_one_query_for_both_extractors():
    old, _ = answer("Покажи BGV1 14 oz в Симферополе до 10000")
    second, first_calls = answer("Теперь BGVL-3, тот же размер", old)
    _, model_calls = answer("Теперь BGVL-3, тот же размер", old, {"model": "BGVL-3"})
    assert first_calls == model_calls == [
        ("eis_search_products", {"city": "simferopol", "q": "BGVL-3", "size_oz": 14,
                                 "max_rub": 10000, "for_check": False})]
    moved, _ = answer("А теперь в Севастополе", second)
    assert moved["filters"] == {"city": "sevastopol", "oz": 14, "model": "BGVL-3", "max_rub": 10000}
    assert answer("Лучше 16 oz", moved)[0]["filters"]["max_rub"] == 10000


def test_non_price_bounds_do_not_become_a_catalog_budget(monkeypatch):
    text = "Перчатки до 10 000 ₽ для спортсмена до 75 кг"
    _, calls = answer(text)
    assert calls[0][1]["max_rub"] == 10000
    _, model_calls = answer(text, predicted={"weight_kg": 75, "max_rub": 10000})
    assert calls == model_calls
    assert cf.invalid_bounds("до 0 кг") == ["weight_kg"]
    assert cf.invalid_bounds("до 0 oz") == ["oz"]
    assert cf.invalid_bounds("до 0 ₽, до 75 кг") == ["max_rub"]
    monkeypatch.setattr(core, "endpoint_info", lambda name: ("http://127.0.0.1:8003", name, "", "local", 4096))

    async def extract(*args, **kwargs):
        schema = core._TURN_OPTS.get()["response_format"]["json_schema"]["schema"]
        assert schema["properties"]["max_rub"]["enum"] == [None]
        return '{"weight_kg":75}', "", [], {}

    monkeypatch.setattr(core, "_chat_stream", extract)
    assert asyncio.run(cf.model_filters("до 75 кг", "brain", asyncio.Event())).max_rub is None


def test_ordinal_is_resolved_from_display_order_then_rechecked():
    old = {"choices": [{"model": "BGV1", "oz": 14}, {"model": "BGVL-3", "oz": 16}]}
    selected, calls = answer("Покажи вторые", old)
    assert selected["filters"]["model"] == "BGVL-3"
    assert len(calls) == 1 and calls[0][1]["size_oz"] == 16
    assert answer("Покажи вторые")[0]["action"] == "clarify_model"
    assert answer("Тот же размер")[0]["action"] == "clarify_size"
    result, calls = answer("Проверь BGV1 14 или 16 oz")
    assert result["action"] == "clarify_size" and "oz" not in result["filters"] and not calls


def test_conflicting_model_values_never_advance_the_search():
    first, _ = answer("Проверь AA-1 в Севастополе до 9000 ₽")
    confused, calls = answer("16 oz", first, predicted={"oz": 12, "city": "simferopol", "max_rub": 50000})
    assert not calls and confused["action"] == "clarify_filters"
    assert confused["filters"] == first["filters"]
    _, calls = answer("16 oz", confused)
    assert calls == [("eis_search_products", {"q": "AA-1", "city": "sevastopol", "size_oz": 16,
                                              "max_rub": 9000, "for_check": True})]


def test_missing_budget_requires_correction_before_another_search():
    invalid, calls = answer("Проверь AA-1 до 9000 ₽", predicted={"model": "AA-1"})
    assert not calls and invalid["conflicts"] == ["max_rub"]
    pending, calls = answer("16 oz", invalid)
    assert not calls and pending["action"] == "clarify_filters"
    _, calls = answer("до 9000 ₽", pending)
    assert calls[0][1] == {"q": "AA-1", "city": "simferopol", "size_oz": 16,
                           "max_rub": 9000, "for_check": True}


def test_missing_size_and_check_intent_survive_offline_followup():
    async def unavailable(text):
        raise cf.ModelUnavailable

    pending, _ = answer("Проверь AA-1 в Севастополе до 9000 ₽")
    invalid, _ = answer("120 oz", pending)
    offline = asyncio.run(eis_catalog.answer("Повтори", invalid, unavailable, None))
    assert offline["action"] == "fallback_filters"
    _, calls = answer("16 oz", offline)
    assert calls[0][1]["for_check"] is True
    assert calls[0][1]["city"] == "sevastopol"


def test_offline_alternatives_do_not_choose_a_size_on_retry():
    async def unavailable(text):
        raise cf.ModelUnavailable

    pending, _ = answer("Проверь AA-1 в Севастополе до 9000 ₽")
    invalid, _ = answer("120 oz", pending)
    offline = asyncio.run(eis_catalog.answer("14 или 16 oz", invalid, unavailable, None))
    retry, calls = answer("Повтори", offline)
    assert not calls and "oz" not in retry["filters"]
    _, calls = answer("14 oz", retry)
    assert calls[0][1]["size_oz"] == 14 and calls[0][1]["for_check"]


def test_unknown_ordinal_keeps_valid_filters_until_model_is_named():
    pending, calls = answer("Проверь вторые в Севастополе до 9000 ₽")
    assert pending["action"] == "clarify_model" and not calls
    still_pending, calls = answer("16 oz", pending)
    assert not calls
    _, calls = answer("AA-1", still_pending)
    assert calls[0][1] == {"q": "AA-1", "city": "sevastopol", "max_rub": 9000,
                           "size_oz": 16, "for_check": True}


def test_model_round_is_local_and_receives_no_history_tools_or_answers(monkeypatch):
    monkeypatch.setattr(core, "endpoint_info", lambda name: ("http://127.0.0.1:8003", name, "", "local", 4096))
    before = core._TURN_OPTS.get()

    async def extract(messages, tools, *args, **kwargs):
        assert not tools and len(messages) == 2
        assert messages[1] == {"role": "user", "content": "Перчатки 16 oz до 8 899 ₽"}
        assert "BGV1" not in str(messages) and "DRAFT" not in str(messages)
        assert not kwargs["thinking"] and kwargs["max_tokens"] <= 256
        schema = core._TURN_OPTS.get()["response_format"]["json_schema"]["schema"]
        assert schema["additionalProperties"] is False
        assert schema["properties"]["model"]["enum"] == [None]
        assert schema["properties"]["max_rub"]["enum"] == [16, 8899]
        return '{"oz":16,"max_rub":8899}', "", [], {}

    monkeypatch.setattr(core, "_chat_stream", extract)
    value = asyncio.run(cf.model_filters("Перчатки 16 oz до 8 899 ₽", "brain", asyncio.Event()))
    assert value == cf.Filters(oz=16, max_rub=8899)
    assert core._TURN_OPTS.get() is before


@pytest.mark.parametrize("response,calls", [
    ('{"oz":"16"}', []), ('{"oz":16,"available":true}', []),
    ('{"tenant_id":2}', []), ('{"oz":16}', [{"name": "eis_update_product"}]),
])
def test_invalid_model_output_never_becomes_tool_arguments(monkeypatch, response, calls):
    monkeypatch.setattr(core, "endpoint_info", lambda name: ("http://127.0.0.1", name, "", "local", 4096))

    async def extract(*args, **kwargs):
        return response, "", calls, {}

    monkeypatch.setattr(core, "_chat_stream", extract)
    with pytest.raises(ValueError):
        asyncio.run(cf.model_filters("16 oz", "brain", asyncio.Event()))


def test_external_engine_and_context_overflow_rejected_without_inference(monkeypatch):
    async def unexpected(*args, **kwargs):
        pytest.fail("No network calls for external models or context overflow")

    monkeypatch.setattr(core, "_chat_stream", unexpected)
    monkeypatch.setattr(core, "endpoint_info", lambda name: ("https://example.test", name, "", "local", None))
    for model in ("api:remote/engine", "remote"):
        with pytest.raises(ValueError, match="local_model_required"):
            asyncio.run(cf.model_filters("16 oz", model, asyncio.Event()))
    monkeypatch.setattr(core, "endpoint_info", lambda name: ("http://127.0.0.1", name, "", "local", 64))
    with pytest.raises(ValueError, match="context_exceeds_model_limit"):
        asyncio.run(cf.model_filters("16 oz", "tiny", asyncio.Event()))
