"""TimeSlot ASGI application.

Run it with ``python -m uvicorn app:app`` (the port comes from ``$PORT`` on
Render; nothing is hardcoded).  There is no database, no session, no cookie and
no disk write: a request is answered from its own URL, the IANA database and the
clock.  The only mutable process state is the in-memory rate limiter and the
Prometheus counters, neither of which is written anywhere.
"""

from __future__ import annotations

import os
import re
import signal
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date
from typing import Any, Final

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import RequestResponseEndpoint

from timeslot import __version__, jsonlog, ratelimit, render
from timeslot import metrics as metrics_module
from timeslot.codec import QueryShape, encode_participants, first_text, parse_raw_query
from timeslot.config import SETTINGS
from timeslot.deadline import resolve_instant_text, translate
from timeslot.errors import ApiError, BodyTooLarge, NotFound, PayloadTooLarge, RateLimited, invalid
from timeslot.ics import (
    MAX_SUMMARY_LENGTH,
    build_ics,
    content_disposition,
    describe_slot,
    slot_bounds,
)
from timeslot.model import Participant, clean_label
from timeslot.openapi import build_openapi
from timeslot.plan import PlanResult, build_plan
from timeslot.request import (
    parse_pins,
    participants_from_query,
    planner_input_from_body,
    planner_input_from_query,
    view_timezone_from_query,
)
from timeslot.timeutil import (
    abbreviation,
    available_zone_names,
    display_name,
    dst_active,
    format_instant,
    now_utc,
    offset_seconds,
    offset_string,
    zone,
)

APP_STARTED: Final[float] = time.monotonic()
REQUEST_ID_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
RATE_LIMIT_EXEMPT: Final[frozenset[str]] = frozenset({"/healthz"})
OPENAPI_SPEC: Final[dict[str, Any]] = build_openapi(SETTINGS)

LIMITER = ratelimit.RateLimiter(
    burst=SETTINGS.rate_burst,
    refill_per_hour=SETTINGS.rate_refill_per_hour,
    global_daily_cap=SETTINGS.global_daily_cap,
)
METRICS = metrics_module.Metrics(version=__version__)

#: Installed at import time (Uvicorn imports this module before it prints its
#: own startup lines) so stdout is JSON from the very first record onward.
jsonlog.configure(SETTINGS.log_level)
jsonlog.install_server_logging()


#: Set once the lifespan shutdown hook has run. Uvicorn re-raises SIGTERM after
#: a graceful shutdown so orchestrators can see 143; we swallow that re-raise to
#: exit 0 as the deployment contract promises, without skipping the drain.
_SHUTDOWN_COMPLETE = False


def _install_sigterm_hook() -> None:
    """Chain SIGTERM to the server's graceful handler, then exit 0.

    Uvicorn installs its own SIGTERM handler (stop accepting, drain in-flight
    requests, shut the lifespan down) before the lifespan starts.  This hook
    logs the signal, delegates to whatever handler is currently installed, and
    on the re-raise that uvicorn performs *after* the drain it returns instead
    of dying from the signal, so the process exits 0.
    """
    try:
        previous = signal.getsignal(signal.SIGTERM)

        def _handler(signum: int, frame: object) -> None:
            if _SHUTDOWN_COMPLETE:  # the post-drain re-raise: let the process exit 0
                jsonlog.info("sigterm_after_drain", note="exiting cleanly")
                return
            jsonlog.info("sigterm", note="draining in-flight requests, then exiting")
            if callable(previous):
                previous(signum, frame)  # type: ignore[arg-type]
            else:  # pragma: no cover - no server handler to chain to
                signal.signal(signal.SIGTERM, signal.SIG_DFL)
                os.kill(os.getpid(), signal.SIGTERM)

        signal.signal(signal.SIGTERM, _handler)
    except (ValueError, OSError):  # not the main thread, or signals unsupported
        return


