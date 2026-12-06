"""DST correctness: spring-forward gaps, fall-back repeats, cross-hemisphere grids.

These are the tests that catch naive implementations.  They assert on the API
payload because that is what a share link reproduces, and every expectation is
derived from the IANA database via ``zoneinfo`` rather than a hardcoded table.
"""

from __future__ import annotations

from typing import Any

from tests.helpers import people_of, plan_url, slots_by_minute

NEW_YORK_SPRING_FORWARD = "2026-03-08"  # 02:00 -> 03:00 local
NEW_YORK_FALL_BACK = "2026-11-01"  # 02:00 -> 01:00 local


def test_spring_forward_marks_nonexistent_slots_and_skips_them(client: Any) -> None:
    """02:00 and 02:30 on the US transition day do not exist and are flagged."""
    response = client(
        "GET",
        plan_url(
            [("New York", "America/New_York", "9-17")],
            days=1,
            slot=30,
            tz="America/New_York",
            start=NEW_YORK_SPRING_FORWARD,
        ),
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    by_minute = slots_by_minute(payload)

    missing = sorted(minute for minute, slot in by_minute.items() if slot["status"] == "nonexistent")
    assert missing == [120, 150], "the whole 02:00-03:00 hour must be absent"
    for minute in missing:
        slot = by_minute[minute]
        assert slot["local_start"] is None
        assert slot["participants"] == []
        assert slot["in_hours_count"] == 0
        assert payload["grid"]["matrix"][minute // 30][0] == -1

    # Nothing in the ranking may point at a wall time that does not exist.
    assert all(slot["status"] != "nonexistent" for slot in payload["best"])
    assert 150 not in {slot["minute_of_day"] for slot in payload["best"]}

    codes = {warning["code"] for warning in payload["warnings"]}
    assert "dst_nonexistent_slots" in codes
    nonexistent_warning = next(w for w in payload["warnings"] if w["code"] == "dst_nonexistent_slots")
    assert nonexistent_warning["count"] == 2

    # The hours around the gap keep their real offsets.
    assert by_minute[90]["local_start"].endswith("-05:00")  # 01:30 EST
    assert by_minute[180]["local_start"].endswith("-04:00")  # 03:00 EDT


def test_fall_back_marks_ambiguous_slots_with_fold_zero(client: Any) -> None:
    """01:00 and 01:30 on the US fall-back day happen twice and are reported."""
    response = client(
        "GET",
        plan_url(
            [("New York", "America/New_York", "9-17")],
            days=1,
            slot=30,
            tz="America/New_York",
            start=NEW_YORK_FALL_BACK,
        ),
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    by_minute = slots_by_minute(payload)

    ambiguous = sorted(minute for minute, slot in by_minute.items() if slot["status"] == "ambiguous")
    assert ambiguous == [60, 90]
    for minute in ambiguous:
        assert by_minute[minute]["fold"] == 0

    # fold=0 means the first occurrence: 01:30 EDT (-04:00) = 05:30Z.
    first_one_thirty = by_minute[90]
    assert first_one_thirty["start"] == "2026-11-01T05:30:00Z"
    assert first_one_thirty["local_start"].endswith("-04:00")

    codes = {warning["code"] for warning in payload["warnings"]}
    assert "dst_ambiguous_slots" in codes


def test_cross_hemisphere_same_day_flags_differ_per_participant(client: Any) -> None:
    """US, EU and Australia on one calendar day: columns and DST flags are right."""
    response = client(
        "GET",
        plan_url(
            [
                ("New York", "America/New_York", "9-17"),
                ("Berlin", "Europe/Berlin", "9-17"),
                ("Sydney", "Australia/Sydney", "9-17"),
            ],
            days=7,
            slot=60,
            tz="UTC",
            start="2026-03-08",
        ),
    )
    assert response.status_code == 200, response.text
    payload = response.json()

    dates = [column["date"] for column in payload["grid"]["columns"]]
    assert dates == [f"2026-03-{day:02d}" for day in range(8, 15)]
    assert [column["weekday"] for column in payload["grid"]["columns"]][:2] == ["Sunday", "Monday"]

    slot = next(s for s in payload["slots"] if s["start"] == "2026-03-08T12:00:00Z")
    people = people_of(slot)
    assert people["New York"]["local_time"] == "08:00"
    assert people["New York"]["utc_offset"] == "-04:00"
    assert people["New York"]["dst"] is True
    assert people["Berlin"]["local_time"] == "13:00"
    assert people["Berlin"]["utc_offset"] == "+01:00"
    assert people["Berlin"]["dst"] is False
    assert people["Sydney"]["local_time"] == "23:00"
    assert people["Sydney"]["utc_offset"] == "+11:00"
    assert people["Sydney"]["dst"] is True

    meta = {entry["label"]: entry for entry in payload["participants"]}
    assert meta["New York"]["dst_transitions"] == [
        {"date": "2026-03-08", "from": "-05:00", "to": "-04:00", "at": "2026-03-08T07:00:00Z"}
    ]
    assert meta["Berlin"]["dst_transitions"] == []
    assert meta["Sydney"]["dst_transitions"] == []


def test_southern_hemisphere_transition_in_same_window(client: Any) -> None:
    """Australia's clocks move on 2026-04-05 while the northern zones are stable."""
    response = client(
        "GET",
        plan_url(
            [("Sydney", "Australia/Sydney", "9-17"), ("Berlin", "Europe/Berlin", "9-17")],
            days=3,
            slot=60,
            tz="UTC",
            start="2026-04-04",
        ),
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    meta = {entry["label"]: entry for entry in payload["participants"]}
    assert meta["Sydney"]["dst_transitions"] == [
        {"date": "2026-04-05", "from": "+11:00", "to": "+10:00", "at": "2026-04-04T16:00:00Z"}
    ]
    assert meta["Berlin"]["dst_transitions"] == []

    from_meta = next(s for s in payload["slots"] if s["start"] == "2026-04-04T12:00:00Z")
    assert people_of(from_meta)["Sydney"]["utc_offset"] == "+11:00"
    after_meta = next(s for s in payload["slots"] if s["start"] == "2026-04-06T12:00:00Z")
    assert people_of(after_meta)["Sydney"]["utc_offset"] == "+10:00"


def test_deadline_translation_reports_ambiguous_occurrences(client: Any) -> None:
    """Both occurrences of an ambiguous local time are distinguishable."""
    participants = "NY,America/New_York,9-17"
    first = client("GET", f"/api/v1/at?instant=2026-11-01T05:30:00Z&p={participants}&tz=America/New_York")
    second = client("GET", f"/api/v1/at?instant=2026-11-01T06:30:00Z&p={participants}&tz=America/New_York")
    assert first.status_code == 200 and second.status_code == 200

    first_row = first.json()["participants"][0]
    second_row = second.json()["participants"][0]
    assert first_row["local_time"] == "01:30"
    assert second_row["local_time"] == "01:30"
    assert first_row["wall_status"] == "ambiguous-first"
    assert second_row["wall_status"] == "ambiguous-second"
    assert first_row["utc_offset"] == "-04:00"
    assert second_row["utc_offset"] == "-05:00"
    assert first_row["dst"] is True
    assert second_row["dst"] is False
    assert first_row["dst_transition_today"] is True


def test_deadline_translation_spring_forward_day(client: Any) -> None:
    """The instant that lands just after the gap has the new offset and a hint."""
    payload = client(
        "GET", "/api/v1/at?instant=2026-03-08T07:30:00Z&p=NY,America/New_York,9-17"
    ).json()
    row = payload["participants"][0]
    assert row["local"] == "2026-03-08T03:30:00-04:00"
    assert row["weekday"] == "Sunday"
    assert row["dst"] is True
    assert row["wall_status"] == "exists"
    assert row["relative"].endswith("days") or row["relative"].endswith("ago") or row["relative"].startswith("in")


def test_nonexistent_wall_clock_is_rejected_not_shifted(client: Any) -> None:
    """A bare wall clock in the gap is an error that names the problem."""
    response = client("GET", "/api/v1/at?instant=2026-03-08T02:30:00&tz=America/New_York")
    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "nonexistent_wall_time"
    assert "America/New_York" in body["error"]["message"]
