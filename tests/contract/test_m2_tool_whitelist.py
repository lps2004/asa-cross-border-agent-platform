# -*- coding: utf-8 -*-
"""M2 contract: Tool Registry whitelist matrix and schema invariants."""
from __future__ import annotations

from collections import Counter

from app.tools.definitions import CORE_TOOL_SPECS, get_spec
from app.tools.models import canonical_role

BY_NAME = {s.tool_name: s for s in CORE_TOOL_SPECS}


def test_whitelist_tool_counts_and_role_matrix():
    assert len(CORE_TOOL_SPECS) == 29
    assert len(BY_NAME) == 29
    assert Counter(s.kind for s in CORE_TOOL_SPECS) == {"READ": 19, "ORCHESTRATION": 4, "WRITE": 6}
    supply_roles = ("A01", "A02", "A03", "A07", "A08")
    for name in (
        "get_supply_snapshot", "forecast_demand", "plan_replenishment",
        "replenishment_workbench", "procurement_overview",
    ):
        assert BY_NAME[name].allowed_roles == supply_roles
    for name in ("get_order", "evaluate_refund_policy", "calculate_refund"):
        assert BY_NAME[name].allowed_roles == ("A01", "A02", "E01", "A07", "A08")
    for name in ("search_knowledge", "nl2sql", "agentic_retrieve"):
        assert "A01" in BY_NAME[name].allowed_roles and "X01" not in BY_NAME[name].allowed_roles
    assert BY_NAME["delegate_task"].allowed_roles == ("A01",)
    for name in (
        "stage_replenishment", "stage_refund_change", "stage_address_change",
        "stage_internal_ticket", "apply_change", "verify_change",
    ):
        assert BY_NAME[name].kind == "WRITE"
        assert BY_NAME[name].allowed_roles == ("X01",)
    # No arbitrary HTTP / SQL / shell execution tools in the registry.
    assert not any(any(bad in n for bad in ("http", "shell", "bash", "exec_sql", "raw_sql")) for n in BY_NAME)
    # Approval is never exposed as an agent tool.
    assert not any("approve" in n for n in BY_NAME)


def test_every_registered_tool_has_strict_object_schema_and_role_aliases():
    for spec in CORE_TOOL_SPECS:
        assert spec.schema["type"] == "object"
        assert spec.schema["additionalProperties"] is False
        props = spec.schema["properties"]
        assert isinstance(props, dict)
        for req in spec.schema.get("required", []):
            assert req in props, (spec.tool_name, req)
        assert spec.timeout_ms > 0
        assert spec.status == "ACTIVE"
        assert spec.allowed_roles
    assert get_spec("missing") is None
    assert canonical_role("coordinator") == "A01"
    assert canonical_role("supply_specialist") == "A03"
    assert canonical_role("aftersales_specialist") == "E01"
    assert canonical_role("executor") == "X01"
    assert canonical_role("reviewer") == "A08"
    assert canonical_role("a02") == "A02"
    assert canonical_role("not-a-role") is None