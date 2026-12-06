"""The share-link codec: byte-stable round trips, canonical form, hard caps."""

from __future__ import annotations

from datetime import date
from typing import Any

from tests.helpers import participants_param, round_trip
from timeslot.codec import QueryShape, decode_participants, encode_participants
from timeslot.model import Participant, WorkingHours

EIGHT_PARTICIPANTS = (
    ("Berlin", "Europe/Berlin", "9-17"),
    ("New York", "America/New_York", "8-16"),
    ("Ops, EU; core", "Europe/Lisbon", "8:30-18:45"),
    ("Bengaluru", "Asia/Kolkata", "10-19"),
    ("Zoë 🚀", "Pacific/Chatham", "9-17"),
    ("UTC+5", "Etc/GMT+5", "9-17"),
    ("Kathmandu", "Asia/Kathmandu", "9-17"),
    ("Eucla", "Australia/Eucla", "7-15"),
)


def test_eight_participants_round_trip_is_byte_identical() -> None:
    """Encode -> parse -> re-encode reproduces the same canonical string."""
    encoded = participants_param(EIGHT_PARTICIPANTS)
    parsed = decode_participants(encoded, max_participants=12)
    assert len(parsed) == 8
    assert encode_participants(parsed) == encoded
    assert round_trip(encoded) == encoded


def test_spec_example_decodes_as_documented() -> None:
    """The documented example link parses into the documented participants."""
    encoded = "Berlin,Europe/Berlin,9-17;New+York,America/New_York,8-16;Bengaluru,Asia/Kolkata,10-19"
    participants = decode_participants(encoded, max_participants=12)
    assert participants[0].label == "Berlin"
    assert participants[1].label == "New York"
    assert participants[1].timezone == "America/New_York"
    assert participants[1].work == WorkingHours(start_minute=480, end_minute=960)
    assert participants[2].work.to_param() == "10-19"
    assert encode_participants(participants) == encoded


def test_labels_with_separators_survive() -> None:
    """A label containing ``;``, ``,`` and ``%`` does not break the grammar."""
    encoded = participants_param([("Ops, EU; core 100%", "Europe/Berlin", "9-17")])
    decoded = decode_participants(encoded, max_participants=12)
    assert decoded[0].label == "Ops, EU; core 100%"
    assert encode_participants(decoded) == encoded


def test_canonical_query_omits_defaults_and_is_stable() -> None:
    """Canonical form is minimal, ordered and repeatable."""
    participants = tuple(
        Participant(label=label, timezone=zone_name, work=WorkingHours.parse(hours))
        for label, zone_name, hours in EIGHT_PARTICIPANTS
    )
    minimal = QueryShape(
        participants=participants,
        days=7,
        slot_minutes=30,
        view_timezone="UTC",
        start_date=None,
    )
    minimal_query = minimal.canonical_query(defaults_days=7, defaults_slot=30)
    assert minimal_query == f"p={encode_participants(participants)}"
    assert minimal_query == minimal.canonical_query(defaults_days=7, defaults_slot=30)

    explicit = QueryShape(
        participants=participants,
        days=3,
        slot_minutes=60,
        view_timezone="Europe/Berlin",
        start_date=date(2026, 3, 8),
    )
    assert explicit.canonical_query(defaults_days=7, defaults_slot=30) == (
        f"p={encode_participants(participants)}&days=3&slot=60&tz=Europe/Berlin&start=2026-03-08"
    )
    assert minimal.fingerprint(defaults_days=7, defaults_slot=30) != explicit.fingerprint(
        defaults_days=7, defaults_slot=30
    )


def test_over_length_query_is_rejected_with_414(client: Any) -> None:
    """A query string past the cap answers 414 with a clear, structured message."""
    api_response = client("GET", "/api/v1/plan?p=" + "a" * 2100)
    assert api_response.status_code == 414
    body = api_response.json()
    assert body["error"]["code"] == "uri_too_long"
    assert "limit is 2000" in body["error"]["message"]
    assert body["error"]["detail"]["max_url_length"] == 2000

    # Browser routes get a readable HTML page with the same status.
    page = client("GET", "/?p=" + "a" * 2100)
    assert page.status_code == 414
    assert "the limit is 2000" in page.text


def test_too_many_participants_is_rejected(client: Any) -> None:
    """The participant cap is enforced before any grid work happens."""
    entries = ";".join(f"P{index},Europe/Berlin,9-17" for index in range(13))
    response = client("GET", f"/api/v1/plan?p={entries}")
    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "too_many_participants"
    assert body["error"]["detail"]["max_participants"] == 12


def test_unknown_timezone_names_the_offending_value(client: Any) -> None:
    """A bad zone is a 422 that repeats the value back to the user."""
    response = client("GET", "/api/v1/plan?p=Berlin,Mars/Olympus_Mons,9-17")
    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "unknown_timezone"
    assert "Mars/Olympus_Mons" in body["error"]["message"]
    assert body["error"]["detail"]["value"] == "Mars/Olympus_Mons"


def test_form_style_fields_are_accepted(client: Any) -> None:
    """The no-JS form posts repeated fields, not a ``p`` value."""
    response = client(
        "GET",
        "/api/v1/plan?label=Berlin&zone=Europe/Berlin&ws=9&we=17&start=2026-01-05&days=1",
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["participants"][0]["label"] == "Berlin"
    assert payload["participants"][0]["working_hours"] == {"start": "09:00", "end": "17:00"}


def test_empty_rows_are_ignored(client: Any) -> None:
    """Blank participant fields in the form mean "not used yet"."""
    response = client(
        "GET",
        "/api/v1/plan?label=&zone=&ws=&we=&label=Berlin&zone=Europe/Berlin&ws=9&we=17",
    )
    assert response.status_code == 200, response.text
    assert len(response.json()["participants"]) == 1


def test_duplicate_labels_are_allowed() -> None:
    """Labels are presentation only; duplicates do not confuse the codec."""
    encoded = participants_param([("Alex", "Europe/Berlin", "9-17"), ("Alex", "Asia/Tokyo", "9-17")])
    decoded = decode_participants(encoded, max_participants=12)
    assert [participant.label for participant in decoded] == ["Alex", "Alex"]
