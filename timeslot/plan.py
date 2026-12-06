"""Grid construction and slot ranking.

The grid is built from **wall-clock rows in the view timezone** and absolute
instants underneath:

* For every day of the window and every ``slot_minutes`` step, the naive
  wall-clock time is localised in the view timezone.  This is where DST bugs
  live, and it is handled explicitly: a wall time in a spring-forward gap is
  reported as ``nonexistent`` and skipped (never shifted), and a fall-back wall
  time is reported as ``ambiguous`` with ``fold=0``.
* Each surviving slot is then converted to every participant's zone via
  :mod:`zoneinfo`.  Because the conversion starts from a real instant, a
  participant can never receive a nonexistent local time; what *can* differ is
  their DST flag and UTC offset, which is exactly what makes a US/EU/Australia
  grid correct on the same calendar day.

Ranking is a total order, so repeated requests return byte-identical ordering:
``(participants in working hours) DESC``, then ``awkwardness ASC`` (sum of
minutes each participant's local time sits outside the fixed 09:00-17:00 band),
then earliest start.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from timeslot.errors import invalid
from timeslot.model import Participant
from timeslot.timeutil import (
    MINUTES_PER_DAY,
    UTC,
    WallStatus,
    abbreviation,
    day_start,
    dst_active,
    find_offset_transition,
    format_instant,
    format_with_offset,
    localize_wall,
    offset_changes_between,
    offset_seconds,
    offset_string,
    require_aware,
    wall_clock,
    weekday_name,
    zone,
)

#: Aware sentinel timestamp given to wall times that do not exist.  Nonexistent
#: slots are excluded from ranking, so this value is never compared as a
#: scheduling candidate; it only keeps the JSON sortable.
GAP_SENTINEL = UTC

#: The "human-friendly" band used for the awkwardness tie-break.  It is fixed
#: on purpose: a slot at 09:00-17:00 everywhere is pleasant regardless of the
#: individual working-hour windows.
COMFORT_START_MINUTE = 9 * 60
COMFORT_END_MINUTE = 17 * 60

#: How many ranked slots the API returns.
BEST_SLOT_LIMIT = 10


@dataclass(frozen=True, slots=True)
class ParticipantView:
    """A participant resolved at one instant."""

    label: str
    timezone: str
    local: datetime
    offset: str
    offset_seconds: int
    dst: bool
    abbreviation: str
    in_working_hours: bool
    minutes_outside_working_hours: int
    minutes_outside_comfort: int

    def to_dict(self) -> dict[str, Any]:
        """Compact JSON form for the per-slot participant list."""
        return {
            "label": self.label,
            "timezone": self.timezone,
            "local_time": self.local.strftime("%H:%M"),
            "local_date": self.local.date().isoformat(),
            "local": format_with_offset(self.local),
            "weekday": weekday_name(self.local),
            "utc_offset": self.offset,
            "utc_offset_seconds": self.offset_seconds,
            "dst": self.dst,
            "abbreviation": self.abbreviation,
            "in_working_hours": self.in_working_hours,
            "minutes_outside_working_hours": self.minutes_outside_working_hours,
            "minutes_outside_comfort": self.minutes_outside_comfort,
        }


@dataclass(frozen=True, slots=True)
class Slot:
    """One grid cell: an instant plus every participant's local reading."""

    day_index: int
    minute_of_day: int
    start: datetime
    end: datetime
    wall: datetime | None
    status: WallStatus
    fold: int
    people: tuple[ParticipantView, ...]
    in_hours: int
    awkwardness: int

    @property
    def serial(self) -> str:
        """Sortable tie-break key: earliest start wins, ties broken by position."""
        return format_instant(self.start)

    def to_dict(self, *, rank: int | None = None) -> dict[str, Any]:
        """Full JSON form of a slot."""
        payload: dict[str, Any] = {
            "start": format_instant(self.start),
            "end": format_instant(self.end),
            "status": self.status.value,
            "fold": self.fold,
            "day_index": self.day_index,
            "minute_of_day": self.minute_of_day,
            "local_start": format_with_offset(self.wall) if self.wall is not None else None,
            "in_hours_count": self.in_hours,
            "awkwardness_minutes": self.awkwardness,
            "participants": [person.to_dict() for person in self.people],
        }
        if rank is not None:
            payload["rank"] = rank
        return payload


