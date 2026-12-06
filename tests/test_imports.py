"""Import hygiene: the health probe must not depend on anything heavy."""

from __future__ import annotations

import sys
import time
from typing import Any


def _explode() -> frozenset[str]:
    raise AssertionError("the timezone database must not be read to answer /healthz")


def test_healthz_never_reads_the_timezone_database(client: Any, monkeypatch: Any) -> None:
    """Liveness stays fast even if the zone database were unavailable."""
    import timeslot.timeutil as timeutil

    monkeypatch.setattr(timeutil, "available_timezones", _explode)
    monkeypatch.setattr(timeutil, "_zone_name_set", lambda: frozenset())
    started = time.perf_counter()
    response = client("GET", "/healthz")
    elapsed = time.perf_counter() - started
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert elapsed < 0.5, f"healthz took {elapsed:.3f}s"


def test_no_third_party_http_or_database_clients_are_loaded() -> None:
    """The service never pulls in an HTTP client, an ORM or a DB driver."""
    forbidden = {
        "httpx",
        "requests",
        "urllib3",
        "aiohttp",
        "psycopg2",
        "pymongo",
        "redis",
        "sqlite3",
        "jinja2",
    }
    assert forbidden.isdisjoint(sys.modules)


def test_healthz_is_exempt_from_rate_limiting(client: Any) -> None:
    """Exhausting the bucket does not make the probe fail."""
    for _ in range(35):
        client("GET", "/robots.txt")
    assert client("GET", "/robots.txt").status_code == 429
    assert client("GET", "/healthz").status_code == 200
