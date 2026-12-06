# Contributing to TimeSlot

Thanks for taking the time. This project is small on purpose, and the bar for
changes is simple: **does it make timezone handling more obviously correct, or
the service smaller and easier to self-host?**

## Ground rules

* No new runtime dependency without a paragraph in the pull request explaining
  why the standard library cannot do the job. The runtime is FastAPI + Uvicorn +
  the standard library, and that is a feature.
* No database, session, cookie or disk write. The server must stay stateless; a
  share link must fully reproduce a view.
* No naive datetimes. Use `timeslot.timeutil.require_aware` at boundaries and
  `zoneinfo` conversions everywhere else. `ruff`'s `DTZ` rules are enabled and
  CI runs them.
* No third-party requests from the UI, no analytics, no external fonts or CDNs.

## Development setup

```console
git clone <your fork>
cd timeslot
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python -m uvicorn app:app --reload
```

Run the same checks CI runs, before pushing:

```console
ruff check .
mypy app.py timeslot
pytest -q
```

## What a good timezone test looks like

Time math is where this class of tool breaks, so tests come first here.

* State the **exact expected wall clock and offset to the minute**, not just the
  hour. `+05:45` exists.
* Derive expectations from `zoneinfo` or from documented facts about the IANA
  database — never from a hand-written DST table in the test.
* Cover both sides of a transition: the gap (nonexistent) and the repeat
  (ambiguous), plus a region whose transition happens on a different date.
* If a test needs a fixed "today", pass `start=YYYY-MM-DD` to the endpoint rather
  than freezing the clock.

## Pull requests

* Keep one concern per pull request; describe the user-visible change first.
* Add or update tests in `tests/` for behaviour changes. A bug fix without a
  regression test will be asked for one.
* Update `README.md` when an endpoint, parameter, header or limit changes;
  `/openapi.json` lives in `timeslot/openapi.py` and must match.
* Commit messages: a short imperative subject line, then why (not what) if it is
  not obvious.

## Reporting bugs

Ordinary bugs: open an issue with the URL (redact real names — labels are user
data), what you expected and what happened, plus the `request_id` from the page
footer. Security problems: do **not** open an issue; see [SECURITY.md](SECURITY.md).

## License

By contributing you agree that your contribution is licensed under
AGPL-3.0-or-later, the license of this project.
