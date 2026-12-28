# -*- coding: utf-8 -*-
"""Stable application error codes and exception type."""
from __future__ import annotations

from enum import StrEnum


class ErrorCode(StrEnum):
    INVALID_ARGUMENT = "INVALID_ARGUMENT"
    UNAUTHORIZED = "UNAUTHORIZED"
    FORBIDDEN = "FORBIDDEN"
    NOT_FOUND = "NOT_FOUND"
    CONNECTOR_NOT_FOUND = "CONNECTOR_NOT_FOUND"
    CONNECTOR_DISABLED = "CONNECTOR_DISABLED"
    CONNECTOR_UNAVAILABLE = "CONNECTOR_UNAVAILABLE"
    CONNECTOR_UNSUPPORTED = "CONNECTOR_UNSUPPORTED"
    AUTHORITY_CONFLICT = "AUTHORITY_CONFLICT"
    AUTHORITY_REQUIRED = "AUTHORITY_REQUIRED"
    MAPPING_CONFLICT = "MAPPING_CONFLICT"
    QUALITY_BLOCKED = "QUALITY_BLOCKED"
    DATA_INCOMPLETE = "DATA_INCOMPLETE"
    SNAPSHOT_CONFLICT = "SNAPSHOT_CONFLICT"


class AppError(Exception):
    def __init__(self, code: ErrorCode, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(f"{code.value}: {message}")