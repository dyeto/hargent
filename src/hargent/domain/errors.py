"""Errors carried to the API error envelope `{"error": {"code", "message", "details"}}`."""

from __future__ import annotations

from typing import Any


class HargentError(Exception):
    status_code = 400
    code = "bad_request"

    def __init__(self, message: str = "", *, code: str | None = None, details: dict[str, Any] | None = None):
        super().__init__(message or self.code)
        self.message = message or self.code
        if code:
            self.code = code
        self.details = details or {}


class Unauthenticated(HargentError):
    status_code = 401
    code = "unauthenticated"


class Forbidden(HargentError):
    status_code = 403
    code = "forbidden"


class NotFound(HargentError):
    status_code = 404
    code = "not_found"


class Conflict(HargentError):
    status_code = 409
    code = "conflict"


class SetupRequired(HargentError):
    status_code = 403
    code = "setup_required"