@dataclass(frozen=True, slots=True)
class DayColumn:
    """One day of the grid (a calendar day in the view timezone)."""

    index: int
    day: date
    weekday: str
    transitions: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        """JSON form of a day column."""
        return {
            "date": self.day.isoformat(),
            "weekday": self.weekday,
            "short": self.day.strftime("%a %d %b"),
            "dst_transitions": list(self.transitions),
        }


@dataclass(frozen=True, slots=True)
class ParticipantMeta:
    """Participant metadata resolved against the first slot of the window."""

    participant: Participant
    offset: str
    offset_seconds: int
    dst: bool
    abbreviation: str
    transitions: tuple[dict[str, str], ...]

    def to_dict(self) -> dict[str, Any]:
        """JSON form of participant metadata."""
        return {
            **self.participant.to_dict(),
            "utc_offset": self.offset,
            "utc_offset_seconds": self.offset_seconds,
            "dst": self.dst,
            "abbreviation": self.abbreviation,
            "dst_transitions": list(self.transitions),
        }


@dataclass(frozen=True, slots=True)
class PlanWindow:
    """A fully normalised planner request."""

    participants: tuple[Participant, ...]
    days: int
    slot_minutes: int
    view_timezone: str
    start_date: date

    def validate(self, *, max_days: int) -> None:
        """Reject impossible windows with messages that name the field."""
        if not 1 <= self.days <= max_days:
            raise invalid(
                f"days must be between 1 and {max_days}",
                code="invalid_days",
                detail={"field": "days", "value": self.days, "max": max_days},
            )
        if not 5 <= self.slot_minutes <= MINUTES_PER_DAY:
            raise invalid(
                "slot_minutes must be between 5 and 1440",
                code="invalid_slot_minutes",
                detail={"field": "slot_minutes", "value": self.slot_minutes},
            )
        if MINUTES_PER_DAY % self.slot_minutes != 0:
            raise invalid(
                "slot_minutes must divide 1440 evenly (e.g. 15, 20, 30, 60)",
                code="invalid_slot_minutes",
                detail={"field": "slot_minutes", "value": self.slot_minutes},
            )


@dataclass(frozen=True, slots=True)
class PlanResult:
    """Everything the API and the HTML renderer need for one plan."""

    window: PlanWindow
    columns: tuple[DayColumn, ...]
    rows: tuple[int, ...]
    slots: tuple[Slot, ...]
    matrix: tuple[tuple[int, ...], ...]
    best: tuple[Slot, ...]
    participant_meta: tuple[ParticipantMeta, ...]
    warnings: tuple[dict[str, Any], ...]
    generated_at: datetime

    @property
    def max_in_hours(self) -> int:
        """Largest number of participants simultaneously in working hours."""
        return max(
            (slot.in_hours for slot in self.slots if slot.status is not WallStatus.NONEXISTENT),
            default=0,
        )

    def slot_at(self, day_index: int, minute_of_day: int) -> Slot | None:
        """Look up a slot by grid coordinates."""
        for slot in self.slots:
            if slot.day_index == day_index and slot.minute_of_day == minute_of_day:
                return slot
        return None

    def to_dict(self) -> dict[str, Any]:
        """Full JSON payload for ``/api/v1/plan``."""
        return {
            "generated_at": format_instant(self.generated_at),
            "view_timezone": self.window.view_timezone,
            "start_date": self.window.start_date.isoformat(),
            "days": self.window.days,
            "slot_minutes": self.window.slot_minutes,
            "participants": [meta.to_dict() for meta in self.participant_meta],
            "grid": {
                "columns": [column.to_dict() for column in self.columns],
                "rows": [
                    {"minute_of_day": minute, "label": f"{minute // 60:02d}:{minute % 60:02d}"}
                    for minute in self.rows
                ],
                "matrix": [list(row) for row in self.matrix],
                "cell_note": (
                    "matrix[row][column] is the number of participants in working hours; "
                    "-1 marks a wall-clock time that does not exist (DST spring-forward)"
                ),
            },
            "max_in_hours": self.max_in_hours,
            "best": [slot.to_dict(rank=index + 1) for index, slot in enumerate(self.best)],
            "slots": [slot.to_dict() for slot in self.slots],
            "warnings": list(self.warnings),
        }


