"""Server-side HTML rendering — the page must work with JavaScript disabled.

Everything is a plain string built here: no template engine, no static files, no
CDN.  Participant labels are escaped with :func:`html.escape` at every single
insertion point, which is covered by a test that pushes
``<script>alert(1)</script>`` through the whole page.

The JavaScript at the bottom only *enhances*: it fills in the browser's timezone
and swaps the grid fragment while the form is edited.  The form itself is a
normal ``method=get`` submission, so the canonical link stays the source of
truth.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from html import escape as _escape
from typing import Final
from urllib.parse import quote

from timeslot.config import Settings
from timeslot.deadline import DeadlineReport
from timeslot.model import LABEL_MAX_LENGTH, Participant
from timeslot.plan import PlanResult, Slot
from timeslot.timeutil import (
    WallStatus,
    available_zone_names,
    display_name,
    weekday_name,
)

DEFAULT_PINS: Final[tuple[str, ...]] = ("UTC", "Europe/Berlin", "America/New_York")


def esc(value: object) -> str:
    """Escape any value for HTML text/attribute context."""
    return _escape(str(value), quote=True)


@dataclass(frozen=True, slots=True)
class WorldClockRow:
    """One pinned zone in the world clock section."""

    timezone: str
    display: str
    local: datetime
    offset: str
    dst: bool
    weekday: str


@dataclass(frozen=True, slots=True)
class PageContext:
    """Everything the page template needs."""

    settings: Settings
    participants: tuple[Participant, ...]
    days: int
    slot_minutes: int
    view_timezone: str
    start_date: str
    plan: PlanResult | None
    share_link: str
    encoded_participants: str
    at_raw: str
    deadline: DeadlineReport | None
    deadline_error: str | None
    pins_raw: str
    world_clock: tuple[WorldClockRow, ...]
    error: str | None
    now: datetime
    nonce: str
    request_id: str


GRID_EMPTY_STATE: Final[str] = (
    '<p class="empty">No participants yet. Add a label, an IANA timezone and working hours above, '
    "then press <strong>Show grid</strong> — or open a share link from someone else. "
    "Nothing you type leaves the URL.</p>"
)


def render_page(ctx: PageContext) -> str:
    """Render the whole single-page UI."""
    title = "TimeSlot — stateless timezone planner"
    error_banner = (
        f'<p class="banner error" role="alert">{esc(ctx.error)}</p>' if ctx.error else ""
    )
    grid = (
        render_grid_panel(ctx.plan, share_link=ctx.share_link)
        if ctx.plan is not None
        else f'<div class="grid-panel" data-link="{esc(ctx.share_link)}">{GRID_EMPTY_STATE}</div>'
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<meta name="description" content="Stateless meeting planner, deadline translator and world clock. Everything lives in the URL.">
<style>{PAGE_CSS}</style>
</head>
<body>
<a class="skip" href="#planner">Skip to the planner</a>
<header class="site">
  <h1>TimeSlot</h1>
  <p class="tagline">Meeting planner, deadline translator and world clock for people who work across timezones.
  No account, no database, no cookies: <strong>the link is the state</strong>.</p>
</header>
<main>
{error_banner}
<section id="planner" class="panel">
  <h2>1. Meeting planner</h2>
  <form method="get" action="/" id="plan-form" autocomplete="off">
    <div class="rows" id="participant-rows">
{render_participant_rows(ctx.participants, ctx.settings.max_participants)}
    </div>
    <div class="controls">
      <label>Days <input type="number" name="days" min="1" max="{ctx.settings.max_days}" value="{ctx.days}" inputmode="numeric"></label>
      <label>Slot length <select name="slot">{render_slot_options(ctx.slot_minutes)}</select></label>
      <label>Grid timezone <input name="tz" list="tz-list" value="{esc(ctx.view_timezone)}" spellcheck="false"></label>
      <label>First day <input type="date" name="start" value="{esc(ctx.start_date)}"></label>
      <input type="hidden" name="pins" value="{esc(ctx.pins_raw)}">
      <input type="hidden" name="at" value="{esc(ctx.at_raw)}">
      <button type="submit">Show grid</button>
    </div>
    <p class="hint">Times in each cell are local to that participant. Working hours include the start
    minute and exclude the end minute (09:00 is in, 17:00 is out).</p>
  </form>
  <div class="share">
    <label for="share-link">Share link</label>
    <input id="share-link" type="text" readonly value="{esc(ctx.share_link)}">
    <button type="button" id="copy-link" hidden>Copy</button>
  </div>
  <p class="legend">
    <span class="key mark in"></span> in working hours
    <span class="key mark out"></span> outside
    <span class="key gap"></span> hour does not exist (DST spring-forward, skipped)
    <span class="key fold"></span> hour occurs twice (DST fall-back, first occurrence used)
  </p>
  <div id="grid-live">{grid}</div>
</section>
<section id="deadline" class="panel">
  <h2>2. Deadline translator</h2>
  <form method="get" action="/#deadline" class="inline">
    <input type="hidden" name="p" value="{esc(ctx.encoded_participants)}">
    <input type="hidden" name="tz" value="{esc(ctx.view_timezone)}">
    <label>Instant <input name="at" value="{esc(ctx.at_raw)}" placeholder="2026-03-08T06:30:00Z" spellcheck="false"></label>
    <button type="submit">Translate</button>
  </form>
  <p class="hint">ISO-8601 with an explicit offset (<code>2026-03-08T06:30:00Z</code>).
  A wall clock without an offset is read in the grid timezone
  (<strong>{esc(ctx.view_timezone)}</strong>) and flagged as such.</p>
  {render_deadline_results(ctx.deadline, ctx.deadline_error)}
</section>
<section id="clock" class="panel">
  <h2>3. World clock</h2>
  <form method="get" action="/#clock" class="inline">
    <input type="hidden" name="p" value="{esc(ctx.encoded_participants)}">
    <input type="hidden" name="tz" value="{esc(ctx.view_timezone)}">
    <label>Pinned zones <input name="pins" value="{esc(ctx.pins_raw)}" placeholder="UTC,Europe/Berlin,Asia/Kolkata" spellcheck="false"></label>
    <button type="submit">Pin</button>
  </form>
  {render_world_clock(ctx.world_clock)}
</section>
</main>
<footer>
  <p>TimeSlot is open source (AGPL-3.0). Stateless by design: the server keeps nothing between requests.
  Times rendered {esc(ctx.now.strftime("%Y-%m-%d %H:%M:%SZ"))}. Request <code>{esc(ctx.request_id)}</code>.</p>
  <p><a href="/api/v1/timezones">/api/v1/timezones</a> · <a href="/openapi.json">/openapi.json</a> · <a href="/metrics">/metrics</a> · <a href="/healthz">/healthz</a></p>
</footer>
<datalist id="tz-list">
{render_zone_options()}
</datalist>
<script nonce="{esc(ctx.nonce)}">{PAGE_JS}</script>
</body>
</html>
"""


