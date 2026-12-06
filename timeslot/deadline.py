"""Deadline translation: one instant, every participant's local time.

The whole point is that an *instant* is unambiguous even when a local wall
clock is not, so each participant row carries a ``wall_status`` field
(``exists`` / ``ambiguous-first`` / ``ambiguous-second``) and a ``dst`` flag.
Nothing here returns a naive datetime.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from timeslot.errors import invalid
from timeslot.model import Participant, clean_zone
from timeslot.timeutil import (
    UTC,
    WallStatus,
    abbreviation,
    day_start,
    dst_active,
    format_instant,
    format_with_offset,
    localize_wall,
    offset_changes_between,
    offset_seconds,
    offset_string,
    relative_hint,
    require_aware,
    wall_status_of,
    weekday_name,
    zone,
)


@dataclass(frozen=True, slots=True)
class ResolvedInstant:
    """A user-supplied instant, with how it was interpreted."""

    instant: datetime
    source: str
    wall_status: str


def resolve_instant_text(text: str, assumed_timezone: str) -> ResolvedInstant:
    """Parse ISO-8601 user input into an aware instant.

    An explicit offset is used as-is.  A bare wall clock (no offset) is read in
    ``assumed_timezone`` — and rejected with a clear message if that wall time
    does not exist, instead of being silently shifted.
    """
    cleaned = text.strip()
    if not cleaned:
        raise invalid(
            "instant must not be empty",
            code="invalid_instant",
            detail={"field": "instant"},
        )
    try:
        parsed = datetime.fromisoformat(cleaned)
    except ValueError:
        raise invalid(
            f"invalid instant {cleaned!r}: expected ISO-8601 such as 2026-03-08T06:30:00Z",
            code="invalid_instant",
            detail={"field": "instant", "value": cleaned},
        ) from None
    if parsed.tzinfo is None:
        tz = zone(clean_zone(assumed_timezone, what="tz"))
        status, aware = localize_wall(parsed, tz)
        if status is WallStatus.NONEXISTENT or aware is None:
            raise invalid(
                f"{parsed.isoformat()} does not exist in {assumed_timezone} (DST spring-forward); "
                "give an explicit UTC offset instead",
                code="nonexistent_wall_time",
                detail={"value": cleaned, "timezone": assumed_timezone},
            )
        return ResolvedInstant(
            instant=aware.astimezone(UTC),
            source="wall-clock",
            wall_status=wall_status_of(aware),
        )
    return ResolvedInstant(
        instant=parsed.astimezone(UTC),
        source="absolute",
        wall_status=wall_status_of(parsed),
    )


@dataclass(frozen=True, slots=True)
class DeadlineRow:
    """One participant's reading of the deadline instant."""

    label: str
    timezone: str
    local: datetime
    dst: bool
    offset: str
    abbreviation: str
    wall_status: str
    transition_today: bool

    def to_dict(self, *, now: datetime) -> dict[str, Any]:
        """JSON form, including the relative hint computed against ``now``."""
        return {
            "label": self.label,
            "timezone": self.timezone,
            "local": format_with_offset(self.local),
            "local_date": self.local.date().isoformat(),
            "local_time": self.local.strftime("%H:%M"),
            "weekday": weekday_name(self.local),
            "utc_offset": self.offset,
            "utc_offset_seconds": offset_seconds(self.local),
            "abbreviation": self.abbreviation,
            "dst": self.dst,
            "wall_status": self.wall_status,
            "dst_transition_today": self.transition_today,
            "relative": relative_hint(self.local, now),
            "relative_seconds": int((self.local - require_aware(now)).total_seconds()),
        }


@dataclass(frozen=True, slots=True)
class DeadlineReport:
    """The deadline instant plus every participant's reading of it."""

    instant: datetime
    view_timezone: str
    rows: tuple[DeadlineRow, ...]

    def to_dict(self, *, now: datetime) -> dict[str, Any]:
        """Full JSON payload for ``/api/v1/at``."""
        view_local = self.instant.astimezone(zone(self.view_timezone))
        return {
            "instant": format_instant(self.instant),
            "view_timezone": self.view_timezone,
            "view_local": format_with_offset(view_local),
            "view_weekday": weekday_name(view_local),
            "relative": relative_hint(self.instant, now),
            "participants": [row.to_dict(now=now) for row in self.rows],
        }


def _transitions_on_local_day(participant_zone: ZoneInfo, day: date) -> bool:
    """Whether the participant's clock moved at some point during ``day``."""
    start = day_start(day, participant_zone)
    if start is None:  # pragma: no cover - defensive
        return False
    return offset_changes_between(participant_zone, start, start + timedelta(days=1))


def translate(
    instant: datetime, participants: tuple[Participant, ...], *, view_timezone: str = "UTC"
) -> DeadlineReport:
    """Translate one instant into every participant's local time."""
    moment = require_aware(instant, what="instant").astimezone(UTC)
    rows = []
    for participant in participants:
        participant_zone = zone(participant.timezone)
        local = moment.astimezone(participant_zone)
        rows.append(
            DeadlineRow(
                label=participant.label,
                timezone=participant.timezone,
                local=local,
                dst=dst_active(local),
                offset=offset_string(local.utcoffset()),
                abbreviation=abbreviation(local),
                wall_status=wall_status_of(local),
                transition_today=_transitions_on_local_day(participant_zone, local.date()),
            )
        )
    return DeadlineReport(instant=moment, view_timezone=view_timezone, rows=tuple(rows))
