"""Endpoint contracts: health, metrics, spec, zones, /at, ETags, /ics."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from tests.helpers import participants_param, plan_url


def _unfold(body: str) -> list[str]:
    lines: list[str] = []
    for line in body.split("\r\n"):
        if line.startswith(" ") and lines:
            lines[-1] += line[1:]
        elif line:
            lines.append(line)
    return lines


def test_healthz_is_fast_and_minimal(client: Any) -> None:
    """healthz answers with a tiny body and no timezone work."""
    response = client("GET", "/healthz")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert "version" in payload
    assert response.header("x-content-type-options") == "nosniff"


def test_metrics_render_prometheus_text(client: Any) -> None:
    """Counters appear in Prometheus text format with bounded labels."""
    client("GET", "/healthz")
    client("GET", "/api/v1/plan?p=Berlin,Europe/Berlin,9-17&start=2026-01-05&days=1")
    response = client("GET", "/metrics")
    assert response.status_code == 200
    assert response.header("content-type", ).startswith("text/plain")
    text = response.text
    assert "# TYPE timeslot_requests_total counter" in text
    assert 'route="/healthz"' in text
    assert 'route="/api/v1/plan"' in text
    assert "timeslot_plans_total 1" in text
    assert "timeslot_info{version=" in text


def test_openapi_spec_is_served(client: Any) -> None:
    """The hand-written OpenAPI 3.1 document covers every route."""
    response = client("GET", "/openapi.json")
    assert response.status_code == 200
    spec = response.json()
    assert spec["openapi"] == "3.1.0"
    assert spec["info"]["license"]["identifier"] == "AGPL-3.0-or-later"
    for path in ("/", "/api/v1/plan", "/api/v1/at", "/api/v1/ics", "/api/v1/timezones", "/healthz"):
        assert path in spec["paths"], path


def test_robots_disallows_everything(client: Any) -> None:
    """Nothing here should be indexed."""
    response = client("GET", "/robots.txt")
    assert response.status_code == 200
    assert "User-agent: *" in response.text
    assert "Disallow: /" in response.text


def test_timezone_list_includes_offsets_and_display_names(client: Any) -> None:
    """zoneinfo's list is served with a display name and a live offset."""
    response = client("GET", "/api/v1/timezones")
    assert response.status_code == 200
    payload = response.json()
    assert payload["count"] > 300
    zones = {entry["timezone"]: entry for entry in payload["timezones"]}
    assert zones["Asia/Kathmandu"]["utc_offset"] == "+05:45"
    assert zones["Asia/Kathmandu"]["display_name"] == "Kathmandu (Asia)"
    assert zones["Australia/Eucla"]["utc_offset"] == "+08:45"
    assert zones["Asia/Kolkata"]["utc_offset"] == "+05:30"
    assert zones["Asia/Kolkata"]["utc_offset_seconds"] == 19800
    assert "posix/UTC" not in zones


def test_at_translates_a_fixed_instant_to_the_minute(client: Any) -> None:
    """One instant, four awkward zones, exact local wall clocks."""
    encoded = participants_param(
        [
            ("Berlin", "Europe/Berlin", "9-17"),
            ("Bengaluru", "Asia/Kolkata", "10-19"),
            ("Chatham", "Pacific/Chatham", "9-17"),
            ("Eucla", "Australia/Eucla", "9-17"),
        ]
    )
    response = client("GET", f"/api/v1/at?instant=2026-01-15T12:00:00Z&p={encoded}")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["instant"] == "2026-01-15T12:00:00Z"
    rows = {row["label"]: row for row in payload["participants"]}
    assert rows["Berlin"]["local"] == "2026-01-15T13:00:00+01:00"
    assert rows["Bengaluru"]["local"] == "2026-01-15T17:30:00+05:30"
    assert rows["Chatham"]["local"] == "2026-01-16T01:45:00+13:45"
    assert rows["Eucla"]["local"] == "2026-01-15T20:45:00+08:45"
    assert rows["Chatham"]["weekday"] == "Friday"
    assert rows["Berlin"]["weekday"] == "Thursday"
    assert rows["Eucla"]["utc_offset_seconds"] == 31500
    assert all("T" in row["local"] for row in payload["participants"]), "never naive"


def test_at_requires_an_instant(client: Any) -> None:
    """Missing instant is a 422 that says what to send."""
    response = client("GET", "/api/v1/at?p=Berlin,Europe/Berlin,9-17")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "missing_instant"


def test_at_rejects_garbage_instants(client: Any) -> None:
    """Non-ISO input is a 422, not a 500."""
    response = client("GET", "/api/v1/at?instant=next+tuesday")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_instant"


