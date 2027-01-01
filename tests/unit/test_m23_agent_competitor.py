# -*- coding: utf-8 -*-
"""M23 unit: COMPETITOR_DIFF scene routing, DAG roles and read-only tool schema."""
from __future__ import annotations

from collections import Counter

import pytest

from app.agents.dag import SCENE_ACTIVE_ROLES, build_dag, validate_dag
from app.agents.scenes import SCENES, route_scene
from app.domain.errors import AppError, ErrorCode
from app.tools.definitions import CORE_TOOL_SPECS, GENERIC_READ_ROLES
from app.tools.handlers import build_default_handlers


def test_competitor_diff_scene_routing_and_existing_routes_do_not_regress():
    assert "COMPETITOR_DIFF" in SCENES
    for q in (
        "请分析 WH-US-01 的竞品差异",
        "帮我做一份竞品对比",
        "竞品分析有哪些调整建议",
        "竞品调整建议",
        "看看主要竞争分析",
        "please run competitor diff for WH-US-01",
        "competitor analysis",
        "competitive analysis report",
    ):
        assert route_scene(q, None) == "COMPETITOR_DIFF", q
    assert route_scene("任意文本", "competitor_diff") == "COMPETITOR_DIFF"
    assert route_scene("竞品差异和履约风险一起看", None) == "JOINT"

    # Existing routes stay unchanged.
    assert route_scene("请做 WH-US-01 的选品评估", None) == "PRODUCT_SELECTION"
    assert route_scene("请为 WH-US-01 做一份补货规划", None) == "REPLENISHMENT_PLAN"
    assert route_scene("请为 WH-US-01 制定补货建议", None) == "REPLENISHMENT"
    assert route_scene("看看经营贡献和毛利", None) == "CONTRIBUTION"
    assert route_scene("图查询 SKU-1001 的供应商", None) == "GRAPH"
    with pytest.raises(AppError) as exc:
        route_scene("x", "COMPETITOR_DIFF_V2")
    assert exc.value.code == ErrorCode.PLAN_INVALID


def test_competitor_diff_dag_reuses_readonly_roles_and_validates():
    assert SCENE_ACTIVE_ROLES["COMPETITOR_DIFF"] == ("A01", "A02", "A03", "A07", "A08")
    dag = build_dag("COMPETITOR_DIFF")
    assert dag["scene"] == "COMPETITOR_DIFF"
    assert dag["active_roles"] == ["A01", "A02", "A03", "A07", "A08"]
    by_role = {n["role_code"]: n for n in dag["nodes"]}
    for role in ("A01", "A02", "A03", "A07", "A08"):
        assert by_role[role]["status"] == "PENDING"
        assert by_role[role]["skip_reason"] is None
    for role in ("A04", "A05", "A06"):
        assert by_role[role]["status"] == "SKIPPED"
        assert by_role[role]["skip_reason"] == "scene_not_selected"
    assert by_role["A07"]["depends_on"] == ["A02", "A03"]
    assert validate_dag(dag) == dag
    # Old product selection scene untouched.
    assert build_dag("PRODUCT_SELECTION")["active_roles"] == ["A01", "A02", "A03", "A07", "A08"]


def test_competitor_diff_tool_is_readonly_generic_and_bounded():
    by_name = {s.tool_name: s for s in CORE_TOOL_SPECS}
    assert len(CORE_TOOL_SPECS) == 29
    assert Counter(s.kind for s in CORE_TOOL_SPECS) == {"READ": 19, "ORCHESTRATION": 4, "WRITE": 6}
    spec = by_name["competitor_diff"]
    assert spec.kind == "READ" and spec.status == "ACTIVE"
    assert spec.allowed_roles == GENERIC_READ_ROLES
    assert spec.schema["type"] == "object"
    assert spec.schema["required"] == ["warehouse_id"]
    assert spec.schema["additionalProperties"] is False
    props = spec.schema["properties"]
    assert set(props.keys()) == {"warehouse_id", "window_days"}
    assert props["window_days"] == {"type": "integer", "minimum": 7, "maximum": 90}
    assert sorted(s.tool_name for s in CORE_TOOL_SPECS if s.kind == "WRITE") == sorted([
        "stage_replenishment", "stage_refund_change", "stage_address_change",
        "stage_internal_ticket", "apply_change", "verify_change",
    ])
    assert all("approve" not in s.tool_name and "approval" not in s.tool_name for s in CORE_TOOL_SPECS)

    handlers = build_default_handlers()
    assert "competitor_diff" in handlers
    assert len(handlers) == 15
