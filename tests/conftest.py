"""Root pytest configuration: isolate tests from live host MIYORI_* environment variables."""
from __future__ import annotations

import os

import pytest


def pytest_configure(config: pytest.Config) -> None:  # noqa: ARG001
    """Strip host MIYORI_* env vars before test collection imports app/store/registry modules."""
    for name in [k for k in os.environ if k.startswith("MIYORI_")]:
        os.environ.pop(name, None)


@pytest.fixture(autouse=True)
def _isolate_live_miyori_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prevent production host miyori.env or sibling test MIYORI_* variables from leaking."""
    for name in [k for k in os.environ if k.startswith("MIYORI_")]:
        monkeypatch.delenv(name, raising=False)
