"""Domain model: participants and their working hours.

Working hours are **inclusive of the start minute and exclusive of the end
minute**: ``09:00-17:00`` contains 09:00 and does not contain 17:00.  Slots are
compared in *local wall-clock minutes since midnight* for the participant, which
is what a human means by "their working hours".
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from timeslot.errors import invalid
from timeslot.timeutil import (
    MINUTES_PER_DAY,
    UnknownZoneError,
    display_name,
    zone,
)

#: Labels are rendered into HTML; they are escaped on output, but a hard length
#: cap keeps share links bounded and tables readable.
LABEL_MAX_LENGTH = 48

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_WHITESPACE = re.compile(r"\s+")
_HOURS_PATTERN = re.compile(r"^(\d{1,2})(?::([0-5]\d))?\s*-\s*(\d{1,2})(?::([0-5]\d))?$")


def clean_label(raw: str, *, index: int | None = None) -> str:
    """Sanitise a user-supplied participant label.

    Control characters are replaced with spaces (they would corrupt logs and
    terminal output), whitespace is collapsed, and empty or over-long labels are
    rejected with a message that names the position.
    """
    where = f"participant {index + 1}" if index is not None else "label"
    text = _WHITESPACE.sub(" ", _CONTROL_CHARS.sub(" ", raw)).strip()
    if not text:
        raise invalid(
            f"{where}: label must not be empty",
            code="invalid_label",
            detail={"field": "label"},
        )
    if len(text) > LABEL_MAX_LENGTH:
        raise invalid(
            f"{where}: label must be at most {LABEL_MAX_LENGTH} characters",
            code="invalid_label",
            detail={"field": "label", "length": len(text), "max_length": LABEL_MAX_LENGTH},
        )
    return text


def clean_zone(raw: str, *, what: str = "timezone") -> str:
    """Validate an untrusted IANA zone string, naming the offending value.

    Unknown zones are rejected rather than silently replaced with UTC: a wrong
    timezone is worse than an error.
    """
    name = raw.strip()
    if not name:
        raise invalid(f"{what} must not be empty", code="invalid_timezone", detail={"field": what})
    try:
        zone(name)
    except UnknownZoneError:
        raise invalid(
            f"unknown timezone {name!r}: expected an IANA zone such as Europe/Berlin",
            code="unknown_timezone",
            detail={"field": what, "value": name},
        ) from None
    return name


def _minutes(value: int, *, where: str, allow_day_end: bool) -> int:
    limit = MINUTES_PER_DAY if allow_day_end else MINUTES_PER_DAY - 1
    if value < 0 or value > limit:
        raise invalid(
            f"{where} must be between 0 and {MINUTES_PER_DAY // 60}",
            code="invalid_working_hours",
            detail={"field": where, "value": value},
        )
    return value


@dataclass(frozen=True, slots=True)
class WorkingHours:
    """A same-day working window in local minutes since midnight."""

    start_minute: int
    end_minute: int

    def __post_init__(self) -> None:
        if not 0 <= self.start_minute < MINUTES_PER_DAY:
            raise ValueError("start_minute out of range")
        if not 1 <= self.end_minute <= MINUTES_PER_DAY:
            raise ValueError("end_minute out of range")
        if self.start_minute >= self.end_minute:
            raise ValueError("working hours must have start < end")

    @classmethod
    def parse(cls, text: str, *, field: str = "working_hours") -> WorkingHours:
        """Parse ``9-17``, ``09:00-17:00`` or ``9:30-18`` into a window.

        Overnight windows (``22-06``) are intentionally out of scope: a meeting
        planner that mixes "today's" and "tomorrow's" working hours is a
        different product.  Documented in the README.
        """
        match = _HOURS_PATTERN.match(text.strip())
        if match is None:
            raise invalid(
                f"invalid working hours {text!r}: expected 'start-end' such as 9-17 or 09:30-18:00",
                code="invalid_working_hours",
                detail={"field": field, "value": text},
            )
        start_hour = _minutes(int(match.group(1)) * 60, where=field, allow_day_end=False)
        start_minute = start_hour + int(match.group(2) or 0)
        end_hour = int(match.group(3)) * 60
        end_extra = int(match.group(4) or 0)
        if end_hour == MINUTES_PER_DAY and end_extra:
            raise invalid(
                "working hours cannot end after 24:00",
                code="invalid_working_hours",
                detail={"field": field, "value": text},
            )
        end_minute = _minutes(end_hour + end_extra, where=field, allow_day_end=True)
        if start_minute >= end_minute:
            raise invalid(
                f"working hours {text!r} must start before they end (overnight windows are not supported)",
                code="invalid_working_hours",
                detail={"field": field, "value": text},
            )
        return cls(start_minute=start_minute, end_minute=end_minute)

    def contains(self, minute_of_day: int) -> bool:
        """Return ``True`` for a minute inside ``[start, end)``."""
        return self.start_minute <= minute_of_day < self.end_minute

    def overlap_minutes(self, start_minute: int, end_minute: int) -> int:
        """Minutes of ``[start_minute, end_minute)`` inside the window."""
        return max(0, min(end_minute, self.end_minute) - max(start_minute, self.start_minute))

    def to_param(self) -> str:
        """Compact canonical form used inside share links (``9-17``)."""
        return f"{_compact(self.start_minute)}-{_compact(self.end_minute)}"

    def to_dict(self) -> dict[str, str]:
        """JSON form with explicit zero-padded clock times."""
        return {"start": _clock(self.start_minute), "end": _clock(self.end_minute)}


def _compact(minutes: int) -> str:
    hours, remainder = divmod(minutes, 60)
    return f"{hours}:{remainder:02d}" if remainder else f"{hours}"


def _clock(minutes: int) -> str:
    hours, remainder = divmod(minutes, 60)
    return f"{hours:02d}:{remainder:02d}"


@dataclass(frozen=True, slots=True)
class Participant:
    """One planner participant: a label, a validated IANA zone, work hours."""

    label: str
    timezone: str
    work: WorkingHours

    @property
    def display(self) -> str:
        """Human display name of the participant's zone."""
        return display_name(self.timezone)

    def to_dict(self) -> dict[str, object]:
        """JSON form (offsets are added later, when a reference instant exists)."""
        return {
            "label": self.label,
            "timezone": self.timezone,
            "display_name": self.display,
            "working_hours": self.work.to_dict(),
        }
