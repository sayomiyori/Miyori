"""Model switchboard: catalog, GPU pinning, roles, context policy.

Submodules are imported on first use, not here. `models.api` needs FastAPI, while
`models.registry` — the catalog, the process handling, the context policy — is used
by the CLI, the agent tools and the tests, none of which should drag in a web
framework to read a JSON file. Ask for `models.registry` and you get the registry.
"""
from __future__ import annotations

import importlib
from typing import Any

__all__ = ["api", "registry"]


def __getattr__(name: str) -> Any:
    if name in __all__:
        return importlib.import_module(f".{name}", __name__)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(__all__)
