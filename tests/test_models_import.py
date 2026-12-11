"""Import surface of the models package.

The switchboard's catalog code must not need a web framework: the CLI, the agent
tools and these tests read the catalog without an HTTP server running. `models.api`
still needs FastAPI, and asking for it loads it.
"""
from __future__ import annotations

import subprocess
import sys

from models import registry

PROBE = (
    "import sys, models.registry; "
    "print('fastapi' in sys.modules)"
)


def test_registry_is_reachable_without_a_web_framework() -> None:
    out = subprocess.run(
        [sys.executable, "-c", PROBE],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    assert out == "False", f"importing models.registry pulled in fastapi: {out}"


def test_registry_attribute_is_the_module() -> None:
    assert registry.__name__ == "models.registry"
    assert callable(registry.catalog)


def test_unknown_attribute_raises_like_a_normal_module() -> None:
    import models

    try:
        models.does_not_exist  # noqa: B018 - the access is the test
    except AttributeError as exc:
        assert "does_not_exist" in str(exc)
    else:  # pragma: no cover - a silent attribute is the defect
        raise AssertionError("models exposed a name it does not define")