def render_participant_rows(participants: tuple[Participant, ...], max_participants: int) -> str:
    """Render one fieldset per participant, plus an empty row to fill in."""
    rows: list[Participant | None] = [*participants, None]
    if not participants:
        rows = [None, None, None, None]
    rows = rows[:max_participants]
    blocks = []
    for index, participant in enumerate(rows):
        label = esc(participant.label) if participant else ""
        zone_value = esc(participant.timezone) if participant else ""
        start_value = esc(participant.work.to_param().split("-")[0]) if participant else "9"
        end_value = esc(participant.work.to_param().split("-")[1]) if participant else "17"
        blocks.append(
            f"""<fieldset class="prow">
      <legend>Participant {index + 1}</legend>
      <label>Label <input name="label" value="{label}" maxlength="{LABEL_MAX_LENGTH}" placeholder="Berlin" spellcheck="false"></label>
      <label>Timezone <input name="zone" value="{zone_value}" list="tz-list" placeholder="Europe/Berlin" spellcheck="false"></label>
      <label>From <input name="ws" value="{start_value}" inputmode="numeric" pattern="[0-9]{{1,2}}(:[0-5][0-9])?" size="5"></label>
      <label>To <input name="we" value="{end_value}" inputmode="numeric" pattern="[0-9]{{1,2}}(:[0-5][0-9])?" size="5"></label>
    </fieldset>"""
        )
    return "\n    ".join(blocks)