def test_plan_etag_and_304(client: Any) -> None:
    """The ETag is derived from the canonical query and honours If-None-Match."""
    url = plan_url([("Berlin", "Europe/Berlin", "9-17")], days=2, slot=60, start="2026-01-05")
    first = client("GET", url)
    assert first.status_code == 200
    etag = first.header("etag")
    assert etag is not None and etag.startswith('"')
    cached = client("GET", url, headers={"if-none-match": etag})
    assert cached.status_code == 304
    assert cached.body == b""
    different = plan_url(
        [("Berlin", "Europe/Berlin", "9-17")], days=3, slot=60, start="2026-01-05"
    )
    other = client("GET", different, headers={"if-none-match": etag})
    assert other.status_code == 200
    assert other.header("etag") != etag


def test_request_id_is_echoed_or_replaced(client: Any) -> None:
    """A well-formed client id is reused; a malformed one is replaced."""
    echoed = client("GET", "/healthz", headers={"x-request-id": "abc-123"})
    assert echoed.header("x-request-id") == "abc-123"
    replaced = client("GET", "/healthz", headers={"x-request-id": "bad id!"})
    assert replaced.header("x-request-id") != "bad id!"
    assert len(replaced.header("x-request-id") or "") == 32


def test_unknown_api_route_is_json_404(client: Any) -> None:
    """Unknown API paths use the same error envelope."""
    response = client("GET", "/api/v1/nope")
    assert response.status_code == 404
    payload = response.json()
    assert payload["error"]["code"] == "not_found"
    assert payload["request_id"]


def test_ics_parses_back_with_stdlib(client: Any) -> None:
    """The generated calendar is valid CRLF-folded iCalendar with UTC stamps."""
    encoded = participants_param([("Berlin", "Europe/Berlin", "9-17")])
    response = client(
        "GET",
        f"/api/v1/ics?p={encoded}&start=2026-03-08T07:00:00Z&duration=45&title=Planning%20call",
    )
    assert response.status_code == 200
    assert (response.header("content-type") or "").startswith("text/calendar")
    assert response.text.endswith("\r\n")
    lines = _unfold(response.text)
    assert lines[0] == "BEGIN:VCALENDAR"
    assert lines[-1] == "END:VCALENDAR"
    assert "BEGIN:VEVENT" in lines and "END:VEVENT" in lines
    properties = dict(line.split(":", 1) for line in lines if ":" in line)
    assert properties["VERSION"] == "2.0"
    start = datetime.strptime(properties["DTSTART"], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    end = datetime.strptime(properties["DTEND"], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    assert start == datetime(2026, 3, 8, 7, 0, tzinfo=UTC)
    assert end == datetime(2026, 3, 8, 7, 45, tzinfo=UTC)
    assert properties["SUMMARY"] == "Planning call"
    assert properties["UID"].endswith("@timeslot.invalid")


def test_ics_requires_start(client: Any) -> None:
    """No start means no calendar file, and a readable 422."""
    response = client("GET", "/api/v1/ics?title=No%20start")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "missing_start"


def test_post_plan_rejects_bad_shapes(client: Any) -> None:
    """Malformed JSON bodies are 422s with a machine code."""
    not_object = client("POST", "/api/v1/plan", json_body=[1, 2, 3])
    assert not_object.status_code == 422
    assert not_object.json()["error"]["code"] == "invalid_json"

    bad_participants = client("POST", "/api/v1/plan", json_body={"participants": "nope"})
    assert bad_participants.status_code == 422
    assert bad_participants.json()["error"]["code"] == "invalid_participants"

    unknown_zone = client(
        "POST", "/api/v1/plan", json_body={"participants": [{"timezone": "Nowhere/Special"}]}
    )
    assert unknown_zone.status_code == 422
    assert unknown_zone.json()["error"]["code"] == "unknown_timezone"


def test_post_plan_rejects_oversized_body(client: Any) -> None:
    """A body past the cap is refused before JSON parsing."""
    response = client(
        "POST",
        "/api/v1/plan",
        raw_body=b"x" * 70000,
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "body_too_large"


def test_naive_wall_clock_is_interpreted_and_flagged(client: Any) -> None:
    """A wall clock without an offset is read in the view zone, and labelled."""
    response = client("GET", "/api/v1/at?instant=2026-01-15T09:00:00&tz=Europe/Berlin")
    assert response.status_code == 200
    payload = response.json()
    assert payload["instant_source"] == "wall-clock"
    assert payload["instant"] == "2026-01-15T08:00:00Z"
    assert payload["instant_wall_status"] == "exists"


def test_quote_via_ics_link_matches_plan(client: Any) -> None:
    """The .ics link embedded in the grid produces a matching event."""
    encoded = participants_param([("Berlin", "Europe/Berlin", "9-17")])
    response = client(
        "GET",
        f"/api/v1/ics?p={encoded}&start={quote('2026-06-01T08:00:00Z', safe='')}&duration=30",
    )
    assert response.status_code == 200
    assert "DTSTART:20260601T080000Z" in response.text
