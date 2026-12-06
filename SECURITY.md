# Security policy

## Supported versions

The current release line (`main`) is supported. Fixes are shipped as a patch
release and, for hosted instances, as a redeploy.

## Reporting a vulnerability — privately

Please **do not open a public issue** for a security problem.

Use GitHub's private vulnerability reporting on this repository:

1. Open the repository's **Security** tab.
2. Choose **Report a vulnerability** (GitHub Security Advisories).
3. Describe the issue, the affected endpoint or URL shape, and a minimal
   reproduction.

If the Security tab does not offer private reporting on your fork, open a
one-line public issue titled `security contact request` with **no details**; a
maintainer will move the conversation to a private channel.

Please include:

* the request/response pair or the exact share link (replace participant labels
  with `A`, `B`, … — they are user data),
* whether the issue needs a specific timezone, date or DST transition,
* the version (`/healthz` reports it) and whether you ran it locally or on a
  hosted instance.

## What to expect

* Acknowledgement within a few days.
* A fix or a documented decision as fast as the issue allows; timezone
  correctness bugs get priority because they are the product.
* Credit in the release notes if you want it.

## Scope notes

* Participant labels and the query string are user input. They are escaped in
  HTML and deliberately excluded from logs. A report showing a label reaching
  the HTML unescaped, or appearing in a log line, is in scope.
* The server has no accounts, no stored data and no upload, so there is no
  stored-data breach to reason about. Anything that would make the process keep
  state between requests is a design bug worth reporting.
* Rate limiting is in memory and per process; bypassing it under horizontal
  scaling is a known trade-off, documented in the README, not a vulnerability.
* Denial-of-service via very long URLs is bounded by the 2000-character cap and
  the body cap; if you find an input that costs disproportionate CPU, report it.

## Hardening already in place

Strict Content-Security-Policy with a per-response nonce, `nosniff`,
`no-referrer`, `DENY` framing, no third-party requests, timezone strings
validated against `zoneinfo`, sanitised `.ics` filenames, structured logs without
user data, per-client token buckets plus a global daily cap.
