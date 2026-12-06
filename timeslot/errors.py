"""Typed API errors.

Routes raise :class:`ApiError` subclasses; a single handler in ``app.py`` turns
them into a stable JSON envelope (or an HTML page for browser routes) so every
failure has the same shape::

    {"error": {"code": "unknown_timezone", "message": "...", "detail": {...}},
     "request_id": "..."}
"""

from __future__ import annotations

from typing import Any


class ApiError(Exception):
    """Base class for every deliberate, client-visible failure."""

    status_code: int = 400
    default_code: str = "bad_request"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        detail: Any = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code or self.default_code
        self.detail = detail
        self.headers = headers or {}

    def as_dict(self) -> dict[str, Any]:
        """Serialise the error without the request id (added by the handler)."""
        payload: dict[str, Any] = {
            "error": {"code": self.code, "message": self.message}
        }
        if self.detail is not None:
            payload["error"]["detail"] = self.detail
        return payload


class ValidationFailure(ApiError):
    """The request was understood but its contents are invalid."""

    status_code = 422
    default_code = "invalid_request"


class PayloadTooLarge(ApiError):
    """The request URL exceeded the documented cap (HTTP 414)."""

    status_code = 414
    default_code = "uri_too_long"


class BodyTooLarge(ApiError):
    """The request body exceeded the documented cap (HTTP 413)."""

    status_code = 413
    default_code = "body_too_large"


class RateLimited(ApiError):
    """The caller exceeded a rate limit."""

    status_code = 429
    default_code = "rate_limited"


class NotFound(ApiError):
    """No such route or resource."""

    status_code = 404
    default_code = "not_found"


def invalid(message: str, *, code: str = "invalid_request", detail: Any = None) -> ValidationFailure:
    """Convenience constructor for a 422 with a specific machine code."""
    return ValidationFailure(message, code=code, detail=detail)
