"""All timezone mathematics for TimeSlot.

Design rules enforced here:

* Every conversion goes through :mod:`zoneinfo` aware datetimes.
* No function adds or subtracts a UTC offset by hand, and no DST rule is
  hardcoded anywhere in the codebase.
* Naive datetimes never leave this module: :func:`require_aware` is the assert
  helper that keeps them out of the rest of the code (``ruff``'s ``DTZ`` rules
  additionally ban ``datetime.utcnow`` and friends).

Non-hour offsets such as ``Asia/Kolkata`` (+05:30), ``Asia/Kathmandu`` (+05:45),
``Australia/Eucla`` (+08:45) and ``Pacific/Chatham`` (+12:45) fall out of
``zoneinfo`` for free; nothing here assumes offsets are whole hours.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, tzinfo
from enum import StrEnum
from functools import lru_cache
from typing import Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

#: Zone database trees that are duplicates/aliases and must not be offered to
#: users (``right/`` carries leap seconds, ``posix/`` is the plain tree).
_SKIPPED_PREFIXES: Final[frozenset[str]] = frozenset({"posix", "right"})
_SKIPPED_ZONES: Final[frozenset[str]] = frozenset({"localtime", "posixrules", "Factory"})

WEEKDAYS: Final[tuple[str, ...]] = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)

MINUTES_PER_DAY: Final[int] = 1440


class WallStatus(StrEnum):
    """What happened when a wall-clock time was localised in a timezone."""

    EXISTS = "exists"
    NONEXISTENT = "nonexistent"
    AMBIGUOUS = "ambiguous"


class UnknownZoneError(ValueError):
    """Raised when an untrusted timezone string is not a real IANA zone."""

    def __init__(self, name: str) -> None:
        super().__init__(f"unknown timezone: {name!r}")
        self.name = name


def now_utc() -> datetime:
    """Return the current instant as an aware UTC datetime."""
    return datetime.now(UTC)


def wall_clock(day: date, minute_of_day: int = 0) -> datetime:
    """Build a *naive* wall-clock value that is localised immediately.

    Naive datetimes are allowed to exist in exactly one shape: "what the clock
    on the wall says", before a zone has been attached.  Every caller feeds the
    result straight into :func:`localize_wall`, which is the only function that
    turns a wall clock into a real instant.  The ``DTZ001`` suppression is the
    deliberate, narrow exception to the naive-datetime ban that ``ruff``'s DTZ
    rules enforce everywhere else.
    """
    base = datetime(day.year, day.month, day.day)  # noqa: DTZ001 - a wall clock, not an instant
    return base + timedelta(minutes=minute_of_day)


def require_aware(value: datetime, *, what: str = "datetime") -> datetime:
    """Assert that ``value`` is timezone-aware and return it.

    This is the single choke point that keeps naive datetimes out of the
    project.  Call it at every boundary where a datetime enters the system.
    """
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{what} must be timezone-aware (naive datetimes are not allowed)")
    return value


@lru_cache(maxsize=1)
def _zone_names() -> tuple[str, ...]:
    """Return the sorted, user-facing IANA zone names from ``zoneinfo``."""
    try:
        names = available_timezones()
    except ZoneInfoNotFoundError as exc:  # pragma: no cover - broken tzdata
        raise RuntimeError("no IANA timezone database available on this host") from exc
    selected = []
    for name in names:
        if not name:
            continue
        if name in _SKIPPED_ZONES:
            continue
        head, _, _rest = name.partition("/")
        if head in _SKIPPED_PREFIXES:
            continue
        selected.append(name)
    return tuple(sorted(selected))


@lru_cache(maxsize=1)
def _zone_name_set() -> frozenset[str]:
    return frozenset(_zone_names())


def available_zone_names() -> tuple[str, ...]:
    """All IANA zones this host can resolve, sorted."""
    return _zone_names()


def is_known_zone(name: str) -> bool:
    """Return ``True`` when ``name`` is exactly a known IANA zone."""
    return name in _zone_name_set()


@lru_cache(maxsize=8192)
def zone(name: str) -> ZoneInfo:
    """Resolve an untrusted timezone string, rejecting unknown zones.

    There is deliberately no fallback: an unknown zone raises
    :class:`UnknownZoneError` so the caller can answer 422 and name the value.
    """
    if not is_known_zone(name):
        raise UnknownZoneError(name)
    return ZoneInfo(name)


def try_zone(name: str) -> ZoneInfo | None:
    """Resolve a zone, returning ``None`` when it is unknown."""
    try:
        return zone(name)
    except UnknownZoneError:
        return None


def offset_string(delta: timedelta | None) -> str:
    """Format a UTC offset as ``+05:45`` / ``-04:00`` (minute precision)."""
    if delta is None:  # pragma: no cover - aware datetimes always have one
        raise ValueError("cannot format an unknown UTC offset")
    total_minutes = int(delta.total_seconds()) // 60
    sign = "+" if total_minutes >= 0 else "-"
    hours, minutes = divmod(abs(total_minutes), 60)
    return f"{sign}{hours:02d}:{minutes:02d}"


def offset_text(value: datetime) -> str:
    """UTC offset of an aware datetime, e.g. ``+05:30``."""
    return offset_string(require_aware(value).utcoffset())


def offset_seconds(value: datetime) -> int:
    """UTC offset of an aware datetime in whole seconds."""
    delta = require_aware(value).utcoffset()
    return 0 if delta is None else int(delta.total_seconds())


def dst_active(value: datetime) -> bool:
    """Whether daylight saving time is in effect for an aware datetime."""
    return bool(require_aware(value).dst())


def abbreviation(value: datetime) -> str:
    """Zone abbreviation such as ``CET``, ``IST`` or ``+0545``."""
    aware = require_aware(value)
    name = aware.tzname()
    return name if name else offset_text(aware)


def format_instant(value: datetime) -> str:
    """Format an instant as ISO-8601 UTC with a ``Z`` suffix."""
    return require_aware(value).astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def format_with_offset(value: datetime) -> str:
    """Format an aware local datetime with its explicit UTC offset."""
    return require_aware(value).isoformat(timespec="seconds")


def weekday_name(value: datetime) -> str:
    """English weekday name for an aware datetime."""
    return WEEKDAYS[require_aware(value).weekday()]


def localize_wall(wall: datetime, tz: tzinfo) -> tuple[WallStatus, datetime | None]:
    """Attach ``tz`` to a naive wall-clock time, detecting DST edge cases.

    Returns ``(status, aware_datetime)``:

    * ``EXISTS`` — the wall time happens exactly once; ``aware`` is it.
    * ``NONEXISTENT`` — the wall time falls in a DST gap (02:30 on a
      spring-forward day); ``aware`` is ``None`` and callers must skip it
      rather than silently shifting it.
    * ``AMBIGUOUS`` — the wall time happens twice on a fall-back day;
      ``aware`` uses ``fold=0`` (the first occurrence).

    The gap test is a round trip through UTC: if converting the localised
    wall time to UTC and back does not reproduce the same wall clock, the
    time does not exist.  The fold test compares the offsets of ``fold=0``
    and ``fold=1``.
    """
    if wall.tzinfo is not None:
        raise ValueError("localize_wall expects a naive wall-clock datetime")

    first = wall.replace(tzinfo=tz, fold=0)
    second = wall.replace(tzinfo=tz, fold=1)
    round_trip = first.astimezone(UTC).astimezone(tz)
    if round_trip.replace(tzinfo=None) != wall:
        return WallStatus.NONEXISTENT, None
    if first.utcoffset() != second.utcoffset():
        return WallStatus.AMBIGUOUS, first
    return WallStatus.EXISTS, first


def wall_status_of(local: datetime) -> str:
    """Describe how a specific aware local datetime sits in its zone.

    Used for deadline translation, where the instant always exists but its
    local representation may be the first or the second occurrence of an
    ambiguous wall time.
    """
    aware = require_aware(local)
    zone_of_record = aware.tzinfo
    assert zone_of_record is not None  # narrowed by require_aware
    naive = aware.replace(tzinfo=None)
    status, _ = localize_wall(naive, zone_of_record)
    if status is WallStatus.NONEXISTENT:  # pragma: no cover - cannot happen from an instant
        return "nonexistent"
    if status is WallStatus.AMBIGUOUS:
        return "ambiguous-second" if aware.fold == 1 else "ambiguous-first"
    return "exists"


def offset_changes_between(tz: ZoneInfo, start: datetime, end: datetime) -> bool:
    """Whether the UTC offset of ``tz`` differs at two instants."""
    begin = require_aware(start).astimezone(tz).utcoffset()
    finish = require_aware(end).astimezone(tz).utcoffset()
    return begin != finish


def find_offset_transition(tz: tzinfo, start: datetime, end: datetime) -> datetime | None:
    """Locate the instant at which ``tz``'s UTC offset changes, to the minute.

    A bisection over the interval rather than a lookup table: it works for
    half-hour DST shifts (``Australia/Lord_Howe``) and for zones that moved
    their standard offset for political reasons.
    """
    begin = require_aware(start)
    finish = require_aware(end)
    offset_before = begin.astimezone(tz).utcoffset()
    if offset_before == finish.astimezone(tz).utcoffset():
        return None
    # Bisect over whole seconds (tzdata transitions sit on second boundaries),
    # keeping the invariant "low still has the old offset".
    low = int(begin.timestamp())
    high = int(finish.timestamp())
    while low + 1 < high:
        middle = (low + high) // 2
        probe = datetime.fromtimestamp(middle, UTC).astimezone(tz)
        if probe.utcoffset() == offset_before:
            low = middle
        else:
            high = middle
    return datetime.fromtimestamp(high, UTC)


def relative_hint(target: datetime, now: datetime) -> str:
    """Render a human hint such as ``in 3 days`` or ``2 hours ago``.

    Granularity is deliberately coarse: ``now`` under a minute, then minutes,
    then hours, then days.  It is purely presentational — the exact instant is
    always returned alongside it.
    """
    seconds = (require_aware(target) - require_aware(now)).total_seconds()
    magnitude = abs(seconds)
    if magnitude < 60:
        return "now"
    if magnitude < 90 * 60:
        minutes = max(1, round(magnitude / 60))
        return f"in {minutes} minutes" if seconds > 0 else f"{minutes} minutes ago"
    if magnitude < 36 * 3600:
        hours = max(1, round(magnitude / 3600))
        return f"in {hours} hours" if seconds > 0 else f"{hours} hours ago"
    days = max(1, round(magnitude / 86400))
    return f"in {days} days" if seconds > 0 else f"{days} days ago"


def day_start(day: date, tz: ZoneInfo) -> datetime | None:
    """The first existing instant of ``day`` in ``tz``.

    Midnight can be skipped in a few zones (e.g. ``America/Santiago`` when DST
    advances at 00:00), so the search walks forward minute by minute until a
    real instant is found.
    """
    for minute in range(MINUTES_PER_DAY):
        status, aware = localize_wall(wall_clock(day, minute), tz)
        if status is not WallStatus.NONEXISTENT and aware is not None:
            return aware
    return None  # pragma: no cover - no zone skips a whole day


def display_name(zone_name: str) -> str:
    """Human display name for a zone, e.g. ``Berlin (Europe)``."""
    if "/" not in zone_name:
        return zone_name.replace("_", " ")
    region, _, city = zone_name.rpartition("/")
    region_label = region.replace("_", " ")
    return f"{city.replace('_', ' ')} ({region_label})"


def total_minutes_of_day(value: datetime) -> int:
    """Minutes since local midnight for an aware datetime."""
    aware = require_aware(value)
    return aware.hour * 60 + aware.minute


__all__ = [
    "MINUTES_PER_DAY",
    "UTC",
    "WEEKDAYS",
    "UnknownZoneError",
    "WallStatus",
    "abbreviation",
    "available_zone_names",
    "day_start",
    "display_name",
    "dst_active",
    "find_offset_transition",
    "format_instant",
    "format_with_offset",
    "is_known_zone",
    "localize_wall",
    "now_utc",
    "offset_changes_between",
    "offset_seconds",
    "offset_string",
    "offset_text",
    "relative_hint",
    "require_aware",
    "total_minutes_of_day",
    "try_zone",
    "wall_clock",
    "wall_status_of",
    "weekday_name",
    "zone",
]
