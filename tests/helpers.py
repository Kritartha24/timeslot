"""Small helpers shared by the tests (URL building, payload lookups)."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any
from urllib.parse import quote

from timeslot.codec import decode_participants, encode_participants
from timeslot.model import Participant, WorkingHours

ParticipantSpec = tuple[str, str, str]


def participants_param(specs: Iterable[ParticipantSpec]) -> str:
    """Encode ``(label, zone, hours)`` tuples through the real codec."""
    participants = tuple(
        Participant(label=label, timezone=zone_name, work=WorkingHours.parse(hours))
        for label, zone_name, hours in specs
    )
    return encode_participants(participants)


def round_trip(raw: str) -> str:
    """Decode then re-encode a ``p`` value."""
    return encode_participants(decode_participants(raw, max_participants=64))


def plan_url(
    specs: Sequence[ParticipantSpec],
    *,
    days: int = 1,
    slot: int = 30,
    tz: str = "UTC",
    start: str = "2026-01-05",
) -> str:
    """Build an ``/api/v1/plan`` URL from participant specs."""
    raw = participants_param(specs)
    return f"/api/v1/plan?p={raw}&days={days}&slot={slot}&tz={tz}&start={start}"


def slots_by_minute(payload: dict[str, Any], day_index: int = 0) -> dict[int, dict[str, Any]]:
    """Index a plan payload's slots by minute-of-day for one day."""
    return {
        int(slot["minute_of_day"]): slot
        for slot in payload["slots"]
        if int(slot["day_index"]) == day_index
    }


def people_of(slot: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Index a slot's participant readings by label."""
    return {person["label"]: person for person in slot["participants"]}


def quote_title(value: str) -> str:
    """Percent-encode a title for use in a query string."""
    return quote(value, safe="")
