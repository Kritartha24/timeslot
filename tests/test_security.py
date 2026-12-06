"""XSS, header injection, rate limiting, CSP and log hygiene."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from tests.helpers import participants_param

XSS_LABEL = "<script>alert(1)</script>"


def test_participant_label_is_escaped_in_html(client: Any) -> None:
    """A label containing markup is escaped everywhere it is rendered."""
    encoded = participants_param([(XSS_LABEL, "Europe/Berlin", "9-17")])
    response = client("GET", f"/?p={encoded}&days=1&slot=60&start=2026-01-05")
    assert response.status_code == 200, response.text
    html = response.text

    assert XSS_LABEL not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    # The only real <script> tag on the page is ours, and it carries a nonce.
    assert html.count("<script") == 1
    assert "<script nonce=" in html


def test_form_field_label_is_escaped_in_html(client: Any) -> None:
    """The no-JS form path escapes labels too."""
    response = client(
        "GET",
        f"/?label={quote(XSS_LABEL, safe='')}&zone=Europe/Berlin&ws=9&we=17&start=2026-01-05",
    )
    assert response.status_code == 200, response.text
    assert XSS_LABEL not in response.text
    assert "&lt;script&gt;" in response.text


def test_ics_filename_is_sanitised(client: Any) -> None:
    """Content-Disposition never carries separators, control chars or newlines."""
    title = "../../etc/passwd\r\nX-Injected: yes"
    response = client(
        "GET",
        "/api/v1/ics?start=2026-03-08T07:00:00Z&duration=30&title=" + quote(title, safe=""),
    )
    assert response.status_code == 200
    disposition = response.header("content-disposition") or ""
    assert disposition.startswith('attachment; filename="')
    filename = disposition.split('"')[1]
    assert "/" not in filename
    assert "\\" not in filename
    assert "\r" not in filename and "\n" not in filename
    assert filename.endswith(".ics")
    assert len(filename) <= 68
    assert "\r\nX-Injected" not in response.text


def test_ics_summary_escapes_text_specials(client: Any) -> None:
    """RFC 5545 TEXT escaping is applied to the summary."""
    response = client(
        "GET",
        "/api/v1/ics?start=2026-03-08T07:00:00Z&title=" + quote("Sync, weekly; with 4", safe=""),
    )
    assert response.status_code == 200
    assert "SUMMARY:Sync\\, weekly\\; with 4" in response.text


def test_security_headers_are_strict(client: Any) -> None:
    """CSP, nosniff and no-store are present on HTML and JSON alike."""
    for target in ("/", "/api/v1/timezones"):
        response = client("GET", target)
        csp = response.header("content-security-policy") or ""
        assert "default-src 'none'" in csp
        assert "frame-ancestors 'none'" in csp
        assert "connect-src 'self'" in csp
        assert response.header("x-content-type-options") == "nosniff"
    page = client("GET", "/")
    assert "script-src 'nonce-" in (page.header("content-security-policy") or "")
    assert "no-store" in (page.header("cache-control") or "")


def test_rate_limiter_burst_then_retry_after(client: Any) -> None:
    """Burst 30 is allowed, the 31st request is a 429 with Retry-After."""
    for _ in range(30):
        assert client("GET", "/robots.txt").status_code == 200
    blocked = client("GET", "/robots.txt")
    assert blocked.status_code == 429
    body = blocked.json()
    assert body["error"]["code"] == "rate_limited"
    assert int(blocked.header("retry-after") or 0) >= 1
    assert blocked.header("x-ratelimit-remaining") == "0"
    assert blocked.header("x-ratelimit-limit") == "30"
    # Health checks are always exempt, even while the bucket is empty.
    assert client("GET", "/healthz").status_code == 200


def test_global_daily_cap_is_enforced_and_reports_itself(client: Any) -> None:
    """The instance-wide cap can be hit independently of per-client buckets."""
    from app import LIMITER

    original = LIMITER.global_daily_cap
    LIMITER.global_daily_cap = 2
    try:
        assert client("GET", "/robots.txt").status_code == 200
        assert client("GET", "/robots.txt").status_code == 200
        blocked = client("GET", "/robots.txt", client_ip="198.51.100.9")
        assert blocked.status_code == 429
        assert "daily" in blocked.json()["error"]["message"]
        assert client("GET", "/healthz").status_code == 200
    finally:
        LIMITER.global_daily_cap = original


def test_logs_never_contain_user_labels(client: Any, capsys: Any) -> None:
    """Request logs carry counts and outcomes, never labels or the query string."""
    encoded = participants_param([("Secret Project", "Europe/Berlin", "9-17")])
    client("GET", f"/?p={encoded}&days=1&start=2026-01-05")
    captured = capsys.readouterr().out
    assert "Secret Project" not in captured
    assert "p=Secret" not in captured
    assert '"event":"request"' in captured
    assert '"participants":1' in captured
    assert '"days":1' in captured


def test_error_pages_do_not_echo_the_query(client: Any) -> None:
    """The 414 message names the limits, not the (user-supplied) URL."""
    response = client("GET", "/?p=" + "PrivateName" * 200)
    assert response.status_code == 414
    assert "PrivateName" not in response.text
    assert "2000" in response.text