#: Installed before Uvicorn captures signals, so the drain path and the
#: post-drain exit code both belong to this application.
_install_sigterm_hook()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Warm the timezone index and log process lifecycle events."""
    global _SHUTDOWN_COMPLETE
    jsonlog.configure(SETTINGS.log_level)
    jsonlog.install_server_logging()
    _install_sigterm_hook()
    jsonlog.info(
        "startup",
        version=__version__,
        max_participants=SETTINGS.max_participants,
        max_url_length=SETTINGS.max_url_length,
        trust_proxy_header=SETTINGS.trust_proxy_header,
    )
    try:
        jsonlog.info("timezone_database", zones=len(available_zone_names()))
    except RuntimeError as exc:  # pragma: no cover - broken tzdata host
        jsonlog.error("timezone_database_missing", detail=str(exc))
    yield
    _SHUTDOWN_COMPLETE = True
    jsonlog.info("shutdown", note="all requests drained")


app = FastAPI(
    title="TimeSlot",
    version=__version__,
    description=(
        "Stateless timezone toolkit: meeting planner, deadline translator and world clock. "
        "Every response is derived from the request alone."
    ),
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    default_response_class=JSONResponse,
)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def _raw_query(request: Request) -> str:
    """The exact query string from the request line, undecoded."""
    raw = request.scope.get("query_string", b"")
    if isinstance(raw, bytes):
        return raw.decode("latin-1")
    return str(raw)


def _request_id(request: Request) -> str:
    """Reuse a well-formed client request id, else mint one."""
    incoming = request.headers.get("x-request-id", "")
    if incoming and REQUEST_ID_PATTERN.match(incoming):
        return incoming
    return uuid.uuid4().hex


def _client_key(request: Request) -> str:
    """Identify a client for rate limiting.

    Behind Render the edge writes ``X-Forwarded-For``; trusting it is opt-in
    because a directly exposed instance would let clients spoof it.
    """
    if SETTINGS.trust_proxy_header:
        forwarded = request.headers.get("x-forwarded-for", "")
        first = forwarded.split(",")[0].strip()
        if first:
            return first
    client = request.scope.get("client")
    if isinstance(client, (tuple, list)) and client:
        return str(client[0])
    return "unknown"


def _wants_html(request: Request) -> bool:
    path = request.url.path
    if path == "/":
        return True
    if path.startswith("/api/") or path in {"/healthz", "/metrics", "/openapi.json", "/robots.txt"}:
        return False
    return "text/html" in request.headers.get("accept", "")


def _security_headers(nonce: str | None = None) -> dict[str, str]:
    """Strict, dependency-free security headers for every response."""
    script_src = f"'nonce-{nonce}'" if nonce else "'none'"
    return {
        "Content-Security-Policy": (
            "default-src 'none'; "
            f"script-src {script_src}; "
            "style-src 'unsafe-inline'; "
            "img-src 'self' data:; "
            "form-action 'self'; "
            "base-uri 'none'; "
            "frame-ancestors 'none'; "
            "connect-src 'self'"
        ),
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "X-Frame-Options": "DENY",
        "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
    }


def _rate_headers(decision: ratelimit.Decision) -> dict[str, str]:
    return {
        "X-RateLimit-Limit": str(decision.limit),
        "X-RateLimit-Remaining": str(decision.remaining),
        "X-RateLimit-Reset": str(decision.reset_after),
    }


def _error_response(
    request: Request, error: ApiError, *, request_id: str, extra_headers: dict[str, str] | None = None
) -> Response:
    """Render an error as JSON for the API and as HTML for browsers."""
    headers = dict(_security_headers(), **{"X-Request-Id": request_id, "Cache-Control": "no-store"})
    headers.update(error.headers)
    if extra_headers:
        headers.update(extra_headers)
    if _wants_html(request):
        page = render.render_error_page(
            status=error.status_code,
            title=error.code.replace("_", " ").title(),
            message=error.message,
            request_id=request_id,
            nonce="",
        )
        return HTMLResponse(page, status_code=error.status_code, headers=headers)
    payload: dict[str, Any] = dict(error.as_dict())
    payload["request_id"] = request_id
    return JSONResponse(payload, status_code=error.status_code, headers=headers)


def _share_shape(
    participants: tuple[Participant, ...],
    *,
    days: int,
    slot_minutes: int,
    view_timezone: str,
    start_date: date | None,
) -> QueryShape:
    return QueryShape(
        participants=tuple(participants),
        days=days,
        slot_minutes=slot_minutes,
        view_timezone=view_timezone,
        start_date=start_date,
    )


def _canonical_link(shape: QueryShape) -> str:
    if not shape.participants:
        return "/"
    return shape.canonical_link(
        defaults_days=SETTINGS.default_days, defaults_slot=SETTINGS.default_slot_minutes
    )


def _etag_for(shape: QueryShape) -> str:
    fingerprint = shape.fingerprint(
        defaults_days=SETTINGS.default_days, defaults_slot=SETTINGS.default_slot_minutes
    )
    return f'"{fingerprint}"'


def _etag_matches(request: Request, etag: str) -> bool:
    header = request.headers.get("if-none-match")
    if not header:
        return False
    return etag in {candidate.strip() for candidate in header.split(",")}


# --------------------------------------------------------------------------- #
# Middleware: request id, URL cap, rate limit, metrics, structured logs
# --------------------------------------------------------------------------- #


@app.middleware("http")
async def observe(request: Request, call_next: RequestResponseEndpoint) -> Response:
    """Apply cross-cutting concerns in one place."""
    started = time.perf_counter()
    request_id = _request_id(request)
    request.state.request_id = request_id
    path = request.url.path
    raw_query = _raw_query(request)
    route = metrics_module.route_label(path)
    decision: ratelimit.Decision | None = None

    response: Response
    if len(raw_query) > SETTINGS.max_url_length:
        METRICS.increment("timeslot_rejected_total")
        response = _error_response(
            request,
            PayloadTooLarge(
                f"query string is {len(raw_query)} characters; the limit is "
                f"{SETTINGS.max_url_length}. Shorten the labels or remove participants.",
                detail={"length": len(raw_query), "max_url_length": SETTINGS.max_url_length},
            ),
            request_id=request_id,
        )
    elif path not in RATE_LIMIT_EXEMPT:
        decision = LIMITER.check(_client_key(request))
        if not decision.allowed:
            METRICS.increment(
                "timeslot_global_cap_total"
                if decision.reason == "global_daily_cap"
                else "timeslot_rate_limited_total"
            )
            METRICS.increment("timeslot_rejected_total")
            message = (
                "the instance-wide daily request cap has been reached; try again after "
                f"{decision.retry_after} seconds"
                if decision.reason == "global_daily_cap"
                else (
                    "too many requests from this address; the bucket refills at "
                    f"{SETTINGS.rate_refill_per_hour} requests per hour"
                )
            )
            response = _error_response(
                request,
                RateLimited(
                    message,
                    detail={"retry_after": decision.retry_after, "limit": decision.limit},
                ),
                request_id=request_id,
                extra_headers={"Retry-After": str(decision.retry_after)},
            )
        else:
            response = await call_next(request)
    else:
        response = await call_next(request)

    elapsed = time.perf_counter() - started
    response.headers["X-Request-Id"] = request_id
    for name, value in _security_headers(getattr(request.state, "nonce", None)).items():
        response.headers.setdefault(name, value)
    if decision is not None:
        for name, value in _rate_headers(decision).items():
            response.headers.setdefault(name, value)

    METRICS.observe(method=request.method, route=route, status=response.status_code, seconds=elapsed)
    if response.status_code >= 400:
        METRICS.increment("timeslot_rejected_total")
    jsonlog.info(
        "request",
        request_id=request_id,
        method=request.method,
        path=route,
        status=response.status_code,
        duration_ms=round(elapsed * 1000, 2),
        participants=getattr(request.state, "participants", None),
        days=getattr(request.state, "days", None),
        outcome="ok" if response.status_code < 400 else "error",
    )
    return response


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
async def index(request: Request) -> Response:
    """Single-page UI: planners, deadline translator, world clock.

    Fully server-rendered so the plain HTML form works without JavaScript.  The
    ``fragment=grid`` query returns only the live-swappable panel.
    """
    import secrets

    params = parse_raw_query(_raw_query(request))
    nonce = secrets.token_urlsafe(18)
    request.state.nonce = nonce
    now = now_utc()
    error: str | None = None
    plan: PlanResult | None = None
    participants: tuple[Participant, ...] = ()
    days = SETTINGS.default_days
    slot_minutes = SETTINGS.default_slot_minutes
    view_timezone = "UTC"
    start_date = now.date().isoformat()
    share_link = "/"
    encoded_participants = ""
    at_raw = first_text(params, "at") or ""
    deadline = None
    deadline_error: str | None = None
    pins_raw = first_text(params, "pins") or ""
    world_rows: tuple[render.WorldClockRow, ...] = ()

    try:
        planner = planner_input_from_query(params, SETTINGS, now=now)
        window = planner.window
        participants = window.participants
        days = window.days
        slot_minutes = window.slot_minutes
        view_timezone = window.view_timezone
        start_date = window.start_date.isoformat()
        shape = _share_shape(
            participants,
            days=days,
            slot_minutes=slot_minutes,
            view_timezone=view_timezone,
            start_date=window.start_date if planner.explicit_start else None,
        )
        encoded_participants = encode_participants(participants)
        share_link = _canonical_link(shape)
        request.state.participants = len(participants)
        request.state.days = days
        if participants:
            plan = build_plan(window, now=now)
            METRICS.increment("timeslot_plans_total")
    except ApiError as exc:
        error = exc.message

    if at_raw:
        try:
            resolved = resolve_instant_text(at_raw, view_timezone)
            report = translate(resolved.instant, tuple(participants), view_timezone=view_timezone)
            deadline = report
            METRICS.increment("timeslot_deadlines_total")
        except ApiError as exc:
            deadline_error = exc.message

    try:
        pins = parse_pins(pins_raw) if pins_raw else render.DEFAULT_PINS
        world_rows = tuple(render.world_clock_row(name, now) for name in pins)
    except ApiError as exc:
        error = error or exc.message
        pins_raw = pins_raw

    if (first_text(params, "fragment") or "") == "grid":
        panel = render.render_grid_panel(plan, share_link=share_link)
        return HTMLResponse(
            panel,
            status_code=200 if error is None else 422,
            headers={"Cache-Control": "no-store"},
        )

    context = render.PageContext(
        settings=SETTINGS,
        participants=tuple(participants),
        days=days,
        slot_minutes=slot_minutes,
        view_timezone=view_timezone,
        start_date=start_date,
        plan=plan,
        share_link=share_link,
        encoded_participants=encoded_participants,
        at_raw=at_raw,
        deadline=deadline,
        deadline_error=deadline_error,
        pins_raw=pins_raw,
        world_clock=world_rows,
        error=error,
        now=now,
        nonce=nonce,
        request_id=getattr(request.state, "request_id", "") or _request_id(request),
    )
    page = render.render_page(context)
    return HTMLResponse(
        page,
        status_code=200 if error is None else 422,
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/v1/timezones")
async def timezones() -> Response:
    """Every IANA zone with a display name and its offset right now."""
    now = now_utc()
    entries = []
    for name in available_zone_names():
        local = now.astimezone(zone(name))
        entries.append(
            {
                "timezone": name,
                "display_name": display_name(name),
                "utc_offset": offset_string(local.utcoffset()),
                "utc_offset_seconds": offset_seconds(local),
                "abbreviation": abbreviation(local),
                "dst": dst_active(local),
            }
        )
    etag = f'"{__version__}-{now.strftime("%Y%m%d%H")}"'
    return JSONResponse(
        {"generated_at": format_instant(now), "count": len(entries), "timezones": entries},
        headers={"ETag": etag, "Cache-Control": "public, max-age=3600"},
    )


@app.get("/api/v1/plan")
@app.post("/api/v1/plan")
async def plan_endpoint(request: Request) -> Response:
    """Grid matrix, ranked slots and warnings.

    ``GET`` takes the same canonical query as the UI (so a share link can be
    fetched as JSON); ``POST`` takes the equivalent JSON body.  Both return an
    ``ETag`` derived from the canonicalised input, and ``GET`` honours
    ``If-None-Match`` with a 304.
    """
    now = now_utc()
    if request.method == "POST":
        length = int(request.headers.get("content-length", "0") or "0")
        if length > SETTINGS.max_body_bytes:
            raise BodyTooLarge(
                f"request body is {length} bytes; the limit is {SETTINGS.max_body_bytes}",
                detail={"max_body_bytes": SETTINGS.max_body_bytes},
            )
        try:
            payload = await request.json()
        except ValueError:
            raise invalid("request body must be valid JSON", code="invalid_json") from None
        if not isinstance(payload, dict):
            raise invalid("request body must be a JSON object", code="invalid_json")
        window = planner_input_from_body(payload, SETTINGS, now=now)
    else:
        planner = planner_input_from_query(parse_raw_query(_raw_query(request)), SETTINGS, now=now)
        window = planner.window
    request.state.participants = len(window.participants)
    request.state.days = window.days
    result = build_plan(window, now=now)
    METRICS.increment("timeslot_plans_total")
    shape = QueryShape(
        participants=window.participants,
        days=window.days,
        slot_minutes=window.slot_minutes,
        view_timezone=window.view_timezone,
        start_date=window.start_date,
    )
    etag = _etag_for(shape)
    headers = {"ETag": etag, "Cache-Control": "no-store"}
    if request.method == "GET" and _etag_matches(request, etag):
        return Response(status_code=304, headers=headers)
    return JSONResponse(result.to_dict(), headers=headers)


@app.get("/api/v1/at")
async def at_endpoint(request: Request) -> Response:
    """Translate one instant into every participant's local time."""
    params = parse_raw_query(_raw_query(request))
    raw = first_text(params, "instant")
    if raw is None or not raw.strip():
        raise invalid(
            "instant is required, e.g. ?instant=2026-03-08T06:30:00Z",
            code="missing_instant",
            detail={"field": "instant"},
        )
    participants = participants_from_query(params, SETTINGS)
    view_timezone = view_timezone_from_query(params)
    now = now_utc()
    resolved = resolve_instant_text(raw, view_timezone)
    report = translate(resolved.instant, participants, view_timezone=view_timezone)
    payload = report.to_dict(now=now)
    payload["instant_source"] = resolved.source
    payload["instant_wall_status"] = resolved.wall_status
    request.state.participants = len(participants)
    METRICS.increment("timeslot_deadlines_total")
    return JSONResponse(payload, headers={"Cache-Control": "no-store"})


