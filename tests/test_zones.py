"""Table-driven zone fixture: exact local wall clock and offset, to the minute.

Every expectation is a fact about the IANA database (not something the service
computes), so a regression in the conversion code shows up as a diff.  The table
deliberately contains the non-hour offsets that naive implementations get wrong:
Kolkata (+05:30), Kathmandu (+05:45), Adelaide (+09:30), Eucla (+08:45) and
Chatham (+12:45).
"""

from __future__ import annotations

from typing import Final

import pytest

from timeslot.timeutil import (
    UnknownZoneError,
    display_name,
    format_with_offset,
    is_known_zone,
    offset_string,
    zone,
)

JANUARY_INSTANT: Final[str] = "2026-01-15T12:00:00+00:00"
JULY_INSTANT: Final[str] = "2026-07-15T12:00:00+00:00"

WINTER_TABLE: Final[tuple[tuple[str, str, int], ...]] = (
    ("UTC", "2026-01-15T12:00:00+00:00", 0),
    ("Europe/London", "2026-01-15T12:00:00+00:00", 0),
    ("Europe/Berlin", "2026-01-15T13:00:00+01:00", 3600),
    ("Europe/Athens", "2026-01-15T14:00:00+02:00", 7200),
    ("America/New_York", "2026-01-15T07:00:00-05:00", -18000),
    ("America/Chicago", "2026-01-15T06:00:00-06:00", -21600),
    ("America/Los_Angeles", "2026-01-15T04:00:00-08:00", -28800),
    ("America/Sao_Paulo", "2026-01-15T09:00:00-03:00", -10800),
    ("America/St_Johns", "2026-01-15T08:30:00-03:30", -12600),
    ("America/Santiago", "2026-01-15T09:00:00-03:00", -10800),
    ("Africa/Nairobi", "2026-01-15T15:00:00+03:00", 10800),
    ("Asia/Tehran", "2026-01-15T15:30:00+03:30", 12600),
    ("Asia/Kolkata", "2026-01-15T17:30:00+05:30", 19800),
    ("Asia/Kathmandu", "2026-01-15T17:45:00+05:45", 20700),
    ("Asia/Tokyo", "2026-01-15T21:00:00+09:00", 32400),
    ("Australia/Eucla", "2026-01-15T20:45:00+08:45", 31500),
    ("Australia/Adelaide", "2026-01-15T22:30:00+10:30", 37800),
    ("Australia/Sydney", "2026-01-15T23:00:00+11:00", 39600),
    ("Pacific/Auckland", "2026-01-16T01:00:00+13:00", 46800),
    ("Pacific/Chatham", "2026-01-16T01:45:00+13:45", 49500),
)

SUMMER_TABLE: Final[tuple[tuple[str, str, int], ...]] = (
    ("Europe/London", "2026-07-15T13:00:00+01:00", 3600),
    ("Europe/Berlin", "2026-07-15T14:00:00+02:00", 7200),
    ("America/New_York", "2026-07-15T08:00:00-04:00", -14400),
    ("America/Santiago", "2026-07-15T08:00:00-04:00", -14400),
    ("Asia/Kolkata", "2026-07-15T17:30:00+05:30", 19800),
    ("Australia/Sydney", "2026-07-15T22:00:00+10:00", 36000),
    ("Pacific/Auckland", "2026-07-16T00:00:00+12:00", 43200),
    ("Pacific/Chatham", "2026-07-16T00:45:00+12:45", 45900),
)


def _parse(value: str) -> object:
    from datetime import datetime

    return datetime.fromisoformat(value)


@pytest.mark.parametrize(("zone_name", "expected_local", "expected_seconds"), WINTER_TABLE)
def test_winter_offsets_to_the_minute(zone_name: str, expected_local: str, expected_seconds: int) -> None:
    """A fixed January instant renders exactly right in each zone."""
    instant = _parse(JANUARY_INSTANT)
    local = instant.astimezone(zone(zone_name))
    assert format_with_offset(local) == expected_local
    assert int(local.utcoffset().total_seconds()) == expected_seconds


@pytest.mark.parametrize(("zone_name", "expected_local", "expected_seconds"), SUMMER_TABLE)
def test_summer_offsets_to_the_minute(zone_name: str, expected_local: str, expected_seconds: int) -> None:
    """A fixed July instant renders exactly right in each zone (DST on/off differs)."""
    instant = _parse(JULY_INSTANT)
    local = instant.astimezone(zone(zone_name))
    assert format_with_offset(local) == expected_local
    assert int(local.utcoffset().total_seconds()) == expected_seconds


def test_table_covers_required_zones() -> None:
    """The fixture really covers the zones named in the project requirements."""
    names = {row[0] for row in WINTER_TABLE}
    required = {
        "Asia/Kolkata",
        "Asia/Kathmandu",
        "Australia/Adelaide",
        "Australia/Eucla",
        "Pacific/Chatham",
        "Europe/Berlin",
        "America/New_York",
        "America/Sao_Paulo",
        "Pacific/Auckland",
    }
    assert required <= names
    assert len(WINTER_TABLE) >= 15


@pytest.mark.parametrize(
    ("zone_name", "expected"),
    [
        ("Asia/Kolkata", "+05:30"),
        ("Asia/Kathmandu", "+05:45"),
        ("Australia/Adelaide", "+10:30"),
        ("Australia/Eucla", "+08:45"),
        ("Pacific/Chatham", "+13:45"),
    ],
)
def test_non_hour_offsets_are_minute_exact(zone_name: str, expected: str) -> None:
    """Non-hour offsets survive formatting (no rounding to whole hours)."""
    instant = _parse(JANUARY_INSTANT)
    assert offset_string(instant.astimezone(zone(zone_name)).utcoffset()) == expected


def test_unknown_zone_is_rejected() -> None:
    """Untrusted zone strings never fall back silently."""
    with pytest.raises(UnknownZoneError):
        zone("Mars/Olympus_Mons")
    assert is_known_zone("Europe/Berlin")
    assert not is_known_zone("europe/berlin")  # case matters in IANA names
    assert not is_known_zone("")


def test_zone_database_excludes_duplicate_trees() -> None:
    """``posix/`` and ``right/`` duplicates are not offered to users."""
    from timeslot.timeutil import available_zone_names

    names = available_zone_names()
    assert "Europe/Berlin" in names
    assert "UTC" in names
    assert not any(name.startswith(("posix/", "right/")) for name in names)
    assert "localtime" not in names


def test_display_name() -> None:
    """Display names read like a human would say them."""
    assert display_name("Europe/Berlin") == "Berlin (Europe)"
    assert display_name("America/Argentina/Buenos_Aires") == "Buenos Aires (America/Argentina)"
    assert display_name("UTC") == "UTC"
