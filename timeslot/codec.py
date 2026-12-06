"""The share-link codec.

Everything the UI shows is encoded in the query string, so this module is the
single source of truth for both the HTML links and the ``/api/v1`` endpoints::

    ?p=Berlin,Europe/Berlin,9-17;New+York,America/New_York,8-16

Field order inside an entry is ``label,timezone,working_hours``; entries are
separated by ``;`` and fields by ``,``.  Spaces in labels become ``+`` (the
usual query-string convention) and any character that would collide with the
separators is percent-encoded, which keeps labels such as ``Ops, EU; core``
intact and makes the whole value safe for standard query parsers.

Canonical form is what an ETag is computed from, so decoding and re-encoding
must be byte-stable; ``tests/test_codec.py`` asserts that.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from urllib.parse import quote, quote_plus, unquote, unquote_plus

from timeslot.errors import invalid
from timeslot.model import LABEL_MAX_LENGTH, Participant, WorkingHours, clean_label, clean_zone

ENTRY_SEPARATOR = ";"
FIELD_SEPARATOR = ","


@dataclass(frozen=True, slots=True)
class QueryShape:
    """The canonical, fully-normalised query for a planner view."""

    participants: tuple[Participant, ...]
    days: int
    slot_minutes: int
    view_timezone: str
    start_date: date | None

    def canonical_query(self, *, defaults_days: int, defaults_slot: int) -> str:
        """Render the compact canonical query string (no leading ``?``)."""
        parts = [f"p={encode_participants(self.participants)}"]
        if self.days != defaults_days:
            parts.append(f"days={self.days}")
        if self.slot_minutes != defaults_slot:
            parts.append(f"slot={self.slot_minutes}")
        if self.view_timezone != "UTC":
            parts.append(f"tz={quote(self.view_timezone, safe='/')}")
        if self.start_date is not None:
            parts.append(f"start={self.start_date.isoformat()}")
        return "&".join(parts)

    def canonical_link(self, *, defaults_days: int, defaults_slot: int) -> str:
        """Canonical share link, usable from the browser."""
        return "/?" + self.canonical_query(defaults_days=defaults_days, defaults_slot=defaults_slot)

    def fingerprint(self, *, defaults_days: int, defaults_slot: int) -> str:
        """Stable short hash of the canonical query (used for ETags)."""
        canonical = self.canonical_query(defaults_days=defaults_days, defaults_slot=defaults_slot)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]


def encode_label(label: str) -> str:
    """Percent-encode a label with ``+`` for spaces."""
    return quote_plus(label, safe="")


def encode_zone(name: str) -> str:
    """Percent-encode a zone, leaving ``/`` readable and escaping ``+``."""
    return quote(name, safe="/")


def encode_participant(participant: Participant) -> str:
    """Encode one participant entry."""
    return FIELD_SEPARATOR.join(
        (encode_label(participant.label), encode_zone(participant.timezone), participant.work.to_param())
    )


def encode_participants(participants: Iterable[Participant]) -> str:
    """Encode a participant list into the ``p=`` value."""
    return ENTRY_SEPARATOR.join(encode_participant(p) for p in participants)


def decode_participants(raw: str, *, max_participants: int) -> tuple[Participant, ...]:
    """Parse the ``p=`` value into participants, rejecting anything invalid.

    The value is parsed from its raw (still percent-encoded) form so that the
    separators are unambiguous; only the individual fields are percent-decoded.
    """
    text = raw.strip()
    if not text:
        return ()
    entries = [entry for entry in text.split(ENTRY_SEPARATOR) if entry.strip()]
    if len(entries) > max_participants:
        raise invalid(
            f"too many participants: {len(entries)} supplied, at most {max_participants} allowed",
            code="too_many_participants",
            detail={"count": len(entries), "max_participants": max_participants},
        )
    participants = []
    for index, entry in enumerate(entries):
        fields = entry.split(FIELD_SEPARATOR)
        if len(fields) != 3:
            raise invalid(
                f"participant {index + 1}: expected 'label,timezone,start-end' "
                f"but got {len(fields)} field(s)",
                code="malformed_participant",
                detail={"index": index, "max_label_length": LABEL_MAX_LENGTH},
            )
        raw_label, raw_zone, raw_hours = fields
        label = clean_label(unquote_plus(raw_label), index=index)
        timezone = clean_zone(unquote(raw_zone).strip(), what="timezone")
        work = WorkingHours.parse(unquote(raw_hours), field="working_hours")
        participants.append(Participant(label=label, timezone=timezone, work=work))
    return tuple(participants)


def parse_raw_query(raw: str) -> dict[str, list[str]]:
    """Split a raw query string into raw (undecoded) values per key.

    Starlette hands us the exact bytes from the request line, and decoding them
    ourselves keeps the ``p`` value byte-stable (``parse_qsl`` would turn a
    label's ``+`` into a space before we get to look at it).
    """
    text = raw[1:] if raw.startswith("?") else raw
    if not text:
        return {}
    pairs: dict[str, list[str]] = {}
    for chunk in text.split("&"):
        if not chunk:
            continue
        key, _, value = chunk.partition("=")
        pairs.setdefault(unquote(key), []).append(value)
    return pairs


def first_raw(params: Mapping[str, Sequence[str]], key: str) -> str | None:
    """First raw value for ``key``, or ``None``."""
    values = params.get(key)
    if not values:
        return None
    return values[0]


def first_text(params: Mapping[str, Sequence[str]], key: str) -> str | None:
    """First decoded value for ``key``, or ``None``."""
    raw = first_raw(params, key)
    return None if raw is None else unquote_plus(raw).strip()


def all_text(params: Mapping[str, Sequence[str]], key: str) -> list[str]:
    """All decoded values for ``key``."""
    return [unquote_plus(value).strip() for value in params.get(key, [])]


def parse_hours_field(start: str | None, end: str | None, *, index: int) -> WorkingHours:
    """Build working hours from the two form fields (``ws``/``we``)."""
    start_text = (start or "").strip() or "9"
    end_text = (end or "").strip() or "17"
    return WorkingHours.parse(f"{start_text}-{end_text}", field=f"working_hours[{index}]")
