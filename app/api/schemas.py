# -*- coding: utf-8 -*-
"""Shared Pydantic schemas for the M7 Runtime API."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ErrorEnvelope(BaseModel):
    error_code: str
    message: str
    trace_id: str


class HealthResponse(BaseModel):
    status: str


class ReadyResponse(BaseModel):
    status: str
    database: str
    reports: str
    model_mode: str | None = None
    checks: dict[str, str] | None = None


class WorkbenchListResponse(BaseModel):
    items: list[dict[str, Any]] = Field(default_factory=list)
    count: int


class WorkbenchOverviewResponse(BaseModel):
    generated_at: str
    user_id: str
    sessions: list[dict[str, Any]] = Field(default_factory=list)
    trajectory: list[dict[str, Any]] = Field(default_factory=list)
    approvals: list[dict[str, Any]] = Field(default_factory=list)
    receipts: list[dict[str, Any]] = Field(default_factory=list)
    verifications: list[dict[str, Any]] = Field(default_factory=list)
    reconcile: dict[str, Any] = Field(default_factory=dict)