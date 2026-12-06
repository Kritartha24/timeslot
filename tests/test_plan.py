"""Grid construction, working-hours boundaries and ranking stability."""

from __future__ import annotations

from typing import Any

from tests.helpers import plan_url, slots_by_minute

MONDAY = "2026-01-05"


def test_working_hours_are_inclusive_start_exclusive_end(client: Any) -> None:
    """09:00 counts as working time; 17:00 does not."""
    response = client(
        "GET", plan_url([("UTC shift", "UTC", "9-17")], days=1, slot=30, start=MONDAY)
    )
    assert response.status_code == 200, response.text
    by_minute = slots_by_minute(response.json())

    assert by_minute[510]["in_hours_count"] == 0  # 08:30 out
    assert by_minute[540]["in_hours_count"] == 1  # 09:00 in (inclusive start)
    assert by_minute[960]["in_hours_count"] == 1  # 16:00 in
    assert by_minute[990]["in_hours_count"] == 1  # 16:30 in, slot ends at 17:00
    assert by_minute[1020]["in_hours_count"] == 0  # 17:00 out (exclusive end)
    assert by_minute[0]["in_hours_count"] == 0


def test_working_hours_with_minutes(client: Any) -> None:
    """Minute-level working hours and non-hour zones stay aligned."""
    response = client(
        "GET",
        plan_url([("Kathmandu", "Asia/Kathmandu", "9:15-17:45")], days=1, slot=15, start=MONDAY),
    )
    assert response.status_code == 200, response.text
    by_minute = slots_by_minute(response.json())
    # Kathmandu is +05:45, so 09:15 local is 03:30 UTC.
    assert by_minute[195]["in_hours_count"] == 0  # 03:15Z = 09:00 local, before 09:15
    assert by_minute[210]["in_hours_count"] == 1  # 03:30Z = 09:15 local
    assert by_minute[705]["in_hours_count"] == 1  # 11:45Z = 17:30 local
    assert by_minute[720]["in_hours_count"] == 0  # 12:00Z = 17:45 local (exclusive end)


def test_ranking_is_deterministic_across_repeated_requests(client: Any) -> None:
    """Ten identical requests produce byte-identical rankings."""
    url = plan_url(
        [
            ("Berlin", "Europe/Berlin", "9-17"),
            ("New York", "America/New_York", "9-17"),
            ("Kolkata", "Asia/Kolkata", "10-19"),
        ],
        days=3,
        slot=30,
        start=MONDAY,
    )
    runs = [client("GET", url).json() for _ in range(10)]
    first = runs[0]
    assert all(run["best"] == first["best"] for run in runs)
    assert all(run["slots"] == first["slots"] for run in runs)


def test_ranking_matches_the_documented_sort(client: Any) -> None:
    """The published ranking key is exactly what the API returns."""
    url = plan_url(
        [
            ("Berlin", "Europe/Berlin", "9-17"),
            ("Kathmandu", "Asia/Kathmandu", "9-17"),
            ("Adelaide", "Australia/Adelaide", "9-17"),
        ],
        days=2,
        slot=30,
        start=MONDAY,
    )
    payload = client("GET", url).json()
    rankable = [slot for slot in payload["slots"] if slot["status"] != "nonexistent"]
    expected = sorted(
        rankable,
        key=lambda slot: (-slot["in_hours_count"], slot["awkwardness_minutes"], slot["start"]),
    )[:10]
    assert [slot["start"] for slot in payload["best"]] == [slot["start"] for slot in expected]
    keys = [
        (-slot["in_hours_count"], slot["awkwardness_minutes"]) for slot in payload["best"]
    ]
    assert keys == sorted(keys)