@app.get("/api/v1/ics")
async def ics_endpoint(request: Request) -> Response:
    """Download exactly one slot as an ``.ics`` file (generated in-process)."""
    params = parse_raw_query(_raw_query(request))
    raw_start = first_text(params, "start")
    if raw_start is None or not raw_start.strip():
        raise invalid(
            "start is required, e.g. ?start=2026-03-08T07:00:00Z",
            code="missing_start",
            detail={"field": "start"},
        )
    duration_raw = first_text(params, "duration") or "30"
    try:
        duration = int(duration_raw)
    except ValueError:
        raise invalid(
            "duration must be an integer number of minutes",
            code="invalid_duration",
            detail={"field": "duration", "value": duration_raw},
        ) from None
    participants = participants_from_query(params, SETTINGS)
    view_timezone = view_timezone_from_query(params)
    resolved = resolve_instant_text(raw_start, view_timezone)
    start, end = slot_bounds(resolved.instant, duration)
    raw_title = first_text(params, "title") or "TimeSlot meeting"
    title = (
        clean_label(raw_title[:MAX_SUMMARY_LENGTH], index=None)
        if raw_title.strip()
        else "TimeSlot meeting"
    )
    names = ", ".join(participant.label for participant in participants) or "unlisted"
    description = describe_slot(start, end, names)
    now = now_utc()
    body = build_ics(
        start=start,
        end=end,
        summary=title,
        description=description,
        now=now,
        uid_seed=request.url.query,
    )
    METRICS.increment("timeslot_ics_total")
    return Response(
        content=body,
        media_type="text/calendar; charset=utf-8",
        headers={
            "Content-Disposition": content_disposition(title),
            "Cache-Control": "no-store",
        },
    )


