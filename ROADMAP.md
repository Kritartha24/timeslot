# Roadmap

Ordered by value per line of code. Nothing here weakens the stateless design:
no accounts, no database, no stored schedules.

## Next

- [ ] **Recurring slots in the URL** — `?r=weekly` so the planner shows the next
      four occurrences of each ranked slot, still entirely encoded.
- [ ] **`/api/v1/duration`** — find the best *length* for a meeting (45/60/90
      minutes) rather than a fixed slot grid.
- [ ] **Half-hour DST zones in the grid legend** — `Australia/Lord_Howe` shifts
      by 30 minutes; the bisection already handles it, the UI copy should say so.
- [ ] **CSV export** of the ranked slots, generated in-process like the `.ics`.
- [ ] **Printable stylesheet** — already partly there; finish the one-page print
      layout for meeting notes.

## Later

- [ ] Web Component embed (`<timeslot-plan>`) that fetches a share link, for
      blogs and internal wikis.
- [ ] Optional holiday calendars supplied *in the URL* (`holidays=de-BY`) rather
      than fetched from anywhere.
- [ ] Range requests on `/api/v1/plan` for windows longer than 14 days without
      inflating the response.
- [ ] An opt-in, self-hosted JSON access log sink (still no request bodies).

## Explicitly out of scope

- Accounts, sign-in, saved schedules, or any server-side persistence.
- A database or object storage of any kind.
- Calendaring integrations that require credentials on the server.
- Analytics, telemetry, ads or third-party assets.
- Storing or forwarding participant names anywhere but the URL and the page.

## Non-goals that people ask for anyway

*Overnight working windows* (`22-06`) are out of scope: the grid is built on
calendar days in one view timezone, and mixing today's and tomorrow's hours
changes the model. If you need it, the right fix is a second timezone column,
not a special case in the working-hours check.