def test_tie_break_prefers_the_earliest_start(client: Any) -> None:
    """When attendance and awkwardness tie, the earlier slot wins."""
    payload = client(
        "GET", plan_url([("UTC shift", "UTC", "9-17")], days=2, slot=30, start=MONDAY)
    ).json()
    starts = [slot["start"] for slot in payload["best"]]
    assert starts == sorted(starts)
    assert starts[0] == "2026-01-05T09:00:00Z", "the first in-hours slot of the window"
    in_hours = [slot for slot in payload["slots"] if slot["in_hours_count"] == 1]
    assert [slot["start"] for slot in in_hours][:3] == [
        "2026-01-05T09:00:00Z",
        "2026-01-05T09:30:00Z",
        "2026-01-05T10:00:00Z",
    ]


def test_no_overlap_is_reported_as_a_warning(client: Any) -> None:
    """Impossible schedules say so instead of silently returning nothing."""
    payload = client(
        "GET",
        plan_url(
                            [
                    ("Kolkata", "Asia/Kolkata", "9-17"),
                    ("Los Angeles", "America/Los_Angeles", "9-17"),
                ],
            days=1,
            slot=60,
            start=MONDAY,
        ),
    ).json()
    codes = {warning["code"] for warning in payload["warnings"]}
    assert "no_common_working_hours" in codes
    assert payload["max_in_hours"] == 1


def test_grid_matrix_dimensions(client: Any) -> None:
    """The matrix is rows x columns and never has more than the participant count."""
    payload = client(
        "GET",
        plan_url(
            [("Berlin", "Europe/Berlin", "9-17"), ("Tokyo", "Asia/Tokyo", "9-17")],
            days=4,
            slot=60,
            start=MONDAY,
        ),
    ).json()
    matrix = payload["grid"]["matrix"]
    assert len(payload["grid"]["rows"]) == 24
    assert len(payload["grid"]["columns"]) == 4
    assert all(len(row) == 4 for row in matrix)
    assert max(max(row) for row in matrix) <= 2


def test_invalid_window_parameters_are_rejected(client: Any) -> None:
    """Out-of-range days and non-divisor slot lengths are 422s with a code."""
    too_many_days = client("GET", plan_url([("Berlin", "Europe/Berlin", "9-17")], days=40))
    assert too_many_days.status_code == 422
    assert too_many_days.json()["error"]["code"] == "invalid_days"

    bad_slot = client("GET", plan_url([("Berlin", "Europe/Berlin", "9-17")], slot=7))
    assert bad_slot.status_code == 422
    assert bad_slot.json()["error"]["code"] == "invalid_slot_minutes"

    bad_hours = client("GET", "/api/v1/plan?p=Berlin,Europe/Berlin,19-9&start=2026-01-05")
    assert bad_hours.status_code == 422
    assert bad_hours.json()["error"]["code"] == "invalid_working_hours"


def test_get_and_post_agree(client: Any) -> None:
    """The query form and the JSON form are the same computation."""
    get_payload = client(
        "GET", plan_url([("Berlin", "Europe/Berlin", "9-17")], days=2, slot=60, start=MONDAY)
    ).json()
    post_response = client(
        "POST",
        "/api/v1/plan",
        json_body={
            "participants": [{"label": "Berlin", "timezone": "Europe/Berlin", "work_start": "09:00", "work_end": "17:00"}],
            "days": 2,
            "slot_minutes": 60,
            "view_timezone": "UTC",
            "start_date": MONDAY,
        },
    )
    assert post_response.status_code == 200, post_response.text
    post_payload = post_response.json()
    assert post_payload["slots"] == get_payload["slots"]
    assert post_payload["best"] == get_payload["best"]
    assert post_payload["grid"] == get_payload["grid"]


def test_body_defaults_working_hours(client: Any) -> None:
    """A participant without working hours defaults to 09:00-17:00."""
    payload = client(
        "POST",
        "/api/v1/plan",
        json_body={"participants": [{"timezone": "Asia/Kolkata"}], "start_date": MONDAY, "days": 1},
    ).json()
    participant = payload["participants"][0]
    assert participant["working_hours"] == {"start": "09:00", "end": "17:00"}
    assert participant["label"] == "Kolkata (Asia)"
