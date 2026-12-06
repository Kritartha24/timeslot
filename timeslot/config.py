"""Runtime configuration, read once from the environment at import time.

Every limit that a deployment might want to tune is an environment variable so
that the same code runs unchanged on Render, in Docker, or on a laptop.  See
``.env.example`` for the documented set.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Final


def _env_int(name: str, default: int, *, minimum: int, maximum: int) -> int:
    """Read an integer environment variable, clamped to ``[minimum, maximum]``.

    Unparseable values fall back to ``default`` instead of crashing the boot:
    a misconfigured limit must never take the service offline.
    """
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        return default
    return max(minimum, min(maximum, value))


def _env_bool(name: str, default: bool) -> bool:
    """Read a boolean environment variable (``1/true/yes/on`` are true)."""
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True, slots=True)
class Settings:
    """Immutable process configuration."""

    max_participants: int
    max_url_length: int
    default_days: int
    max_days: int
    default_slot_minutes: int
    max_body_bytes: int
    rate_burst: int
    rate_refill_per_hour: int
    global_daily_cap: int
    trust_proxy_header: bool
    log_level: str
    version: str

    @property
    def rate_refill_seconds(self) -> float:
        """Seconds between token refills for a single client."""
        per_hour = max(1, self.rate_refill_per_hour)
        return 3600.0 / per_hour


def load_settings() -> Settings:
    """Build :class:`Settings` from the current environment."""
    from timeslot import __version__

    default_slot = _env_int("DEFAULT_SLOT_MINUTES", 30, minimum=5, maximum=240)
    if 1440 % default_slot != 0:
        default_slot = 30
    return Settings(
        max_participants=_env_int("MAX_PARTICIPANTS", 12, minimum=1, maximum=64),
        max_url_length=_env_int("MAX_URL_LENGTH", 2000, minimum=256, maximum=16384),
        default_days=_env_int("DEFAULT_DAYS", 7, minimum=1, maximum=14),
        max_days=_env_int("MAX_DAYS", 14, minimum=1, maximum=31),
        default_slot_minutes=default_slot,
        max_body_bytes=_env_int("MAX_BODY_BYTES", 65536, minimum=1024, maximum=1048576),
        rate_burst=_env_int("RATE_LIMIT_BURST", 30, minimum=1, maximum=100000),
        rate_refill_per_hour=_env_int("RATE_LIMIT_REFILL_PER_HOUR", 300, minimum=1, maximum=1000000),
        global_daily_cap=_env_int("GLOBAL_DAILY_CAP", 100_000, minimum=1, maximum=100_000_000),
        trust_proxy_header=_env_bool(
            "TRUST_PROXY_HEADER", _env_bool("RENDER", False)
        ),
        log_level=os.environ.get("LOG_LEVEL", "info").strip().lower() or "info",
        version=__version__,
    )


SETTINGS: Final[Settings] = load_settings()