def render_slot_options(current: int) -> str:
    """Slot length choices; all divide 1440 evenly."""
    options = []
    for minutes in (15, 20, 30, 60, 120):
        selected = " selected" if minutes == current else ""
        options.append(f'<option value="{minutes}"{selected}>{minutes} min</option>')
    if current not in (15, 20, 30, 60, 120):
        options.append(f'<option value="{current}" selected>{current} min</option>')
    return "".join(options)


def render_zone_options() -> str:
    """A datalist of every IANA zone the host knows about."""
    return "\n".join(
        f'<option value="{esc(name)}">{esc(display_name(name))}</option>'
        for name in available_zone_names()
    )


def render_grid_panel(plan: PlanResult | None, *, share_link: str) -> str:
    """The live-swappable panel: the grid table plus the ranked slots.

    The wrapper deliberately has no ``id``: the page owns ``#grid-live`` and the
    JavaScript swaps this markup into it, so ids never appear twice.
    """
    if plan is None or not plan.window.participants:
        return f'<div class="grid-panel" data-link="{esc(share_link)}">{GRID_EMPTY_STATE}</div>'
    column_count = len(plan.columns)
    total = len(plan.window.participants)
    lookup = {(slot.day_index, slot.minute_of_day): slot for slot in plan.slots}

    header_cells = []
    for column in plan.columns:
        transition = (
            f'<span class="trans" title="DST change for: {esc(", ".join(column.transitions))}">'
            f'&#9889; {esc(", ".join(column.transitions))}</span>'
            if column.transitions
            else ""
        )
        header_cells.append(
            f'<th scope="col"><span class="dow">{esc(column.day.strftime("%a"))}</span> '
            f'<span class="dom">{esc(column.day.strftime("%d %b"))}</span>{transition}</th>'
        )

    body_rows = []
    for minute in plan.rows:
        cells = []
        for column in plan.columns:
            slot = lookup[(column.index, minute)]
            cells.append(_grid_cell(slot, total, plan))
        body_rows.append(
            f'<tr><th scope="row">{minute // 60:02d}:{minute % 60:02d}</th>{"".join(cells)}</tr>'
        )

    return f"""<div class="grid-panel" data-link="{esc(share_link)}">
  <div class="grid-wrap">
    <table class="grid">
      <caption>Working-hours grid for {total} participant{"s" if total != 1 else ""} over {column_count} day{"s" if column_count != 1 else ""}.
      Rows are wall-clock times in <strong>{esc(plan.window.view_timezone)}</strong>, columns are days.
      A cell shows how many people are inside their own working hours; hover for every local time.</caption>
      <thead><tr><th scope="col" class="corner">Time<br>{esc(plan.window.view_timezone)}</th>{"".join(header_cells)}</tr></thead>
      <tbody>
{"".join(body_rows)}
      </tbody>
    </table>
  </div>
  {render_ranked(plan, share_link=share_link)}
</div>"""


