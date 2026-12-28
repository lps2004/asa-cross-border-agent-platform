# -*- coding: utf-8 -*-
"""Tool registry/gateway models and role canonicalization."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.infrastructure.budget import RunBudget

ROLE_ALIASES = {
    "coordinator": "A01",
    "evidence": "A02",
    "supply_specialist": "A03",
    "aftersales_specialist": "E01",
    "executor": "X01",
    "reviewer": "A08",
}
AGENT_ROLES = ("A01", "A02", "A03", "A04", "A05", "A06", "A07", "A08", "E01", "X01")


def canonical_role(role_code: str | None) -> str | None:
    if not role_code:
        return None
    raw = str(role_code).strip()
    if raw.lower() in ROLE_ALIASES:
        return ROLE_ALIASES[raw.lower()]
    upper = raw.upper()
    return upper if upper in AGENT_ROLES else None


@dataclass(frozen=True)
class ToolSpec:
    tool_name: str
    version: str
    kind: str
    allowed_roles: tuple[str, ...]
    schema: dict[str, Any]
    timeout_ms: int = 5000
    status: str = "ACTIVE"


@dataclass
class ToolContext:
    role_code: str
    tenant_id: str = "TNT-000001"
    env_id: str = "ENV-000001"
    user_id: str = ""
    run_id: str = ""
    session_id: str = ""
    trace_id: str = ""
    scope_warehouses: tuple[str, ...] = ()
    scope_customers: tuple[str, ...] = ()
    as_of: str | None = None
    budget: RunBudget | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ToolOutput:
    result: dict[str, Any]
    citations: tuple[str, ...] = ()


@dataclass(frozen=True)
class ToolResult:
    tool_name: str
    version: str
    result: dict[str, Any]
    citations: tuple[str, ...]
    elapsed_ms: int
    audit_id: int | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool_name": self.tool_name,
            "version": self.version,
            "result": self.result,
            "citations": list(self.citations),
            "elapsed_ms": self.elapsed_ms,
            "audit_id": self.audit_id,
        }