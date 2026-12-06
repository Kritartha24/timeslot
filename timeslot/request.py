"""Turning untrusted query strings and JSON bodies into validated windows.

This is the boundary where user input becomes domain objects.  Both the HTML
form (``label``/``zone``/``ws``/``we`` fields) and the canonical share link
(``p=``) land here, so the UI and the API can never disagree about what a link
means.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from timeslot.codec import (
    all_text,
    decode_participants,
    first_raw,
    first_text,
    parse_hours_field,
)
from timeslot.config import Settings
from timeslot.errors import invalid
from timeslot.model import Participant, WorkingHours, clean_label, clean_zone
from timeslot.plan import PlanWindow
from timeslot.timeutil import display_name, now_utc, zone


def _int_param(
    params: Mapping[str, Sequence[str]], key: str, default: int, *, field: str
) -> int:
    raw = first_text(params, key)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError:
        raise invalid(
            f"{field} must be an integer",
            code="invalid_parameter",
            detail={"field": field, "value": raw},
        ) from None


def participants_from_query(
    params: Mapping[str, Sequence[str]], settings: Settings
) -> tuple[Participant, ...]:
    """Read participants from either ``p=`` or the individual form fields."""
    raw_p = first_raw(params, "p")
    if raw_p is not None and raw_p.strip() != "":
        return decode_participants(raw_p, max_participants=settings.max_participants)

    labels = all_text(params, "label")
    zones = all_text(params, "zone")
    starts = all_text(params, "ws")
    ends = all_text(params, "we")
    rows = max(len(labels), len(zones), len(starts), len(ends), 0)
    participants: list[Participant] = []
    for index in range(rows):
        zone_raw = zones[index] if index < len(zones) else ""
        if not zone_raw.strip():
            continue  # an empty row simply means "not filled in yet"
        timezone = clean_zone(zone_raw, what="timezone")
        raw_label = labels[index] if index < len(labels) else ""
        label = (
            clean_label(raw_label, index=len(participants))
            if raw_label.strip()
            else display_name(timezone)
        )
        work = parse_hours_field(
            starts[index] if index < len(starts) else None,
            ends[index] if index < len(ends) else None,
            index=len(participants),
        )
        participants.append(Participant(label=label, timezone=timezone, work=work))
    if len(participants) > settings.max_participants:
        raise invalid(
            f"too many participants: {len(participants)} supplied, at most "
            f"{settings.max_participants} allowed",
            code="too_many_participants",
            detail={"count": len(participants), "max_participants": settings.max_participants},
        )
    return tuple(participants)


def view_timezone_from_query(params: Mapping[str, Sequence[str]]) -> str:
    """The timezone the grid rows are expressed in."""
    raw = first_text(params, "tz")
    return clean_zone(raw, what="tz") if raw else "UTC"


@dataclass(frozen=True, slots=True)
class PlannerInput:
    """A validated planner request plus the raw pieces the renderer echoes back."""

    window: PlanWindow
    explicit_start: bool
    at_raw: str
    pins_raw: str | None


def planner_input_from_query(
    params: Mapping[str, Sequence[str]], settings: Settings, *, now: datetime | None = None
) -> PlannerInput:
    """Validate a planner request that arrived as query parameters."""
    current = now or now_utc()
    view_timezone = view_timezone_from_query(params)
    days = _int_param(params, "days", settings.default_days, field="days")
    slot_minutes = _int_param(params, "slot", settings.default_slot_minutes, field="slot")
    start_text = first_text(params, "start")
    if start_text:
        try:
            start_date = date.fromisoformat(start_text)
        except ValueError:
            raise invalid(
                "start must be a calendar date in YYYY-MM-DD form",
                code="invalid_start_date",
                detail={"field": "start", "value": start_text},
            ) from None
        explicit_start = True
    else:
        start_date = current.astimezone(zone(view_timezone)).date()
        explicit_start = False
    window = PlanWindow(
        participants=participants_from_query(params, settings),
        days=days,
        slot_minutes=slot_minutes,
        view_timezone=view_timezone,
        start_date=start_date,
    )
    window.validate(max_days=settings.max_days)
    return PlannerInput(
        window=window,
        explicit_start=explicit_start,
        at_raw=first_text(params, "at") or "",
        pins_raw=first_text(params, "pins"),
    )


def _body_field(payload: Mapping[str, Any], *names: str) -> Any:
    for name in names:
        if name in payload and payload[name] is not None:
            return payload[name]
    return None


def _body_int(payload: Mapping[str, Any], default: int, *, names: tuple[str, ...], field: str) -> int:
    value = _body_field(payload, *names)
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise invalid(
            f"{field} must be an integer",
            code="invalid_parameter",
            detail={"field": field, "value": value},
        )
    try:
        return int(value)
    except (TypeError, ValueError):
        raise invalid(
            f"{field} must be an integer",
            code="invalid_parameter",
            detail={"field": field, "value": value},
        ) from None


def _body_hours(entry: Mapping[str, Any], index: int) -> WorkingHours:
    hours = _body_field(entry, "hours", "working_hours")
    if isinstance(hours, str):
        return WorkingHours.parse(hours, field=f"participants[{index}].hours")
    start = _body_field(entry, "work_start", "start")
    end = _body_field(entry, "work_end", "end")
    if start is None and end is None and isinstance(hours, Mapping):
        start = _body_field(hours, "start")
        end = _body_field(hours, "end")
    if start is None and end is None:
        return WorkingHours(start_minute=9 * 60, end_minute=17 * 60)
    start_text = str(start if start is not None else "9")
    end_text = str(end if end is not None else "17")
    return WorkingHours.parse(f"{start_text}-{end_text}", field=f"participants[{index}].working_hours")


def participants_from_body(payload: Mapping[str, Any], settings: Settings) -> tuple[Participant, ...]:
    """Validate the ``participants`` array of a JSON request body."""
    raw = payload.get("participants", [])
    if raw is None:
        raw = []
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        raise invalid(
            "participants must be a list of objects",
            code="invalid_participants",
            detail={"field": "participants"},
        )
    if len(raw) > settings.max_participants:
        raise invalid(
            f"too many participants: {len(raw)} supplied, at most {settings.max_participants} allowed",
            code="too_many_participants",
            detail={"count": len(raw), "max_participants": settings.max_participants},
        )
    participants: list[Participant] = []
    for index, entry in enumerate(raw):
        if not isinstance(entry, Mapping):
            raise invalid(
                f"participants[{index}] must be an object",
                code="invalid_participants",
                detail={"field": f"participants[{index}]"},
            )
        zone_raw = _body_field(entry, "timezone", "tz", "zone")
        if zone_raw is None:
            raise invalid(
                f"participants[{index}].timezone is required",
                code="unknown_timezone",
                detail={"field": f"participants[{index}].timezone"},
            )
        timezone = clean_zone(str(zone_raw), what=f"participants[{index}].timezone")
        label_raw = _body_field(entry, "label", "name")
        label = (
            clean_label(str(label_raw), index=index)
            if label_raw is not None and str(label_raw).strip()
            else display_name(timezone)
        )
        participants.append(
            Participant(label=label, timezone=timezone, work=_body_hours(entry, index))
        )
    return tuple(participants)


def planner_input_from_body(
    payload: Mapping[str, Any], settings: Settings, *, now: datetime | None = None
) -> PlanWindow:
    """Validate a planner request that arrived as a JSON body."""
    current = now or now_utc()
    view_raw = _body_field(payload, "view_timezone", "tz")
    view_timezone = clean_zone(str(view_raw), what="view_timezone") if view_raw else "UTC"
    days = _body_int(payload, settings.default_days, names=("days",), field="days")
    slot_minutes = _body_int(
        payload, settings.default_slot_minutes, names=("slot_minutes", "slot"), field="slot_minutes"
    )
    start_raw = _body_field(payload, "start_date", "start")
    if start_raw:
        try:
            start_date = date.fromisoformat(str(start_raw))
        except ValueError:
            raise invalid(
                "start_date must be a calendar date in YYYY-MM-DD form",
                code="invalid_start_date",
                detail={"field": "start_date", "value": start_raw},
            ) from None
    else:
        start_date = current.astimezone(zone(view_timezone)).date()
    window = PlanWindow(
        participants=participants_from_body(payload, settings),
        days=days,
        slot_minutes=slot_minutes,
        view_timezone=view_timezone,
        start_date=start_date,
    )
    window.validate(max_days=settings.max_days)
    return window


def parse_pins(raw: str | None, *, limit: int = 12) -> tuple[str, ...]:
    """Parse the ``pins=`` world-clock list (comma or whitespace separated)."""
    if raw is None or not raw.strip():
        return ()
    names = [part for part in raw.replace(",", " ").split() if part]
    if len(names) > limit:
        raise invalid(
            f"at most {limit} pinned zones are supported",
            code="too_many_pins",
            detail={"count": len(names), "limit": limit},
        )
    unique: list[str] = []
    for name in names:
        cleaned = clean_zone(name, what="pins")
        if cleaned not in unique:
            unique.append(cleaned)
    return tuple(unique)


__all__ = [
    "PlannerInput",
    "parse_pins",
    "participants_from_body",
    "participants_from_query",
    "planner_input_from_body",
    "planner_input_from_query",
    "view_timezone_from_query",
]