def _grid_cell(slot: Slot, total: int, plan: PlanResult) -> str:
    """One grid cell, with a tooltip listing every participant's local time."""
    hour = f"{slot.minute_of_day // 60:02d}:{slot.minute_of_day % 60:02d}"
    if slot.status is WallStatus.NONEXISTENT:
        return (
            f'<td class="slot gap" title="{esc(hour)} does not exist in '
            f'{esc(plan.window.view_timezone)} on this day (DST spring-forward); skipped">'
            "</td>"
        )
    title_parts = [f"{slot.in_hours}/{total} in working hours"]
    marks = []
    for person in slot.people:
        verdict = "in" if person.in_working_hours else "out"
        title_parts.append(f"{person.label} {person.local.strftime('%a %d %b %H:%M')} {verdict}")
        marks.append(f'<i class="mark {verdict}"></i>')
    if slot.status is WallStatus.AMBIGUOUS:
        title_parts.append("this wall time occurs twice (DST fall-back); first occurrence used")
    classes = "slot"
    if slot.status is WallStatus.AMBIGUOUS:
        classes += " fold"
    return (
        f'<td class="{classes}" style="--heat:{slot.in_hours};--total:{total}" '
        f'title="{esc(" · ".join(title_parts))}">'
        f'<span class="marks">{"".join(marks)}</span>'
        f'<span class="num">{slot.in_hours}</span></td>'
    )


def render_ranked(plan: PlanResult, *, share_link: str) -> str:
    """The ranked best slots table (the ranking is computed server-side)."""
    if not plan.best:
        return '<p class="empty">No rankable slots in this window.</p>'
    rows = []
    for rank, slot in enumerate(plan.best, start=1):
        locals_list = " · ".join(
            f'{esc(person.label)} <span class="mono">{esc(person.local.strftime("%a %d %b %H:%M"))} '
            f'{esc(person.offset)}</span> {"&#10003;" if person.in_working_hours else "&#10007;"}'
            for person in slot.people
        )
        ics_href = _ics_href(plan, slot, share_link=share_link)
        rows.append(
            f'<tr><td class="rank">{rank}</td>'
            f'<td><span class="mono">{esc(slot.start.strftime("%a %d %b %H:%M"))}</span> Z</td>'
            f'<td class="num">{slot.in_hours}/{len(slot.people)}</td>'
            f'<td class="num">{slot.awkwardness}</td>'
            f"<td>{locals_list}</td>"
            f'<td><a class="ics" href="{esc(ics_href)}">.ics</a></td></tr>'
        )
    return f"""<h3>Best slots</h3>
  <p class="hint">Ranked by people in working hours (descending), then by awkwardness in minutes
  outside the 09:00-17:00 band (ascending), then by earliest start. Ties are therefore impossible.</p>
  <div class="table-wrap">
    <table class="ranked">
      <thead><tr><th>#</th><th>Start (UTC)</th><th>In hours</th><th>Awkward</th><th>Local times</th><th>Calendar</th></tr></thead>
      <tbody>
{"".join(rows)}
      </tbody>
    </table>
  </div>"""


def _ics_href(plan: PlanResult, slot: Slot, *, share_link: str) -> str:
    """A shareable, self-contained ``.ics`` link for one slot."""
    query = share_link.partition("?")[2]
    from timeslot.timeutil import format_instant

    title = f"TimeSlot {plan.window.view_timezone} {slot.start.date().isoformat()}"
    return (
        f"/api/v1/ics?{query}&start={quote(format_instant(slot.start), safe='')}"
        f"&duration={plan.window.slot_minutes}&title={quote(title, safe='')}"
    )


def render_deadline_results(deadline: DeadlineReport | None, error: str | None) -> str:
    """The deadline translation table (or an error / empty state)."""
    if error:
        return f'<p class="banner error" role="alert">{esc(error)}</p>'
    if deadline is None:
        return '<p class="empty">Enter an instant to see it in every participant\'s local time.</p>'
    rows = []
    for row in deadline.rows:
        badge = '<span class="badge dst">DST</span>' if row.dst else '<span class="badge">standard</span>'
        status = ""
        if row.wall_status != "exists":
            status = f' <span class="badge warn">{esc(row.wall_status)}</span>'
        if row.transition_today:
            status += ' <span class="badge warn">clock changes today</span>'
        rows.append(
            f"<tr><td>{esc(row.label)}</td>"
            f'<td><span class="mono">{esc(row.local.strftime("%a %d %b %H:%M"))}</span></td>'
            f"<td>{esc(row.offset)} {badge}{status}</td>"
            f'<td><span class="mono">{esc(row.local.strftime("%H:%M"))}</span> '
            f'<span class="muted">{esc(row.abbreviation)}</span></td></tr>'
        )
    return f"""<div class="table-wrap">
    <table class="deadline">
      <caption>Instant <span class="mono">{esc(deadline.instant.isoformat())}</span>, shown in each participant's zone.
      Weekday is the <em>local</em> weekday, so it can differ from UTC.</caption>
      <thead><tr><th>Participant</th><th>Local time</th><th>UTC offset / DST</th><th>Clock</th></tr></thead>
      <tbody>
{"".join(rows)}
      </tbody>
    </table>
  </div>"""


