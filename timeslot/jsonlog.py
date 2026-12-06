"""Structured JSON logs on stdout.

One JSON object per line, no third-party formatter, no file handlers.  Log
records deliberately never contain participant labels or the raw query string:
those carry user-supplied names.  Counts and outcome codes are logged instead.
"""

from __future__ import annotations

import json
import logging
import sys
from typing import Any, Final

from timeslot.timeutil import format_instant, now_utc

_LEVELS: Final[dict[str, int]] = {"debug": 10, "info": 20, "warning": 30, "error": 40, "critical": 50}
_min_level = 20


def configure(level: str) -> None:
    """Set the minimum level that will be written."""
    global _min_level
    _min_level = _LEVELS.get(level.strip().lower(), 20)


def log(level: str, event: str, **fields: Any) -> None:
    """Write one structured record to stdout."""
    numeric = _LEVELS.get(level, 20)
    if numeric < _min_level:
        return
    record: dict[str, Any] = {"ts": format_instant(now_utc()), "level": level, "event": event}
    for key, value in fields.items():
        if value is not None:
            record[key] = value
    try:
        sys.stdout.write(json.dumps(record, separators=(",", ":"), default=str) + "\n")
        sys.stdout.flush()
    except (BrokenPipeError, ValueError):  # pragma: no cover - stdout closed
        pass


class _JsonHandler(logging.Handler):
    """Forward standard-library log records into the JSON stream."""

    def emit(self, record: logging.LogRecord) -> None:
        log(
            record.levelname.lower(),
            "server",
            logger=record.name,
            message=record.getMessage(),
        )


def install_server_logging() -> None:
    """Make Uvicorn's own loggers emit JSON lines instead of plain text.

    Called from the lifespan hook, after Uvicorn has configured its logging but
    before it starts accepting requests, so stdout stays one JSON object per
    line for the whole life of the process.
    """
    handler = _JsonHandler()
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        server_logger = logging.getLogger(name)
        server_logger.handlers = [handler]
        server_logger.propagate = False


def info(event: str, **fields: Any) -> None:
    """Convenience wrapper for info-level records."""
    log("info", event, **fields)


def warning(event: str, **fields: Any) -> None:
    """Convenience wrapper for warning-level records."""
    log("warning", event, **fields)


def error(event: str, **fields: Any) -> None:
    """Convenience wrapper for error-level records."""
    log("error", event, **fields)
