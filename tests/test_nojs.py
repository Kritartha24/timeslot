"""The no-JavaScript path: a plain GET with query parameters renders the grid."""

from __future__ import annotations

from typing import Any

from tests.helpers import participants_param


def test_page_renders_grid_from_query(client: Any) -> None:
    """A share link renders the whole view server-side, no script required."""
    encoded = participants_param(
        [("Berlin", "Europe/Berlin", "9-17"), ("Kolkata", "Asia/Kolkata", "9-17")]
    )
    response = client("GET", f"/?p={encoded}&days=1&slot=60&tz=UTC&start=2026-01-05")
    assert response.status_code == 200, response.text
    html = response.text

    assert '<table class="grid">' in html
    assert '<span class="dow">Mon</span> <span class="dom">05 Jan</span>' in html
    # 09:00Z is 10:00 in Berlin (inside 09:00-17:00) and 14:30 in Kolkata (inside).
    assert (
        'title="2/2 in working hours · Berlin Mon 05 Jan 10:00 in · Kolkata Mon 05 Jan 14:30 in"'
        in html
    )
    # The ranked table is rendered with explicit offsets, so DST is visible.
    assert "+01:00" in html
    assert "+05:30" in html
    assert "Best slots" in html


def test_form_is_prefilled_and_share_link_is_canonical(client: Any) -> None:
    """The plain HTML form echoes the current state and exposes the canonical link."""
    encoded = participants_param(
        [("Berlin", "Europe/Berlin", "9-17"), ("Kolkata", "Asia/Kolkata", "9-17")]
    )
    response = client("GET", f"/?p={encoded}&days=1&slot=60&tz=UTC&start=2026-01-05")
    html = response.text
    assert '<form method="get" action="/" id="plan-form"' in html
    assert 'name="label" value="Berlin"' in html
    assert 'name="zone" value="Europe/Berlin"' in html
    assert 'name="ws" value="9"' in html
    assert 'name="we" value="17"' in html
    assert "p=Berlin,Europe/Berlin,9-17;Kolkata,Asia/Kolkata,9-17" in html
    assert "<noscript>" not in html  # nothing is hidden from non-JS readers


def test_deadline_section_renders_server_side(client: Any) -> None:
    """Submitting the deadline form without JS produces the translation table."""
    encoded = participants_param([("Berlin", "Europe/Berlin", "9-17")])
    response = client("GET", f"/?p={encoded}&at=2026-01-05T09:00:00Z")
    assert response.status_code == 200, response.text
    html = response.text
    assert "Deadline translator" in html
    assert "Mon 05 Jan 10:00" in html
    assert "CET" in html


def test_world_clock_section_renders_default_pins(client: Any) -> None:
    """The world clock renders pinned zones server-side with offsets."""
    response = client("GET", "/")
    assert response.status_code == 200
    html = response.text
    assert "World clock" in html
    assert "Berlin (Europe)" in html
    assert "New York (America)" in html


def test_world_clock_accepts_custom_pins(client: Any) -> None:
    """Pins come from the URL, so a view is reproducible."""
    response = client("GET", "/?pins=Asia/Kathmandu,Pacific/Chatham")
    assert response.status_code == 200
    html = response.text
    assert "Kathmandu (Asia)" in html
    assert "Chatham (Pacific)" in html


def test_grid_fragment_returns_only_the_panel(client: Any) -> None:
    """The JS enhancement swaps this fragment, which contains no page chrome."""
    encoded = participants_param([("Berlin", "Europe/Berlin", "9-17")])
    response = client("GET", f"/?p={encoded}&days=1&slot=60&start=2026-01-05&fragment=grid")
    assert response.status_code == 200
    assert not response.text.startswith("<!doctype")
    assert '<table class="grid">' in response.text
    assert "Best slots" in response.text
    assert 'data-link="/?p=Berlin,Europe/Berlin,9-17' in response.text
    assert response.header("cache-control") == "no-store"


def test_bad_link_shows_an_error_banner_not_a_traceback(client: Any) -> None:
    """A broken share link is a readable page with a 422."""
    response = client("GET", "/?p=Berlin,Nowhere/Special,9-17")
    assert response.status_code == 422
    assert "unknown timezone" in response.text
    assert "Traceback" not in response.text
