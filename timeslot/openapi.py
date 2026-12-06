"""A hand-written OpenAPI 3.1 document.

FastAPI's generated schema only describes declared parameters, and this service
reads its canonical query string itself (labels may contain separators, so the
raw value matters).  Writing the document out keeps the spec exact and keeps
``/openapi.json`` cheap to serve.
"""

from __future__ import annotations

from typing import Any, Final

from timeslot.config import Settings

PARTICIPANT_QUERY_DESCRIPTION: Final[str] = (
    "Participants, `label,timezone,start-end` joined by `;`. Example: "
    "`Berlin,Europe/Berlin,9-17;New+York,America/New_York,8-16`. Spaces in labels cost as `+`; "
    "commas and semicolons inside labels are percent-encoded."
)


def _participant_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "required": ["timezone"],
        "additionalProperties": False,
        "properties": {
            "label": {"type": "string", "maxLength": 48, "description": "Display name; escaped when rendered."},
            "timezone": {
                "type": "string",
                "description": "IANA zone name, validated against zoneinfo. Unknown zones are rejected.",
            },
            "work_start": {"type": "string", "description": "Local start, inclusive. E.g. `09:00`. Default `09:00`."},
            "work_end": {"type": "string", "description": "Local end, exclusive. E.g. `17:00`. Default `17:00`."},
            "hours": {"type": "string", "description": "Alternative compact form, e.g. `9-17`."},
        },
    }


def _slot_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "description": "One slot. `status` is `exists`, `ambiguous` (fall-back hour, first occurrence used) or `nonexistent` (spring-forward gap: skipped, `people` is empty).",
        "properties": {
            "start": {"type": "string", "format": "date-time", "description": "ISO-8601 UTC instant, always with an offset."},
            "end": {"type": "string", "format": "date-time"},
            "status": {"type": "string", "enum": ["exists", "ambiguous", "nonexistent"]},
            "fold": {"type": "integer", "description": "`0` for the first occurrence of an ambiguous wall time."},
            "day_index": {"type": "integer"},
            "minute_of_day": {"type": "integer", "description": "Wall-clock row in the view timezone."},
            "local_start": {"type": ["string", "null"], "description": "View-timezone wall clock with explicit offset; `null` when the time does not exist."},
            "in_hours_count": {"type": "integer"},
            "awkwardness_minutes": {"type": "integer", "description": "Sum over participants of minutes outside the fixed 09:00-17:00 band."},
            "participants": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "label": {"type": "string"},
                        "timezone": {"type": "string"},
                        "local_time": {"type": "string"},
                        "local_date": {"type": "string", "format": "date"},
                        "local": {"type": "string", "description": "Local datetime with explicit offset."},
                        "weekday": {"type": "string"},
                        "utc_offset": {"type": "string"},
                        "utc_offset_seconds": {"type": "integer"},
                        "dst": {"type": "boolean"},
                        "abbreviation": {"type": "string"},
                        "in_working_hours": {"type": "boolean"},
                        "minutes_outside_working_hours": {"type": "integer"},
                        "minutes_outside_comfort": {"type": "integer"},
                    },
                },
            },
        },
    }


