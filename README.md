# TimeSlot

**A stateless, self-hostable timezone toolkit.** One page, three tools, zero
accounts:

1. **Meeting planner** — add participants (label, IANA timezone, working hours),
   get a coloured 7-day grid and a ranked list of the best overlapping slots.
2. **Deadline translator** — one instant, every participant's local time, with
   weekday, UTC offset, DST status and a relative hint.
3. **World clock** — pin a few zones and see the current local time in each.

Everything a visitor sees is encoded in the URL. There is no database, no
session, no cookie, no disk write and no upload. Paste the link and the view is
reproduced exactly — including on someone else's instance.

```
/?p=Berlin,Europe/Berlin,9-17;New+York,America/New_York,8-16;Bengaluru,Asia/Kolkata,10-19;Sydney,Australia/Sydney,9-17
```

* AGPL-3.0 · Python 3.11+ · FastAPI + Uvicorn + standard library only.
* DST is handled by `zoneinfo`, never by offset arithmetic or a hardcoded table.
* Server-rendered HTML that works with JavaScript disabled.

---

## Deploy to Render in three minutes

The whole thing is one process with no dependencies to provision.

1. **Fork or push this repository** to GitHub (branch `main`).
2. In Render: **New → Blueprint**, pick the repository. Render reads
   [`render.yaml`](render.yaml) and creates one free web service — no database,
   no disk, no cron.
3. Wait for the build (`pip install -r requirements.txt`, ~40 s) and for the
   health check on `/healthz` to pass. Open the URL.

No environment variables are required; the blueprint sets sensible ones. To
deploy by hand instead: runtime **Python**, build
`pip install -r requirements.txt`, start
`uvicorn app:app --host 0.0.0.0 --port $PORT --workers 1 --no-access-log --log-level warning`,
health check path `/healthz`.

### What to know about the free tier

* **It sleeps when idle.** The first request after a quiet period takes roughly
  30 seconds; after that it is fast. Paid instance types stay warm.
* **Redeploys lose nothing.** There is no database and no disk: the new
  container starts with empty in-memory rate-limit buckets and that is the
  entire state of the service.
* **Scaling is free.** Because no request depends on any other, you can run as
  many instances as you like behind the load balancer without replication,
  migrations or sticky sessions. The only nuance: each process keeps its own
  in-memory rate-limit buckets, so per-client limits multiply by the number of
  instances. The global daily cap is likewise per process.
* **SIGTERM is graceful.** Uvicorn's handler stops accepting, drains in-flight
  requests and exits 0; the app logs `sigterm` and `shutdown` around it.

---

## Why this is stateless

The design constraint is the product: **the URL is the state**.

* A participant list is a compact string (`label,timezone,9-17` entries joined by
  `;`). Decoding it is deterministic, so `/` and `/api/v1/plan` are two views of
  the same function.
