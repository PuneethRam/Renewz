"""Domain errors. The API maps each to a standard HTTP status (architecture §8)."""

from __future__ import annotations


class DomainError(Exception):
    status_code = 400

    def __init__(self, detail: str | list[str]):
        super().__init__(detail if isinstance(detail, str) else "; ".join(detail))
        self.detail = detail


class NotFound(DomainError):
    status_code = 404


class Forbidden(DomainError):
    status_code = 403


class Conflict(DomainError):
    status_code = 409


class Gone(DomainError):
    status_code = 410


class Invalid(DomainError):
    status_code = 422
