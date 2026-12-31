"""Suite-wide test hygiene: no real sleeps between mocked transfers."""

from __future__ import annotations

import time

import pytest


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    """Keep download pacing tests fast unless they inject their own clock/sleep."""
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)
    yield
