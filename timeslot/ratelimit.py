"""In-memory rate limiting: per-client token buckets plus a global daily cap.

This is the only mutable process-wide state in TimeSlot, and it is *not* user
state: buckets hold a token count and a timestamp, expire after an hour of
silence, and are never written anywhere.  Losing them on redeploy costs nothing.

The limiter is deliberately per-process.  With several workers or instances each
process gets its own bucket set; see the README for the trade-off.
"""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from timeslot.timeutil import UTC

#: Buckets idle for this long are dropped during pruning.
_IDLE_SECONDS = 3600.0
#: Prune when the table grows past this many clients.
_PRUNE_THRESHOLD = 20_000


@dataclass(frozen=True, slots=True)
class Decision:
    """The outcome of a rate-limit check."""

    allowed: bool
    limit: int
    remaining: int
    retry_after: int
    reset_after: int
    reason: str


class RateLimiter:
    """Token bucket per key with an additional process-wide daily ceiling."""

    def __init__(
        self,
        *,
        burst: int,
        refill_per_hour: int,
        global_daily_cap: int,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.burst = max(1, burst)
        self.refill_per_second = max(1, refill_per_hour) / 3600.0
        self.global_daily_cap = max(1, global_daily_cap)
        self._clock = clock
        self._wall_clock = wall_clock
        self._lock = threading.Lock()
        self._buckets: dict[str, tuple[float, float]] = {}
        self._day: date = self._wall_clock().date()
        self._day_count = 0
        self.rate_limited_total = 0
        self.global_limited_total = 0

    def _roll_day(self) -> None:
        today = self._wall_clock().date()
        if today != self._day:
            self._day = today
            self._day_count = 0

    def _global_exhausted(self) -> bool:
        self._roll_day()
        return self._day_count >= self.global_daily_cap

    def _seconds_until_tomorrow(self) -> int:
        now = self._wall_clock()
        tomorrow = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), tzinfo=UTC)
        return max(1, int((tomorrow - now).total_seconds()))

    def check(self, key: str) -> Decision:
        """Consume a token for ``key`` and report what the caller may do next."""
        with self._lock:
            now = self._clock()
            if self._global_exhausted():
                self.global_limited_total += 1
                return Decision(
                    allowed=False,
                    limit=self.burst,
                    remaining=0,
                    retry_after=self._seconds_until_tomorrow(),
                    reset_after=self._seconds_until_tomorrow(),
                    reason="global_daily_cap",
                )
            tokens, last = self._buckets.get(key, (float(self.burst), now))
            tokens = min(float(self.burst), tokens + (now - last) * self.refill_per_second)
            if tokens < 1.0:
                missing = 1.0 - tokens
                retry_after = max(1, int(missing / self.refill_per_second + 0.999))
                self._buckets[key] = (tokens, now)
                self.rate_limited_total += 1
                return Decision(
                    allowed=False,
                    limit=self.burst,
                    remaining=0,
                    retry_after=retry_after,
                    reset_after=retry_after,
                    reason="client_token_bucket",
                )
            tokens -= 1.0
            self._buckets[key] = (tokens, now)
            self._day_count += 1
            if len(self._buckets) > _PRUNE_THRESHOLD:
                self._prune(now)
            reset_after = math.ceil((self.burst - tokens) / self.refill_per_second)
            return Decision(
                allowed=True,
                limit=self.burst,
                remaining=int(tokens),
                retry_after=0,
                reset_after=max(0, reset_after),
                reason="ok",
            )

    def _prune(self, now: float) -> None:
        stale = [key for key, (_, last) in self._buckets.items() if now - last > _IDLE_SECONDS]
        for key in stale:
            del self._buckets[key]

    def reset(self) -> None:
        """Drop all buckets and counters (used by tests and after config edits)."""
        with self._lock:
            self._buckets.clear()
            self._day = self._wall_clock().date()
            self._day_count = 0
            self.rate_limited_total = 0
            self.global_limited_total = 0