def render_world_clock(rows: tuple[WorldClockRow, ...]) -> str:
    """The pinned world clock table."""
    if not rows:
        return '<p class="empty">Pin a few IANA zones above.</p>'
    body = []
    for row in rows:
        badge = '<span class="badge dst">DST</span>' if row.dst else '<span class="badge">standard</span>'
        body.append(
            f"<tr><td>{esc(row.display)}</td>"
            f'<td class="mono">{esc(row.timezone)}</td>'
            f'<td><span class="mono">{esc(row.local.strftime("%a %d %b %H:%M"))}</span></td>'
            f"<td>{esc(row.offset)} {badge}</td>"
            f'<td class="muted">{esc(row.weekday)}</td></tr>'
        )
    return f"""<div class="table-wrap">
    <table class="clock">
      <thead><tr><th>Zone</th><th>IANA name</th><th>Local now</th><th>Offset / DST</th><th>Day</th></tr></thead>
      <tbody>
{"".join(body)}
      </tbody>
    </table>
  </div>"""


def render_error_page(*, status: int, title: str, message: str, request_id: str, nonce: str) -> str:
    """A small standalone error page for browser requests."""
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{status} {esc(title)} — TimeSlot</title>
<style>{PAGE_CSS}</style>
</head>
<body>
<header class="site"><h1>TimeSlot</h1></header>
<main>
<section class="panel">
  <h2>{status} {esc(title)}</h2>
  <p class="banner error" role="alert">{esc(message)}</p>
  <p><a href="/">Start over with an empty planner</a> · <a href="/openapi.json">API reference</a></p>