@app.get("/healthz")
async def healthz() -> Response:
    """Liveness probe: no timezone lookups, no disk, no allocation beyond a dict."""
    return JSONResponse(
        {
            "status": "ok",
            "version": __version__,
            "uptime_seconds": round(time.monotonic() - APP_STARTED, 3),
        },
        headers={"Cache-Control": "no-store"},
    )


@app.get("/metrics")
async def metrics_endpoint() -> Response:
    """Prometheus text exposition."""
    return PlainTextResponse(
        METRICS.render(), media_type=metrics_module.CONTENT_TYPE, headers={"Cache-Control": "no-store"}
    )


@app.get("/openapi.json")
async def openapi_endpoint() -> Response:
    """Hand-written OpenAPI 3.1 description of this service."""
    return JSONResponse(OPENAPI_SPEC, headers={"Cache-Control": "public, max-age=300"})


@app.get("/robots.txt")
async def robots() -> Response:
    """Ask every crawler to stay away; there is nothing to index."""
    return PlainTextResponse(
        "User-agent: *\nDisallow: /\n", headers={"Cache-Control": "public, max-age=86400"}
    )


@app.get("/favicon.ico")
async def favicon() -> Response:
    """Avoid a noisy 404 for the browser's automatic icon request."""
    return Response(status_code=204)