def build_openapi(settings: Settings) -> dict[str, Any]:
    """Build the full OpenAPI document for this deployment's limits."""
    p_param = {"name": "p", "in": "query", "required": False, "schema": {"type": "string"}, "description": PARTICIPANT_QUERY_DESCRIPTION}
    common_query = [
        p_param,
        {"name": "days", "in": "query", "schema": {"type": "integer", "minimum": 1, "maximum": settings.max_days}, "description": f"Number of days, default {settings.default_days}."},
        {"name": "slot", "in": "query", "schema": {"type": "integer", "minimum": 5, "maximum": 1440}, "description": f"Slot length in minutes, must divide 1440. Default {settings.default_slot_minutes}."},
        {"name": "tz", "in": "query", "schema": {"type": "string"}, "description": "Grid timezone (wall-clock rows). Default `UTC`."},
        {"name": "start", "in": "query", "schema": {"type": "string", "format": "date"}, "description": "First grid day. Defaults to today in `tz`."},
    ]
    error_response = {
        "description": "Structured error envelope.",
        "content": {
            "application/json": {
                "schema": {
                    "type": "object",
                    "properties": {
                        "error": {
                            "type": "object",
                            "properties": {
                                "code": {"type": "string"},
                                "message": {"type": "string"},
                                "detail": {"type": "object"},
                            },
                        },
                        "request_id": {"type": "string"},
                    },
                }
            }
        },
    }
    return {
        "openapi": "3.1.0",
        "info": {
            "title": "TimeSlot",
            "version": settings.version,
            "description": (
                "Stateless timezone toolkit. No authentication, no sessions, no storage: "
                "every response is a pure function of the request and the IANA database."
            ),
            "license": {"name": "AGPL-3.0-or-later", "identifier": "AGPL-3.0-or-later"},
        },
        "servers": [{"url": "/"}],
        "paths": {
            "/": {
                "get": {
                    "summary": "Single-page UI",
                    "description": "Server-rendered planner, deadline translator and world clock. Works without JavaScript.",
                    "parameters": [*common_query, {"name": "at", "in": "query", "schema": {"type": "string"}}, {"name": "pins", "in": "query", "schema": {"type": "string"}}, {"name": "fragment", "in": "query", "schema": {"type": "string", "enum": ["grid"]}}],
                    "responses": {"200": {"description": "HTML page"}, "414": error_response, "422": error_response, "429": error_response},
                }
            },
            "/api/v1/timezones": {
                "get": {
                    "summary": "List IANA zones with current offsets",
                    "responses": {"200": {"description": "Zone list", "content": {"application/json": {"schema": {"type": "object", "properties": {"generated_at": {"type": "string"}, "count": {"type": "integer"}, "timezones": {"type": "array", "items": {"type": "object"}}}}}}}},
                }
            },
            "/api/v1/plan": {
                "get": {
                    "summary": "Plan from a share-link query",
                    "parameters": common_query,
                    "responses": {"200": {"description": "Grid matrix, ranked slots, warnings"}, "304": {"description": "Not modified (ETag matched)"}, "414": error_response, "422": error_response, "429": error_response},
                },
                "post": {
                    "summary": "Plan from a JSON body",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {
                                        "participants": {"type": "array", "maxItems": settings.max_participants, "items": _participant_schema()},
                                        "days": {"type": "integer", "minimum": 1, "maximum": settings.max_days},
                                        "slot_minutes": {"type": "integer", "minimum": 5, "maximum": 1440},
                                        "view_timezone": {"type": "string"},
                                        "start_date": {"type": "string", "format": "date"},
                                    },
                                }
                            }
                        },
                    },
                    "responses": {"200": {"description": "Grid matrix, ranked slots, warnings"}, "422": error_response, "429": error_response},
                },
            },
            "/api/v1/at": {
                "get": {
                    "summary": "Translate one instant into every participant's local time",
                    "parameters": [
                        p_param,
                        {"name": "instant", "in": "query", "required": True, "schema": {"type": "string"}, "description": "ISO-8601 instant with an explicit offset, e.g. `2026-03-08T06:30:00Z`."},
                        {"name": "tz", "in": "query", "schema": {"type": "string"}, "description": "View timezone for the echoed local instant."},
                    ],
                    "responses": {"200": {"description": "Per-participant local times with DST flags and relative hints", "content": {"application/json": {"schema": {"type": "object", "properties": {"instant": {"type": "string"}, "participants": {"type": "array", "items": {"type": "object"}}}}}}}, "422": error_response, "429": error_response},
                }
            },
            "/api/v1/ics": {
                "get": {
                    "summary": "Download one slot as an iCalendar file",
                    "parameters": [
                        p_param,
                        {"name": "start", "in": "query", "required": True, "schema": {"type": "string"}, "description": "ISO-8601 instant of the slot start."},
                        {"name": "duration", "in": "query", "schema": {"type": "integer", "minimum": 5, "maximum": 1440, "default": 30}},
                        {"name": "title", "in": "query", "schema": {"type": "string", "maxLength": 120}},
                        {"name": "tz", "in": "query", "schema": {"type": "string"}},
                    ],
                    "responses": {"200": {"description": "text/calendar attachment"}, "422": error_response, "429": error_response},
                }
            },
            "/healthz": {"get": {"summary": "Liveness probe", "responses": {"200": {"description": "Service is up"}}}},
            "/metrics": {"get": {"summary": "Prometheus text exposition", "responses": {"200": {"description": "Metrics", "content": {"text/plain": {}}}}}},
            "/openapi.json": {"get": {"summary": "This document", "responses": {"200": {"description": "OpenAPI 3.1 JSON"}}}},
            "/robots.txt": {"get": {"summary": "Disallow all crawlers", "responses": {"200": {"description": "robots.txt"}}}},
        },
        "components": {
            "schemas": {"Slot": _slot_schema(), "Participant": _participant_schema()},
            "responses": {"Error": error_response},
        },
    }
