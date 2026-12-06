"""Shared fixtures: a live ASGI client and clean process state per test."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import pytest

from app import LIMITER, METRICS
from app import app as asgi_app
from tests.asgi_client import TestResponse, call


@pytest.fixture(autouse=True)
def clean_runtime_state() -> Iterator[None]:
    """Reset the in-memory limiter and metrics so tests never interfere."""
    LIMITER.reset()
    METRICS.reset()
    yield
    LIMITER.reset()
    METRICS.reset()


@pytest.fixture
def client() -> Callable[..., TestResponse]:
    """A callable that drives the real ASGI app."""

    def _call(method: str, target: str, **kwargs: Any) -> TestResponse:
        return call(asgi_app, method, target, **kwargs)

    return _call
