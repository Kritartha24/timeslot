"""A tiny Prometheus text exposition — no client library, no dependencies."""

from __future__ import annotations

import threading
import time
from collections import Counter
from typing import Final

CONTENT_TYPE: Final[str] = "text/plain; version=0.0.4; charset=utf-8"

#: Route labels are constrained so a hostile path cannot explode cardinality.
KNOWN_ROUTES: Final[frozenset[str]] = frozenset(
    {
        "/",
        "/api/v1/timezones",
        "/api/v1/plan",
        "/api/v1/at",
        "/api/v1/ics",
        "/healthz",
        "/metrics",
        "/openapi.json",
        "/robots.txt",
        "/favicon.ico",
        "/other",
    }
)


def route_label(path: str) -> str:
    """Map a request path onto a bounded label set."""
    return path if path in KNOWN_ROUTES else "/other"


class Metrics:
    """Process-wide counters rendered on demand."""

    def __init__(self, *, version: str) -> None:
        self.version = version
        self.started_monotonic = time.monotonic()
        self._lock = threading.Lock()
        self._requests: Counter[tuple[str, str, str]] = Counter()
        self._durations: Counter[str] = Counter()
        self._duration_sums: dict[str, float] = {}
        self._counters: Counter[str] = Counter()

    def observe(self, *, method: str, route: str, status: int, seconds: float) -> None:
        """Record one completed request."""
        with self._lock:
            self._requests[(method, route, str(status))] += 1
            self._durations[route] += 1
            self._duration_sums[route] = self._duration_sums.get(route, 0.0) + seconds

    def increment(self, name: str, amount: int = 1) -> None:
        """Increment a named counter."""
        with self._lock:
            self._counters[name] += amount

    def value(self, name: str) -> int:
        """Current value of a named counter (used by tests)."""
        with self._lock:
            return self._counters[name]

    def reset(self) -> None:
        """Clear all counters (used by tests)."""
        with self._lock:
            self._requests.clear()
            self._durations.clear()
            self._duration_sums.clear()
            self._counters.clear()
            self.started_monotonic = time.monotonic()

    def render(self) -> str:
        """Render the current counters in Prometheus text format."""
        with self._lock:
            requests = dict(self._requests)
            durations = dict(self._durations)
            duration_sums = dict(self._duration_sums)
            counters = dict(self._counters)
            uptime = time.monotonic() - self.started_monotonic

        lines: list[str] = [
            "# HELP timeslot_info Build information.",
            "# TYPE timeslot_info gauge",
            f'timeslot_info{{version="{self.version}"}} 1',
            "# HELP timeslot_uptime_seconds Seconds since this process started serving.",
            "# TYPE timeslot_uptime_seconds gauge",
            f"timeslot_uptime_seconds {uptime:.3f}",
            "# HELP timeslot_requests_total HTTP requests handled, by route and status.",
            "# TYPE timeslot_requests_total counter",
        ]
        for (method, route, status), count in sorted(requests.items()):
            lines.append(
                f'timeslot_requests_total{{method="{method}",route="{route}",status="{status}"}} {count}'
            )
        lines.extend(
            [
                "# HELP timeslot_request_duration_seconds_sum Total request time by route.",
                "# TYPE timeslot_request_duration_seconds_sum counter",
            ]
        )
        for route, total in sorted(duration_sums.items()):
            lines.append(f'timeslot_request_duration_seconds_sum{{route="{route}"}} {total:.6f}')
        lines.extend(
            [
                "# HELP timeslot_request_duration_seconds_count Requests timed by route.",
                "# TYPE timeslot_request_duration_seconds_count counter",
            ]
        )
        for route, count in sorted(durations.items()):
            lines.append(f'timeslot_request_duration_seconds_count{{route="{route}"}} {count}')
        for name, description in sorted(_COUNTER_HELP.items()):
            lines.append(f"# HELP {name} {description}")
            lines.append(f"# TYPE {name} counter")
            lines.append(f"{name} {counters.get(name, 0)}")
        return "\n".join(lines) + "\n"


_COUNTER_HELP: Final[dict[str, str]] = {
    "timeslot_plans_total": "Planner grids built.",
    "timeslot_deadlines_total": "Deadline translations rendered.",
    "timeslot_ics_total": "Calendar files generated.",
    "timeslot_rate_limited_total": "Requests rejected by the per-client token bucket.",
    "timeslot_global_cap_total": "Requests rejected by the global daily cap.",
    "timeslot_rejected_total": "Requests rejected with a 4xx response.",
}
