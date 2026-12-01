"""REST-API der Druckbrücke."""

from __future__ import annotations


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400, fields: dict | None = None, code: str = "invalid"):
        super().__init__(message)
        self.status = status
        self.fields = fields or {}
        self.code = code
