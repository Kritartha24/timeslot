"""In-process iCalendar (RFC 5545) generation for a single chosen slot.

No library is used: the payload is a handful of lines, and writing it by hand
keeps the dependency list honest.  Times are emitted in UTC (``...Z``), which is
the only form that is immune to DST confusion on the receiving calendar.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta

from timeslot.errors import invalid
from timeslot.timeutil import UTC, format_instant, require_aware

PRODID = "-//TimeSlot//NONSGML stateless timezone toolkit//EN"
MAX_SUMMARY_LENGTH = 120
MAX_FILENAME_LENGTH = 64
_FILENAME_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")
_LINE_FOLD_OCTETS = 75


def escape_text(value: str) -> str:
    """Escape a TEXT property value as required by RFC 5545 §3.3.11."""
    cleaned = value.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = cleaned.replace("\\", "\\\\")
    cleaned = cleaned.replace(";", "\\;").replace(",", "\\,")
    return cleaned.replace("\n", "\\n")


def fold_line(line: str) -> str:
    """Fold a content line so no physical line exceeds 75 octets (RFC 5545 §3.1).

    Folding is done per character so multi-byte UTF-8 sequences are never split,
    and continuation lines start with a single space as the RFC requires.
    """
    if len(line.encode("utf-8")) <= _LINE_FOLD_OCTETS:
        return line
    chunks: list[str] = []
    current = ""
    used = 0
    limit = _LINE_FOLD_OCTETS
    for char in line:
        size = len(char.encode("utf-8"))
        if used + size > limit:
            chunks.append(current)
            current = ""
            used = 0
            limit = _LINE_FOLD_OCTETS - 1  # continuation lines carry a leading space
        current += char
        used += size
    if current:
        chunks.append(current)
    return "\r\n ".join(chunks)


def build_ics(
    *,
    start: datetime,
    end: datetime,
    summary: str,
    description: str,
    now: datetime,
    uid_seed: str,
) -> str:
    """Render a one-event calendar.  ``start``/``end``/``now`` must be aware."""
    start_utc = require_aware(start, what="start").astimezone(UTC)
    end_utc = require_aware(end, what="end").astimezone(UTC)
    if end_utc <= start_utc:
        raise invalid("event end must be after its start", code="invalid_slot")
    stamp = require_aware(now, what="now").astimezone(UTC)
    digest = hashlib.sha256(f"{uid_seed}|{format_instant(start_utc)}".encode()).hexdigest()[:24]
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODID}",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:{digest}@timeslot.invalid",
        f"DTSTAMP:{_ics_utc(stamp)}",
        f"DTSTART:{_ics_utc(start_utc)}",
        f"DTEND:{_ics_utc(end_utc)}",
        f"SUMMARY:{escape_text(summary)}",
        f"DESCRIPTION:{escape_text(description)}",
        "TRANSP:OPAQUE",
        "STATUS:CONFIRMED",
        "END:VEVENT",
        "END:VCALENDAR",
    ]
    return "\r\n".join(fold_line(line) for line in lines) + "\r\n"


def _ics_utc(value: datetime) -> str:
    """RFC 5545 UTC timestamp, e.g. ``20260308T073000Z``."""
    return value.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def safe_filename(text: str, *, fallback: str = "timeslot", suffix: str = ".ics") -> str:
    """Turn arbitrary user text into a safe attachment filename.

    Path separators, control characters and quotes are removed, runs of unsafe
    characters collapse to ``-``, and the result is capped at 64 characters.
    """
    cleaned = _FILENAME_UNSAFE.sub("-", text).strip("-._")
    cleaned = cleaned[:MAX_FILENAME_LENGTH].strip("-._")
    if not cleaned:
        cleaned = fallback
    return f"{cleaned}{suffix}"


def content_disposition(filename: str) -> str:
    """Quote a sanitised filename for ``Content-Disposition``."""
    return f'attachment; filename="{safe_filename(filename)}"'


def describe_slot(start: datetime, end: datetime, participants: str) -> str:
    """Human description embedded in the ``.ics`` body."""
    minutes = int((require_aware(end) - require_aware(start)).total_seconds() // 60)
    return (
        f"Times listed in UTC ({format_instant(start)} to {format_instant(end)}, {minutes} minutes). "
        f"Participants: {participants}. Created with TimeSlot; the link is the source of truth."
    )


def slot_bounds(start: datetime, duration_minutes: int) -> tuple[datetime, datetime]:
    """Validate a slot duration and return ``(start, end)`` in UTC."""
    if not 5 <= duration_minutes <= 1440:
        raise invalid(
            "duration must be between 5 and 1440 minutes",
            code="invalid_duration",
            detail={"field": "duration", "value": duration_minutes},
        )
    begin = require_aware(start, what="start").astimezone(UTC)
    return begin, begin + timedelta(minutes=duration_minutes)
