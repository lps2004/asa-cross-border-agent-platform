# -*- coding: utf-8 -*-
"""M7-T2 security: analysis roles can never call write tools; only X01 is single writer."""
from __future__ import annotations

from uuid import uuid4

import pytest

from app.domain.errors import AppError, ErrorCode
from app.infrastructure.budget import RunBudget
from app.tools.gateway import ToolGateway
from app.tools.models import ToolContext
from app.tools.registry import ToolRegistry

AS_OF = "2026-12-28T12:00:00+08:00"
WRITE_TOOLS = ("stage_replenishment", "stage_refund_change", "stage_address_change", "apply_change")


def _ctx(role: str, trace: str) -> ToolContext:
    return ToolContext(
        role_code=role, tenant_id="TNT-000001", env_id="ENV-000001", user_id="U-2001",
        run_id="RUN-M7", trace_id=trace, scope_warehouses=("WH-US-01",), scope_customers=(),
        as_of=AS_OF, budget=RunBudget(), metadata={},
    )


def test_analysis_roles_cannot_invoke_any_write_tool(m3_db):
    registry = ToolRegistry(database=m3_db)
    called: list[str] = []

    def fake_write(ctx, args):
        called.append(ctx.role_code)
        return None

    handlers = {name: fake_write for name in WRITE_TOOLS}
    gateway = ToolGateway(registry, handlers, audit_database=m3_db)
    for role in ("A01", "A02", "A03", "A04", "A05", "A06", "A07", "A08"):
        with pytest.raises(AppError) as exc:
            gateway.invoke(_ctx(role, uuid4().hex), "apply_change", {"change_id": "CHG-000001"})
        assert exc.value.code in {ErrorCode.TOOL_NOT_ALLOWED, ErrorCode.TOOL_NOT_AVAILABLE, ErrorCode.INVALID_ARGUMENT}
    assert called == []