"""A minimal ASGI test client.

The test suite deliberately avoids ``httpx``/``TestClient``: the service's only
runtime dependencies are FastAPI, Uvicorn and the standard library, and the
tests exercise the application exactly as a server would — by driving the ASGI
callable with a hand-built scope.
"""

from __future__ import annotations

import asyncio
import json as jsonlib
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

ASGIMessage = dict[str, Any]


@dataclass(frozen=True, slots=True)
class TestResponse:
    """A collected HTTP response."""

    status_code: int
    headers: dict[str, str]
    body: bytes

    @property
    def text(self) -> str:
        """Body decoded as UTF-8."""
        return self.body.decode("utf-8", "replace")

    def json(self) -> Any:
        """Body parsed as JSON."""
        return jsonlib.loads(self.body)

    def header(self, name: str) -> str | None:
        """Case-insensitive header lookup."""
        return self.headers.get(name.lower())


def call(
    app: Any,
    method: str,
    target: str,
    *,
    headers: dict[str, str] | None = None,
    json_body: Any = None,
    raw_body: bytes | None = None,
    client_ip: str = "203.0.113.7",
) -> TestResponse:
    """Send one request through the ASGI application and collect the response."""
    split = urlsplit(target)
    path = split.path or "/"
    query = split.query
    payload = b""
    request_headers: dict[str, str] = {"host": "testserver"}
    if json_body is not None:
        payload = jsonlib.dumps(json_body).encode("utf-8")
        request_headers["content-type"] = "application/json"
    elif raw_body is not None:
        payload = raw_body
    if headers:
        request_headers.update({key.lower(): value for key, value in headers.items()})
    if payload:
        request_headers.setdefault("content-length", str(len(payload)))
    if "accept" not in request_headers:
        request_headers["accept"] = "application/json" if path.startswith("/api/") else "*/*"

    scope: ASGIMessage = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("utf-8"),
        "query_string": query.encode("utf-8"),
        "root_path": "",
        "headers": [(key.encode("latin-1"), value.encode("latin-1")) for key, value in request_headers.items()],
        "client": (client_ip, 51234),
        "server": ("testserver", 80),
        "state": {},
    }

    messages: list[ASGIMessage] = []
    delivered = False

    async def receive() -> ASGIMessage:
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": payload, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message: ASGIMessage) -> None:
        messages.append(message)

    asyncio.run(app(scope, receive, send))

    status = 500
    response_headers: dict[str, str] = {}
    chunks: list[bytes] = []
    for message in messages:
        if message["type"] == "http.response.start":
            status = int(message["status"])
            response_headers = {
                key.decode("latin-1").lower(): value.decode("latin-1")
                for key, value in message.get("headers", [])
            }
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b""))
    return TestResponse(status_code=status, headers=response_headers, body=b"".join(chunks))
