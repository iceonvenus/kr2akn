"""Deterministic error types and exit codes."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Kr2AknError(Exception):
    """Base error with a stable machine-readable code."""

    code: str
    message: str
    hint: str | None = None

    def __str__(self) -> str:
        if self.hint:
            return f"[{self.code}] {self.message} ({self.hint})"
        return f"[{self.code}] {self.message}"


class FetchError(Kr2AknError):
    def __init__(self, message: str, hint: str | None = None) -> None:
        super().__init__("fetch_error", message, hint)


class ParseError(Kr2AknError):
    def __init__(self, message: str, hint: str | None = None) -> None:
        super().__init__("parse_error", message, hint)


class DataNotFoundError(Kr2AknError):
    def __init__(self, message: str, hint: str | None = None) -> None:
        super().__init__("data_not_found", message, hint)