</section>
</main>
<footer><p>Request <code>{esc(request_id)}</code></p></footer>
</body>
</html>
"""


def world_clock_row(timezone: str, now: datetime) -> WorldClockRow:
    """Resolve one pinned zone at ``now``."""
    from timeslot.timeutil import dst_active, offset_text, zone

    local = now.astimezone(zone(timezone))
    return WorldClockRow(
        timezone=timezone,
        display=display_name(timezone),
        local=local,
        offset=offset_text(local),
        dst=dst_active(local),
        weekday=weekday_name(local),
    )


PAGE_CSS: Final[str] = """
:root{color-scheme:light dark;--bg:#f7f8f7;--fg:#12211b;--muted:#5d6b64;--card:#fff;
--line:#d8ded9;--accent:#0f6b4f;--accent-soft:#e3f2ea;--warn:#8a4b00;--err:#a11b1b}
@media (prefers-color-scheme:dark){:root{--bg:#0f1512;--fg:#e6efea;--muted:#9aa8a1;--card:#151d19;
--line:#2a3530;--accent:#5cc79a;--accent-soft:#18332a;--warn:#e0a75c;--err:#ff8f8f}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);
font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif}
h1{font-size:1.6rem;margin:0 0 .2rem}h2{font-size:1.15rem;margin:0 0 .8rem}h3{font-size:1rem;margin:1.4rem 0 .4rem}
p,ul{margin:.4rem 0}
a{color:var(--accent)}
.skip{position:absolute;left:-999px}.skip:focus{left:.5rem;top:.5rem;background:var(--card);padding:.3rem;z-index:9}
header.site,main,footer{max-width:1180px;margin:0 auto;padding:0 1rem}
header.site{padding-top:1.6rem}
.tagline{color:var(--muted);max-width:70ch}
main{padding-bottom:3rem}
.panel{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:1rem 1.1rem;margin:1rem 0}
.banner.error{color:var(--err);background:color-mix(in srgb,var(--err) 8%,transparent);
border:1px solid color-mix(in srgb,var(--err) 35%,transparent);border-radius:8px;padding:.6rem .8rem}
form .rows{display:grid;grid-template-columns:repeat(auto-fit,minmax(290px,1fr));gap:.6rem}
fieldset.prow{border:1px solid var(--line);border-radius:10px;padding:.5rem .7rem .7rem;margin:0}
fieldset.prow legend{padding:0 .3rem;color:var(--muted);font-size:.8rem;text-transform:uppercase;letter-spacing:.04em}
label{display:flex;flex-direction:column;gap:.2rem;font-size:.85rem;color:var(--muted);margin:.2rem 0}
input,select,button{font:inherit;color:inherit;background:var(--bg);border:1px solid var(--line);
border-radius:8px;padding:.4rem .5rem}
input[readonly]{background:var(--accent-soft)}
button{cursor:pointer;background:var(--accent);color:#fff;border-color:transparent;font-weight:600}
button[hidden]{display:none}
.controls{display:flex;flex-wrap:wrap;gap:.8rem;align-items:flex-end;margin:.8rem 0}
.inline{display:flex;flex-wrap:wrap;gap:.8rem;align-items:flex-end}
.hint{color:var(--muted);font-size:.85rem;max-width:80ch}
.empty{color:var(--muted);border:1px dashed var(--line);border-radius:10px;padding:1rem}
.share{display:flex;gap:.5rem;align-items:center;margin:.8rem 0;flex-wrap:wrap}
.share label{flex:0 0 auto;margin:0}
.share input{flex:1 1 320px;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:.82rem}
.legend{display:flex;flex-wrap:wrap;gap:.2rem 1rem;align-items:center;color:var(--muted);font-size:.82rem}
.mark{display:inline-block;width:8px;height:8px;border-radius:50%;background:var(--accent)}
.mark.out{background:transparent;border:1px solid var(--muted)}
.key.gap{display:inline-block;width:14px;height:10px;border-radius:2px;
background:repeating-linear-gradient(45deg,var(--line),var(--line) 2px,transparent 2px,transparent 4px)}
.key.fold{display:inline-block;width:14px;height:10px;border-radius:2px;border:1px dashed var(--warn)}
.grid-wrap,.table-wrap{overflow:auto;max-height:70vh;border:1px solid var(--line);border-radius:10px}
table{border-collapse:separate;border-spacing:0;width:100%;font-size:.85rem}
.grid{min-width:640px}
.grid caption,.deadline caption{caption-side:top;text-align:left;padding:.2rem .2rem .6rem;color:var(--muted);font-size:.82rem}
.grid thead th{position:sticky;top:0;background:var(--card);z-index:2;border-bottom:1px solid var(--line);
padding:.35rem .3rem;font-size:.78rem;font-weight:600}
.grid thead th.corner{left:0;z-index:3}
.grid tbody th{position:sticky;left:0;background:var(--card);z-index:1;font-weight:500;
color:var(--muted);font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:.78rem;
border-right:1px solid var(--line);padding:.1rem .4rem;text-align:right;white-space:nowrap}
.grid td.slot{height:1.35rem;border-left:1px solid var(--bg);text-align:center;padding:0;
background:hsl(152 44% calc(99% - var(--heat) * 6%))
}
@media (prefers-color-scheme:dark){.grid td.slot{background:hsl(152 40% calc(16% + var(--heat) * 3.4%))}}
.grid td.slot .num{display:inline-block;min-width:1.1rem;font-size:.7rem;color:var(--fg);
opacity:.85;font-variant-numeric:tabular-nums}
.grid td.slot .marks{display:inline-flex;gap:1px;margin-right:.15rem;vertical-align:middle}
.grid td.slot .marks .mark{width:4px;height:4px;border-radius:50%}
.grid td.slot .marks .mark.out{background:transparent}
.grid td.gap{background:repeating-linear-gradient(45deg,var(--line),var(--line) 3px,transparent 3px,transparent 6px)}
.grid td.fold{outline:1px dashed var(--warn);outline-offset:-2px}
.dow{display:block;text-transform:uppercase;letter-spacing:.05em;font-size:.7rem}
.dom{display:block;font-size:.8rem}
.trans{display:block;color:var(--warn);font-size:.68rem;font-weight:500}
table.ranked th,table.ranked td,table.deadline th,table.deadline td,table.clock th,table.clock td{
border-bottom:1px solid var(--line);padding:.35rem .5rem;text-align:left;vertical-align:top}
table.ranked thead th,table.deadline thead th,table.clock thead th{position:sticky;top:0;background:var(--card);
font-size:.75rem;text-transform:uppercase;letter-spacing:.04em;color:var(--muted)}
td.num{font-variant-numeric:tabular-nums;text-align:right}
td.rank{font-weight:700;color:var(--accent)}
.mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:.82em}
.muted{color:var(--muted)}
.badge{display:inline-block;border:1px solid var(--line);border-radius:999px;padding:0 .45rem;
font-size:.7rem;color:var(--muted)}
.badge.dst{border-color:var(--warn);color:var(--warn)}
.badge.warn{border-color:var(--err);color:var(--err)}
a.ics{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:.8rem}
footer{color:var(--muted);font-size:.8rem;border-top:1px solid var(--line);padding-top:.8rem;margin-bottom:2rem}
code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:.85em}
@media print{header.site,form,.share,footer{display:none}.grid-wrap{max-height:none;overflow:visible}}
"""

PAGE_JS: Final[str] = r"""
(function () {
  "use strict";
  var form = document.getElementById("plan-form");
  var live = document.getElementById("grid-live");
  var share = document.getElementById("share-link");
  var copy = document.getElementById("copy-link");
  if (!form || !live || !share) { return; }

  var detected = "";
  try {
    detected = (Intl.DateTimeFormat().resolvedOptions().timeZone || "");
  } catch (err) { detected = ""; }

  if (detected) {
    var zones = form.querySelectorAll('input[name="zone"]');
    for (var i = 0; i < zones.length; i += 1) {
      if (!zones[i].value) { zones[i].value = detected; }
    }
    var view = form.querySelector('input[name="tz"]');
    if (view && (!view.value || view.value === "UTC")) { view.value = detected; }
  }

  function params() {
    return new URLSearchParams(new FormData(form)).toString();
  }

  function refresh() {
    var query = params();
    fetch("/?" + query + "&fragment=grid", { headers: { "Accept": "text/html" }, credentials: "same-origin" })
      .then(function (response) { return response.ok ? response.text() : null; })
      .then(function (html) {
        if (!html) { return; }
        live.innerHTML = html;
        var panel = live.querySelector("[data-link]");
        if (panel && panel.getAttribute("data-link")) {
          share.value = new URL(panel.getAttribute("data-link"), location.origin).toString();
        }
        copy.hidden = false;
      })
      .catch(function () { /* offline: the plain form still works */ });
  }

  var timer = null;
  form.addEventListener("input", function () {
    window.clearTimeout(timer);
    timer = window.setTimeout(refresh, 300);
  });
  form.addEventListener("submit", function () { window.clearTimeout(timer); });

  if (copy && navigator.clipboard) {
    copy.hidden = false;
    copy.addEventListener("click", function () {
      navigator.clipboard.writeText(share.value).then(function () {
        copy.textContent = "Copied";
        window.setTimeout(function () { copy.textContent = "Copy"; }, 1500);
      }).catch(function () { copy.textContent = "Select and copy"; });
    });
  }
})();
"""