# --------------------------------------------------------------------------- #
# Error handlers
# --------------------------------------------------------------------------- #


@app.exception_handler(ApiError)
async def handle_api_error(request: Request, exc: ApiError) -> Response:
    """Render a typed error consistently."""
    request_id = getattr(request.state, "request_id", "") or _request_id(request)
    return _error_response(request, exc, request_id=request_id)


@app.exception_handler(StarletteHTTPException)
async def handle_http_error(request: Request, exc: StarletteHTTPException) -> Response:
    """Translate Starlette's own 404/405 into the project's envelope."""
    error = NotFound(
        str(exc.detail) if exc.detail else "no such endpoint",
        code="method_not_allowed" if exc.status_code == 405 else "not_found",
    )
    request_id = getattr(request.state, "request_id", "") or _request_id(request)
    response = _error_response(request, error, request_id=request_id)
    response.status_code = exc.status_code
    return response


@app.exception_handler(Exception)
async def handle_unexpected(request: Request, exc: Exception) -> Response:  # pragma: no cover
    """Never leak a traceback to the client; log it and answer 500."""
    request_id = getattr(request.state, "request_id", "") or _request_id(request)
    jsonlog.error(
        "unhandled_exception",
        request_id=request_id,
        path=request.url.path,
        error=type(exc).__name__,
    )
    response = _error_response(
        request,
        ApiError("internal error", code="internal_error"),
        request_id=request_id,
    )
    response.status_code = 500
    return response


__all__ = ["LIMITER", "METRICS", "SETTINGS", "app"]