* Nothing is stored, so there is nothing to breach, subpoena, leak or migrate.
  The server cannot know who met whom, when, or with which colleagues: it never
  sees more than the request in front of it, and it does not log labels or the
  query string (see [Logging](#logging)).
* A link keeps working forever, and it works on any instance — including a
  private one on your laptop. There is no tenancy to migrate.
* Scaling out is a non-event: instances are interchangeable and can be killed at
  any moment. Cold starts are ~200 ms locally and are dominated by the free
  tier's sleep, not by warmup.

The trade-off, stated honestly: a URL carries its participants, so a long
participant list makes a long link, and anyone with the link can read it. That
is the price of having no server state, and it is the right price for a
scheduling helper.

---

## The share-link format

```
?p=<entry>;<entry>;...
entry := <label>,<timezone>,<working-hours>
```

* `label` — free text, spaces as `+`, at most 48 characters. Commas, semicolons
  and percent signs inside a label are percent-encoded, so the grammar never
  breaks. Labels are escaped when rendered (a label containing `<script>` shows
  up as text).
* `timezone` — an IANA name validated against `zoneinfo.available_timezones()`.
  Unknown zones are a `422` that names the value; there is no silent fallback.
* `working-hours` — `9-17`, `09:30-18:45`, `0-24`. **Start is inclusive, end is
  exclusive**: 09:00 is inside, 17:00 is outside.

Optional parameters, omitted from the canonical link when they hold their
default:

| Parameter | Meaning | Default |
| --- | --- | --- |
| `days` | Grid length, 1–14 | `7` |
| `slot` | Slot length in minutes, must divide 1440 | `30` |
| `tz` | Grid timezone — the wall clock the rows are labelled in | `UTC` |
| `start` | First grid day (`YYYY-MM-DD`); without it the window follows today | today in `tz` |
| `at` | Instant for the deadline translator | — |
| `pins` | Comma-separated zones for the world clock | `UTC,Europe/Berlin,America/New_York` |

Limits: at most `MAX_PARTICIPANTS` participants (default 12) and 2000 characters
of query string; longer requests get `414` with a message naming the limit.

---

## API

| Endpoint | Purpose |
| --- | --- |
| `GET /` | Single-page UI. Server-rendered; the plain HTML form works without JS. `?fragment=grid` returns just the live-swappable panel. |
| `GET /api/v1/timezones` | Every IANA zone with a display name, current offset, abbreviation and DST flag. |
| `GET/POST /api/v1/plan` | Grid matrix, ranked slots and warnings. `GET` takes the share-link query; `POST` takes the equivalent JSON body. `ETag` from the canonical input; `GET` honours `If-None-Match` with `304`. |
| `GET /api/v1/at?instant=…&p=…` | One instant in every participant's local time (ISO-8601 with explicit offset). |
| `GET /api/v1/ics?start=…&p=…` | One slot as an `.ics` download, generated in-process. |
| `GET /healthz` | Fast liveness probe; no timezone database access. |
| `GET /metrics` | Prometheus text format. |
| `GET /openapi.json` | OpenAPI 3.1 description of all of the above. |
| `GET /robots.txt` | `Disallow: /`. |

```console
$ curl -s "http://127.0.0.1:8000/api/v1/at?instant=2026-01-15T12:00:00Z&p=Berlin,Europe/Berlin,9-17;Bengaluru,Asia/Kolkata,10-19;Chatham,Pacific/Chatham,9-17"
{
    "instant": "2026-01-15T12:00:00Z",
    "view_timezone": "UTC",
    "view_local": "2026-01-15T12:00:00+00:00",
    "view_weekday": "Thursday",
    "relative": "325 days ago",
    "participants": [
        {
            "label": "Berlin",
            "timezone": "Europe/Berlin",
            "local": "2026-01-15T13:00:00+01:00",
            "local_date": "2026-01-15",
            "local_time": "13:00",
            "weekday": "Thursday",
            "utc_offset": "+01:00",
            "utc_offset_seconds": 3600,
            "abbreviation": "CET",
            "dst": false,
            "wall_status": "exists",
            "dst_transition_today": false,
            "relative": "325 days ago",
            "relative_seconds": -28080450
        },
        {
            "label": "Bengaluru",
            "timezone": "Asia/Kolkata",
            "local": "2026-01-15T17:30:00+05:30",
            "local_date": "2026-01-15",
            "local_time": "17:30",
            "weekday": "Thursday",
            "utc_offset": "+05:30",
            "utc_offset_seconds": 19800,
            "abbreviation": "IST",
            "dst": false,
            "wall_status": "exists",
            "dst_transition_today": false,
            "relative": "325 days ago",
            "relative_seconds": -28080450
        },
        {
            "label": "Chatham",
            "timezone": "Pacific/Chatham",
            "local": "2026-01-16T01:45:00+13:45",
            "local_date": "2026-01-16",
            "local_time": "01:45",
            "weekday": "Friday",
            "utc_offset": "+13:45",
            "utc_offset_seconds": 49500,
            "abbreviation": "+1345",
            "dst": true,
            "wall_status": "exists",
            "dst_transition_today": false,
            "relative": "325 days ago",
            "relative_seconds": -28080450
        }
    ],
    "instant_source": "absolute",
    "instant_wall_status": "exists"
}
```

Every timestamp in every response is ISO-8601 with an explicit offset. Naive
datetimes never leave the process; `ruff`'s `DTZ` rules plus
`timeslot.timeutil.require_aware` enforce it.

Errors share one envelope, always with a machine-readable code and the request
id:

```json
{"error": {"code": "unknown_timezone",
           "message": "unknown timezone 'Mars/Olympus_Mons': expected an IANA zone such as Europe/Berlin",
           "detail": {"field": "timezone", "value": "Mars/Olympus_Mons"}},
 "request_id": "0f3a…"}
```

---

## Correctness rules (the part that matters)

**Time math.** All conversions go through `zoneinfo` aware datetimes. Offsets are
never added or subtracted by hand, and no DST rule is written down anywhere in
this repository.

* **Spring forward.** A wall-clock time that does not exist (02:30 in
  `America/New_York` on the transition day) is detected by round-tripping through
  UTC, reported as `status: "nonexistent"`, drawn as a hatched cell, and excluded
  from ranking. It is never silently shifted to 03:30.
* **Fall back.** A wall-clock time that happens twice (01:30 on the fall-back
  day) is reported as `status: "ambiguous"` with `fold: 0` (the first
  occurrence); the grid marks it and the warnings list names it.
* **Different regions on the same day.** Every participant's offset and DST flag
  is computed independently from the same instant, and each participant's DST
  transitions inside the window are located by bisection and listed with the
  exact instant. A US/EU/Australia grid on 2026-03-08 shows New York on `-04:00`
  with `dst: true`, Berlin on `+01:00` with `dst: false` and Sydney on `+11:00`
  with `dst: true`.
* **Non-hour offsets** (`+05:30`, `+05:45`, `+08:45`, `+09:30`, `+12:45`) are
  exact to the minute, because nothing assumes offsets are whole hours.

**Working hours** are compared in the participant's own local wall-clock
minutes, inclusive of the start and exclusive of the end. A slot that ends
exactly at 17:00 is inside; one that starts at 17:00 is not. Overnight windows
(`22-06`) are out of scope — mixing today's and tomorrow's hours is a different
product.

**Ranking** is a total order, so the same input always produces the same
ordering:

1. number of participants inside their working hours, descending;
2. *awkwardness*, ascending — the sum over participants of minutes outside the
   fixed 09:00–17:00 band (a slot at 09:00 for everyone is pleasant regardless of
   individual windows);
3. earliest start.

Each `best` slot carries a `rank`, and `/api/v1/plan` also returns the whole
`slots` array so you can rank differently yourself.

**Generated identifiers and reset.** Nothing is cached per user: `/api/v1/plan`
is recomputed on every request, which keeps `ETag` semantics honest and makes
the service trivially shardable.

---

## What the grid looks like (screenshot-ready description)

> The grid is a compact table: 24 rows of half-hour slots, one column per day,
> with the first column pinned as a monospace clock (`00:00` … `23:30`) in the
> grid timezone. Day headers read `MON 09 MAR`, and any day on which somebody's
> clocks move carries a small amber bolt with the participant's name. Each cell
> is tinted green in proportion to the number of participants currently inside
> their own working hours, with a tiny dot per person (filled = in hours,
> outlined = outside) and a counter such as `3`. Hovering a cell reveals every
> participant's local time, e.g. `3/4 in working hours · Berlin Sun 08 Mar 14:00
> in · New York Sun 08 Mar 09:00 in · Bengaluru Sun 08 Mar 18:30 in · Sydney Mon
> 09 Mar 00:00 out`. Hours that drop out of existence at a spring-forward
> boundary are hatched grey with the tooltip `02:00 does not exist in
> America/New_York on this day (DST spring-forward); skipped`; hours that happen
> twice at a fall-back boundary carry a dashed amber outline. Below the grid, a
> ranked table lists the ten best slots with each participant's local time, UTC
> offset and a check or cross, plus an `.ics` link per row.

---

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `PORT` | provided by the platform | Uvicorn bind port; never hardcoded |
| `MAX_PARTICIPANTS` | `12` | Participants per link/request |
| `MAX_URL_LENGTH` | `2000` | Query-string cap → `414` |
| `DEFAULT_DAYS` / `MAX_DAYS` | `7` / `14` | Grid window |
| `DEFAULT_SLOT_MINUTES` | `30` | Slot length |
| `MAX_BODY_BYTES` | `65536` | JSON body cap → `413` |
| `RATE_LIMIT_BURST` | `30` | Per-client token bucket size |
| `RATE_LIMIT_REFILL_PER_HOUR` | `300` | Per-client refill rate |
| `GLOBAL_DAILY_CAP` | `100000` | Process-wide daily ceiling |
| `TRUST_PROXY_HEADER` | `false` (auto `true` on Render) | Read the client IP from `X-Forwarded-For` |
| `LOG_LEVEL` | `info` | `debug` … `error` |

`429` responses carry `Retry-After` and `X-RateLimit-*` headers. `/healthz` is
exempt from rate limiting.

## Logging

One JSON object per line on stdout, nothing else — Uvicorn's own loggers are
re-routed through the same writer. Each request logs the request id, method,
route, status, duration, participant count and days. **Labels and the raw query
string are never logged**, because they contain user-supplied names.

```json
{"ts":"2026-12-06T12:01:53Z","level":"info","event":"request","request_id":"3e3ba673…","method":"GET","path":"/api/v1/plan","status":200,"duration_ms":1.96,"participants":4,"days":7,"outcome":"ok"}
```

## Security posture

* Strict CSP (`default-src 'none'`, nonce for the one inline script),
  `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`,
  `X-Frame-Options: DENY`. No CDN, no external font, no analytics, no third-party
  request of any kind.
* Participant labels are escaped at every insertion point; timezone strings are
  validated against `zoneinfo`; `.ics` filenames are stripped of path separators,
  control characters and newlines and capped at 64 characters.
* See [SECURITY.md](SECURITY.md) for private disclosure.

---

## Local development

```console
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt

python -m uvicorn app:app --reload        # http://127.0.0.1:8000
ruff check . && mypy app.py timeslot && pytest -q
```

The test suite (100 tests) is the specification:

* a table of 20 zones asserting exact local time **and** offset to the minute,
  including Kolkata, Kathmandu, Adelaide, Eucla and Chatham;
* spring-forward (`America/New_York`, 2026-03-08) and fall-back (2026-11-01)
  behaviour, including both occurrences of an ambiguous 01:30;
* US + EU + Australia on one calendar day, asserting per-participant DST flags
  and transitions, plus the southern-hemisphere transition on 2026-04-05;
* the inclusive/exclusive working-hours boundary, minute-level windows and
  non-hour zones;
* ranking determinism across ten runs and an independent re-sort of the
  documented key;
* codec byte-stability for eight participants, the 2000-character `414`, the
  participant cap and unknown-timezone `422`s;
* HTML escaping of `<script>alert(1)</script>` in both the `p=` and form paths;
* `.ics` round-trip parsing with the standard library, and a hostile filename;
* rate-limit burst → `429` + `Retry-After` with `/healthz` still `200`, and the
  global daily cap;
* the no-JS path: a plain `GET /?p=…` must contain the expected local times in
  the HTML body;
* `/healthz` while the timezone database is monkeypatched to explode, proving the
  probe does not depend on it.

## File map

```
app.py                  FastAPI app: routes, middleware, error handlers, lifespan
timeslot/timeutil.py    zoneinfo conversions, wall-clock status, offsets, hints
timeslot/model.py       participants and working hours
timeslot/codec.py       share-link encode/decode, canonical query, ETag fingerprint
timeslot/plan.py        grid construction, ranking, warnings
timeslot/deadline.py    /at translation and instant parsing
timeslot/request.py     untrusted query/JSON -> validated windows
timeslot/ics.py         RFC 5545 generation, filename sanitising
timeslot/render.py      server-rendered HTML, CSS and the small JS enhancement
timeslot/openapi.py     hand-written OpenAPI 3.1 document
timeslot/ratelimit.py   per-client token buckets + global daily cap
timeslot/metrics.py     Prometheus text exposition
timeslot/jsonlog.py     JSON logs, including Uvicorn's own records
tests/                  the specification (stdlib ASGI client, no httpx)
```

## Assumptions and limitations

* Working hours are same-day windows; overnight shifts are not supported.
* The grid window starts at the first existing instant of `start` (or today) in
  the grid timezone, and each day ends where the next begins, so a spring-forward
  day is 23 hours and a fall-back day is 25.
* `Asia/Kolkata`-style fixed-offset zones are ordinary IANA zones; nothing
  special is needed.
* Rate limiting is per process and in memory by design (a redeploy resets it).
* The host must provide an IANA timezone database (`/usr/share/zoneinfo` on
  Linux, or the `tzdata` package). Render's Python image includes it.

## Contributing

Issues and pull requests are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md),
[CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) and [ROADMAP.md](ROADMAP.md).

## License

AGPL-3.0-or-later. See [LICENSE](LICENSE). If you run a modified version as a
network service, the AGPL asks you to offer its source to your users.
