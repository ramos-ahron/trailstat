"""API error type. Anything raised as ApiError is safe to show to the client."""

from __future__ import annotations


class ApiError(Exception):
    """An error whose status code, machine code and message are safe to return to clients."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