def _comfort_outside(local: datetime, slot_minutes: int) -> int:
    """Minutes of a slot outside the fixed 09:00-17:00 comfort band."""
    start_minute = local.hour * 60 + local.minute
    end_minute = start_minute + slot_minutes
    overlap = max(0, min(end_minute, COMFORT_END_MINUTE) - max(start_minute, COMFORT_START_MINUTE))
    return slot_minutes - overlap


def _work_outside(participant: Participant, local: datetime, slot_minutes: int) -> int:
    """Minutes of a slot outside the participant's own working hours."""
    start_minute = local.hour * 60 + local.minute
    return slot_minutes - participant.work.overlap_minutes(start_minute, start_minute + slot_minutes)


def build_plan(window: PlanWindow, *, now: datetime) -> PlanResult:
    """Build the grid, the ranking and the DST warnings for one window."""
    require_aware(now, what="now")
    view_zone = zone(window.view_timezone)
    slot_minutes = window.slot_minutes
    offsets = range(0, MINUTES_PER_DAY - slot_minutes + 1, slot_minutes)

    dates = [window.start_date + timedelta(days=index) for index in range(window.days)]
    starts = [_localise_day_start(day, view_zone) for day in dates]
    # Each day ends where the next one begins (which is not always 24h away:
    # a spring-forward day is 23 hours long and a fall-back day is 25).
    ends = [*starts[1:], starts[-1] + timedelta(days=1)]

    columns: list[DayColumn] = []
    day_instants: list[tuple[datetime, datetime]] = []
    for index, day in enumerate(dates):
        start_instant, end_instant = starts[index], ends[index]
        day_instants.append((start_instant, end_instant))
        transitions = tuple(
            participant.label
            for participant in window.participants
            if offset_changes_between(zone(participant.timezone), start_instant, end_instant)
        )
        columns.append(
            DayColumn(
                index=index,
                day=day,
                weekday=weekday_name(start_instant),
                transitions=transitions,
            )
        )

    slots: list[Slot] = []
    matrix: list[list[int]] = [[] for _ in offsets]
    ambiguous: list[Slot] = []
    nonexistent: list[Slot] = []

    for day_index, column in enumerate(columns):
        for row_index, offset in enumerate(offsets):
            wall_naive = wall_clock(column.day, offset)
            status, wall = localize_wall(wall_naive, view_zone)
            if status is WallStatus.NONEXISTENT or wall is None:
                # The local clock jumped over this wall time: mark it, skip it.
                start = wall_naive.replace(tzinfo=GAP_SENTINEL)
                gap_slot = Slot(
                    day_index=day_index,
                    minute_of_day=offset,
                    start=start,
                    end=start + timedelta(minutes=slot_minutes),
                    wall=None,
                    status=WallStatus.NONEXISTENT,
                    fold=0,
                    people=(),
                    in_hours=0,
                    awkwardness=slot_minutes * len(window.participants),
                )
                slots.append(gap_slot)
                nonexistent.append(gap_slot)
                matrix[row_index].append(-1)
                continue

            start = wall
            end = start + timedelta(minutes=slot_minutes)
            people = tuple(
                _view_participant(participant, start, slot_minutes)
                for participant in window.participants
            )
            slot = Slot(
                day_index=day_index,
                minute_of_day=offset,
                start=start,
                end=end,
                wall=wall,
                status=status,
                fold=start.fold,
                people=people,
                in_hours=sum(1 for person in people if person.in_working_hours),
                awkwardness=sum(person.minutes_outside_comfort for person in people),
            )
            slots.append(slot)
            if status is WallStatus.AMBIGUOUS:
                ambiguous.append(slot)
            matrix[row_index].append(slot.in_hours)

    rankable = [slot for slot in slots if slot.status is not WallStatus.NONEXISTENT]
    ranked = sorted(rankable, key=lambda slot: (-slot.in_hours, slot.awkwardness, slot.serial))
    best = tuple(ranked[:BEST_SLOT_LIMIT])

    meta = tuple(_participant_meta(participant, day_instants) for participant in window.participants)
    result = PlanResult(
        window=window,
        columns=tuple(columns),
        rows=tuple(offsets),
        slots=tuple(slots),
        matrix=tuple(tuple(row) for row in matrix),
        best=best,
        participant_meta=meta,
        warnings=(),
        generated_at=now,
    )
    return PlanResult(
        window=result.window,
        columns=result.columns,
        rows=result.rows,
        slots=result.slots,
        matrix=result.matrix,
        best=result.best,
        participant_meta=result.participant_meta,
        warnings=_warnings(result, ambiguous, nonexistent),
        generated_at=result.generated_at,
    )


