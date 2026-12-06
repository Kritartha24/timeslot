# ⏱️ TimeSlot

**A stateless, self-hostable timezone toolkit.** One page, three tools, zero accounts.

[![Live Demo](https://img.shields.io/badge/Live_Demo-timeslot--e223.onrender.com-brightgreen?style=for-the-badge&logo=render)](https://timeslot-e223.onrender.com/)
[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg?style=for-the-badge)](https://www.gnu.org/licenses/agpl-3.0)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)

👉 **Try the live instance here:** **[https://timeslot-e223.onrender.com/](https://timeslot-e223.onrender.com/)** 
*(Note: Render's free tier sleeps when idle, so the first load may take ~30 seconds).*

## ✨ What it does

Scheduling across timezones is a weekly annoyance. TimeSlot solves it without accounts, without tracking, and without getting the daylight-saving math wrong.

1. **Meeting Planner** — Add participants (label, IANA timezone, working hours), get a colored 7-day grid and a ranked list of the best overlapping slots.
2. **Deadline Translator** — Give it one instant, see every participant's local time, weekday, UTC offset, DST status, and a relative hint.
3. **World Clock** — Pin a few zones and see the current local time in each.

**The magic trick:** Everything a visitor sees is encoded in the URL. There is no database, no session, no cookie, and no disk write. Paste the link and the view is reproduced exactly—even on a completely different instance.

```text
https://timeslot-e223.onrender.com/?p=Berlin,Europe/Berlin,9-17;New+York,America/New_York,8-16;Bengaluru,Asia/Kolkata,10-19;Sydney,Australia/Sydney,9-17
```
*(Click the link above to see a live 4-person meeting plan across 4 continents).*

---

## 🧠 Why this is stateless (The core feature)

The design constraint *is* the product: **the URL is the state**.

* **Nothing to leak or subpoena.** The server cannot know who met whom, when, or with which colleagues. It never sees more than the request in front of it, and it does not log participant names or the raw query string.
* **Links work forever.** No tenancy to migrate, no databases to back up, no links that expire.
* **Scaling is free.** Because no request depends on any other, you can run as many instances as you like. Cold starts are ~200ms locally (dominated only by the host's sleep timer).
* **No databases.** No disk: the new container starts with empty in-memory rate-limit buckets and that is the entire state of the service.

> **The honest trade-off:** A URL carries its participants, so a long participant list makes a long link, and anyone with the link can read it. That is the price of having no server state, and it is the right price for a scheduling helper.

---

## 🛡️ The part that matters: Time Math

Time math is where these tools break. All conversions go through Python's `zoneinfo` aware datetimes. Offsets are never added by hand, and no DST rule is hardcoded.

<details>
<summary><b>Click to see how we handle DST edge cases</b></summary>
<br>

* **Spring Forward:** A time that doesn't exist (e.g., 02:30 in New York on transition day) is detected by round-tripping through UTC, reported as `status: "nonexistent"`, drawn as a hatched cell, and excluded from ranking. It is *never* silently shifted.
* **Fall Back:** A time that happens twice (e.g., 01:30) is marked as `ambiguous` with `fold: 0` (the first occurrence). The grid marks it and the warnings list names it.
* **Different Regions, Same Day:** US, EU, and Australia transitions are computed independently. A grid on 2026-03-08 will correctly show New York on `-04:00` (DST true), Berlin on `+01:00` (DST false), and Sydney on `+11:00` (DST true).
* **Non-Hour Offsets:** `+05:30` (India), `+05:45` (Nepal), and `+12:45` (Chatham) are exact to the minute.
* **Working Hours:** Start is inclusive, end is exclusive (09:00 is inside, 17:00 is outside). Overnight windows (22:00-06:00) are out of scope.
</details>

---

## 🚀 Deploy your own in 3 minutes

The whole thing is one process with no dependencies to provision.

1. **Fork or push** this repository to GitHub (branch `main`).
2. In [Render](https://render.com): **New → Blueprint**, pick the repository. Render reads [`render.yaml`](render.yaml) and creates one free web service — no database, no disk, no cron.
3. Wait for the build (`pip install -r requirements.txt`, ~40s) and for the health check on `/healthz` to pass. Open the URL.

### Manual Deployment
Runtime **Python**, build `pip install -r requirements.txt`, start `uvicorn app:app --host 0.0.0.0 --port $PORT --workers 1 --no-access-log --log-level warning`, health check path `/healthz`.

### What to know about the free tier
* **It sleeps when idle.** The first request after a quiet period takes roughly 30 seconds; after that it is fast.
* **Redeploys lose nothing.** There is no database and no disk. 
* **Scaling is free.** Instances are interchangeable and can be killed at any moment. Each process keeps its own in-memory rate-limit buckets, so per-client limits multiply by the number of instances.

---

## 🔌 API Reference

| Endpoint | Purpose |
| --- | --- |
| `GET /` | Single-page UI. Server-rendered; the plain HTML form works without JS. `?fragment=grid` returns just the live-swappable panel. |
| `GET /api/v1/timezones` | Every IANA zone with a display name, current offset, abbreviation and DST flag. |
| `GET/POST /api/v1/plan` | Grid matrix, ranked slots and warnings. `ETag` from the canonical input; `GET` honours `If-None-Match` with `304`. |
| `GET /api/v1/at?instant=…&p=…` | One instant in every participant's local time (ISO-8601 with explicit offset). |
| `GET /api/v1/ics?start=…&p=…` | One slot as an `.ics` download, generated in-process. |
| `GET /healthz` | Fast liveness probe; no timezone database access. |
| `GET /metrics` | Prometheus text format. |
| `GET /openapi.json` | OpenAPI 3.1 description of all of the above. |
| `GET /robots.txt` | `Disallow: /`. |

<details>
<summary><b>Click to see API Examples & Error Envelope</b></summary>
<br>

**Example: Get local times for a specific instant**
```console
$ curl -s "https://timeslot-e223.onrender.com/api/v1/at?instant=2026-01-15T12:00:00Z&p=Berlin,Europe/Berlin,9-17;Bengaluru,Asia/Kolkata,10-19"
{
    "instant": "2026-01-15T12:00:00Z",
    "participants": [
        {
            "label": "Berlin",
            "local": "2026-01-15T13:00:00+01:00",
            "utc_offset": "+01:00",
            "dst": false,
            "wall_status": "exists"
        },
        {
            "label": "Bengaluru",
            "local": "2026-01-15T17:30:00+05:30",
            "utc_offset": "+05:30",
            "dst": false,
            "wall_status": "exists"
        }
    ]
}
```

**Error Envelope**
All errors share one envelope, always with a machine-readable code and the request id:
```json
{"error": {"code": "unknown_timezone",
           "message": "unknown timezone 'Mars/Olympus_Mons': expected an IANA zone such as Europe/Berlin",
           "detail": {"field": "timezone", "value": "Mars/Olympus_Mons"}},
 "request_id": "0f3a…"}
```
</details>

---

## 🖼️ What the grid looks like

> The grid is a compact table: 24 rows of half-hour slots, one column per day, with the first column pinned as a monospace clock (`00:00` … `23:30`) in the grid timezone. Day headers read `MON 09 MAR`, and any day on which somebody's clocks move carries a small amber bolt with the participant's name. Each cell is tinted green in proportion to the number of participants currently inside their own working hours. Hovering a cell reveals every participant's local time, e.g., `3/4 in working hours · Berlin Sun 08 Mar 14:00 in · New York Sun 08 Mar 09:00 in`. Hours that drop out of existence at a spring-forward boundary are hatched grey; hours that happen twice at a fall-back boundary carry a dashed amber outline.

---

## ⚙️ Configuration & Logging

No environment variables are *required* to run this. The blueprint sets sensible defaults, but you can override them in your Render dashboard.

| Variable | Default | Purpose |
| --- | --- | --- |
| `PORT` | provided by platform | Uvicorn bind port; never hardcoded |
| `MAX_PARTICIPANTS` | `12` | Participants per link/request |
| `MAX_URL_LENGTH` | `2000` | Query-string cap → `414` |
| `DEFAULT_DAYS` / `MAX_DAYS` | `7` / `14` | Grid window |
| `DEFAULT_SLOT_MINUTES` | `30` | Slot length |
| `MAX_BODY_BYTES` | `65536` | JSON body cap → `413` |
| `RATE_LIMIT_BURST` | `30` | Per-client token bucket size |
| `RATE_LIMIT_REFILL_PER_HOUR` | `300` | Per-client refill rate |
| `GLOBAL_DAILY_CAP` | `100000` | Process-wide daily ceiling |
| `TRUST_PROXY_HEADER` | `false` | Read client IP from `X-Forwarded-For` (Set to `true` on Render) |
| `LOG_LEVEL` | `info` | `debug` … `error` |

**Logging:** One JSON object per line on stdout. Each request logs the request id, method, route, status, duration, participant count and days. **Labels and raw query strings are never logged.** `429` responses carry `Retry-After` and `X-RateLimit-*` headers.

---

## 🛡️ Security Posture

* Strict CSP (`default-src 'none'`, nonce for the one inline script), `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`. No CDN, no external fonts, no analytics, no third-party requests.
* Participant labels are HTML-escaped at every insertion point.
* Timezone strings are validated against `zoneinfo`.
* `.ics` filenames are stripped of path separators, control characters, newlines, and capped at 64 characters.
* See [SECURITY.md](SECURITY.md) for private disclosure.

---

## 💻 Local Development

```console
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python -m uvicorn app:app --reload
```
Open `http://127.0.0.1:8000`. 

Run the test suite (100 tests covering DST, timezone math, rate limits, and XSS):
```console
ruff check . && mypy app.py timeslot && pytest -q
```

<details>
<summary><b>Click to view the File Map & Project Structure</b></summary>
<br>

```text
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
tests/                  The specification (stdlib ASGI client, no httpx)
```
</details>

### Assumptions and limitations
* Working hours are same-day windows; overnight shifts are not supported.
* The grid window starts at the first existing instant of `start` (or today) in the grid timezone. A spring-forward day is 23 hours, a fall-back day is 25.
* Rate limiting is per process and in memory by design (a redeploy resets it).
* The host must provide an IANA timezone database (`/usr/share/zoneinfo` on Linux, or the `tzdata` package). Render's Python image includes it.

---

## 📄 License
AGPL-3.0-or-later. See [LICENSE](LICENSE). If you run a modified version as a network service, the AGPL asks you to offer its source to your users.
```
