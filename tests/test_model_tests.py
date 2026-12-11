from hub import model_tests


def test_math_check():
    assert model_tests.check_math("391", [])[0] is True
    assert model_tests.check_math("392", [])[0] is False


def test_json_check_normalises_city():
    assert model_tests.check_json('{"city": "Berlin", "population_million": 3.7}', [])[0] is True
    assert model_tests.check_json('{"city": "Paris", "population_million": 3.7}', [])[0] is False
    assert model_tests.check_json("not json", [])[0] is False


def test_code_check_requires_function():
    good, _ = model_tests.check_code("```python\ndef add(a, b):\n    return a + b\n```", [])
    bad, detail = model_tests.check_code("```python\ndef sub(a, b):\n    return a - b\n```", [])
    assert good is True
    assert bad is False
    assert "def add" in detail


def test_tool_check_matches_call_arguments():
    calls = [{"name": "get_weather", "arguments": '{"city": "Kazan"}'}]
    assert model_tests.check_tool("", calls)[0] is True
    assert model_tests.check_tool("", [{"name": "get_weather", "arguments": "{}"}])[0] is False


def test_lines_check_counts_non_empty_lines():
    assert model_tests.check_lines("a\n\nb\nc\n", [])[0] is True
    assert model_tests.check_lines("a\nb\n", [])[0] is False


def test_catalog_marks_heavy_tests_and_skips_them_by_default():
    catalog = model_tests.catalog()
    heavy = [t["id"] for t in catalog if t["heavy"]]
    assert "ctx" in heavy
    assert "smoke" not in heavy
    ids = [t["id"] for t in catalog]
    assert len(ids) == len(set(ids))


def test_ctx_messages_hide_the_needle():
    messages = model_tests._ctx_messages(words=50)
    body = messages[-1]["content"]
    assert "ORCHID-7731" in body
    assert len(body.split()) > 50