def _localise_day_start(day: date, view_zone: ZoneInfo) -> datetime:
    """First existing instant of ``day`` in the view timezone."""
    instant = day_start(day, view_zone)
    if instant is None:  # pragma: no cover - defensive
        raise invalid("cannot resolve the start of the requested day in the view timezone")
    return instant


def _view_participant(participant: Participant, instant: datetime, slot_minutes: int) -> ParticipantView:
    """Resolve one participant's local view of an instant."""
    local = instant.astimezone(zone(participant.timezone))
    start_minute = local.hour * 60 + local.minute
    return ParticipantView(
        label=participant.label,
        timezone=participant.timezone,
        local=local,
        offset=offset_string(local.utcoffset()),
        offset_seconds=offset_seconds(local),
        dst=dst_active(local),
        abbreviation=abbreviation(local),
        in_working_hours=participant.work.contains(start_minute),
        minutes_outside_working_hours=_work_outside(participant, local, slot_minutes),
        minutes_outside_comfort=_comfort_outside(local, slot_minutes),
    )


def _participant_meta(
    participant: Participant, day_instants: list[tuple[datetime, datetime]]
) -> ParticipantMeta:
    """Resolve participant metadata and the DST transitions inside the window.

    A transition is recorded against the *grid day* (the view-timezone calendar
    day) on which the participant's offset changes, which is what a reader of
    the grid is looking at.
    """
    participant_zone = zone(participant.timezone)
    reference = day_instants[0][0].astimezone(participant_zone)
    transitions: list[dict[str, str]] = []
    for start_instant, end_instant in day_instants:
        before = start_instant.astimezone(participant_zone)
        after = end_instant.astimezone(participant_zone)
        if before.utcoffset() == after.utcoffset():
            continue
        moment = find_offset_transition(participant_zone, start_instant, end_instant)
        if moment is None:  # pragma: no cover - offsets differ, so it exists
            continue
        local_moment = moment.astimezone(participant_zone)
        transitions.append(
            {
                "date": local_moment.date().isoformat(),
                "from": offset_string(before.utcoffset()),
                "to": offset_string(after.utcoffset()),
                "at": format_instant(moment),
            }
        )
    return ParticipantMeta(
        participant=participant,
        offset=offset_string(reference.utcoffset()),
        offset_seconds=offset_seconds(reference),
        dst=dst_active(reference),
        abbreviation=abbreviation(reference),
        transitions=tuple(transitions),
    )


def _warnings(
    result: PlanResult, ambiguous: list[Slot], nonexistent: list[Slot]
) -> tuple[dict[str, Any], ...]:
    """Collect the DST and scheduling warnings for a plan."""
    warnings: list[dict[str, Any]] = []
    if nonexistent:
        warnings.append(
            {
                "code": "dst_nonexistent_slots",
                "message": (
                    f"{len(nonexistent)} wall-clock slot(s) in {result.window.view_timezone} do not exist "
                    "(DST spring-forward); they are marked 'nonexistent' and excluded from ranking"
                ),
                "count": len(nonexistent),
                "examples": [format_instant(slot.start) for slot in nonexistent[:3]],
            }
        )
    if ambiguous:
        warnings.append(
            {
                "code": "dst_ambiguous_slots",
                "message": (
                    f"{len(ambiguous)} wall-clock slot(s) in {result.window.view_timezone} occur twice "
                    "(DST fall-back); fold=0 (the first occurrence) is used"
                ),
                "count": len(ambiguous),
                "examples": [format_instant(slot.start) for slot in ambiguous[:3]],
            }
        )
    total = len(result.window.participants)
    if total and result.max_in_hours < total:
        warnings.append(
            {
                "code": "no_common_working_hours",
                "message": (
                    "no slot has every participant inside working hours; the ranked list shows the "
                    "least awkward overlap"
                ),
                "max_in_hours": result.max_in_hours,
                "participants": total,
            }
        )
    for meta in result.participant_meta:
        for transition in meta.transitions:
            warnings.append(
                {
                    "code": "dst_transition",
                    "message": (
                        f"{meta.participant.label} moves from {transition['from']} to {transition['to']} "
                        f"on {transition['date']}"
                    ),
                    "participant": meta.participant.label,
                    "timezone": meta.participant.timezone,
                    **transition,
                }
            )
    return tuple(warnings)
