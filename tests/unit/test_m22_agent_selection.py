# -*- coding: utf-8 -*-
"""M22 unit: PRODUCT_SELECTION scene routing, DAG roles and two read-only tool schemas."""
from __future__ import annotations

from collections import Counter

import pytest

from app.agents.dag import SCENE_ACTIVE_ROLES, build_dag, validate_dag
from app.agents.scenes import route_scene
from app.domain.errors import AppError, ErrorCode
from app.tools.definitions import CORE_TOOL_SPECS, GENERIC_READ_ROLES
from app.tools.handlers import build_default_handlers


def test_product_selection_scene_routing_and_old_routes_do_not_regress():
    for q in (
        "请做 WH-US-01 的选品评估",
        "帮我看看这个仓库的选品",
        "产品布局有什么建议",
        "有没有新品机会",
        "这个类目应该卖什么",
        "please run product selection for WH-US-01",
        "selection candidates overview",
    ):
        assert route_scene(q, None) == "PRODUCT_SELECTION", q
    assert route_scene("任意文本", "product_selection") == "PRODUCT_SELECTION"
    assert route_scene("选品评估结合履约风险一起看", None) == "JOINT"

    # Existing route priorities stay intact.
    assert route_scene("请为 WH-US-01 做一份补货规划", None) == "REPLENISHMENT_PLAN"
    assert route_scene("请为 WH-US-01 制定补货建议", None) == "REPLENISHMENT"
    assert route_scene("补货和履约风险一起看", None) == "JOINT"
    assert route_scene("请做履约、VOC、经营贡献和补货的联合分析", None) == "JOINT"
    assert route_scene("订单履约延迟发货", None) == "FULFILLMENT"
    assert route_scene("分析投诉率和客诉", None) == "VOC"
    assert route_scene("看看经营贡献和毛利", None) == "CONTRIBUTION"
    assert route_scene("退货政策是什么", None) == "KNOWLEDGE"
    assert route_scene("图查询 SKU-1001 的供应商", None) == "GRAPH"
    assert route_scene("普通的问题", None) == "REPLENISHMENT"
    with pytest.raises(AppError) as exc:
        route_scene("x", "UNKNOWN_SCENE")
    assert exc.value.code == ErrorCode.PLAN_INVALID


def test_product_selection_dag_active_roles_and_validation():
    assert SCENE_ACTIVE_ROLES["PRODUCT_SELECTION"] == ("A01", "A02", "A03", "A07", "A08")
    dag = build_dag("PRODUCT_SELECTION")
    assert dag["scene"] == "PRODUCT_SELECTION"
    assert dag["active_roles"] == ["A01", "A02", "A03", "A07", "A08"]
    by_role = {n["role_code"]: n for n in dag["nodes"]}
    for role in ("A01", "A02", "A03", "A07", "A08"):
        assert by_role[role]["status"] == "PENDING"
        assert by_role[role]["skip_reason"] is None
    for role in ("A04", "A05", "A06"):
        assert by_role[role]["status"] == "SKIPPED"
        assert by_role[role]["skip_reason"] == "scene_not_selected"
    assert by_role["A01"]["depends_on"] == []
    assert by_role["A02"]["depends_on"] == ["A01"]
    assert by_role["A03"]["depends_on"] == ["A01"]
    assert by_role["A07"]["depends_on"] == ["A02", "A03"]
    assert by_role["A08"]["depends_on"] == ["A07"]
    assert validate_dag(dag) == dag
    # untouched existing scenes
    assert build_dag("REPLENISHMENT_PLAN")["active_roles"] == ["A01", "A02", "A03", "A07", "A08"]
    assert build_dag("GRAPH")["active_roles"] == ["A01", "A02", "A07", "A08"]
    with pytest.raises(AppError) as exc:
        build_dag("PRODUCT_SELECTION_V2")
    assert exc.value.code == ErrorCode.PLAN_INVALID


def test_two_new_read_tools_are_registered_with_generic_read_roles_and_bounded_schema():
    by_name = {s.tool_name: s for s in CORE_TOOL_SPECS}
    assert len(CORE_TOOL_SPECS) == 29
    assert Counter(s.kind for s in CORE_TOOL_SPECS) == {"READ": 19, "ORCHESTRATION": 4, "WRITE": 6}
    for name in ("operations_overview", "selection_candidates"):
        spec = by_name[name]
        assert spec.kind == "READ" and spec.status == "ACTIVE"
        assert spec.allowed_roles == GENERIC_READ_ROLES
        assert spec.schema["type"] == "object"
        assert spec.schema["required"] == ["warehouse_id"]
        assert spec.schema["additionalProperties"] is False
        props = spec.schema["properties"]
        assert set(props.keys()) == {"warehouse_id", "window_days"}
        assert props["warehouse_id"]["type"] == "string"
        assert props["window_days"] == {"type": "integer", "minimum": 7, "maximum": 90}
    # No new write tools or approval tools were added.
    writes = [s.tool_name for s in CORE_TOOL_SPECS if s.kind == "WRITE"]
    assert sorted(writes) == sorted([
        "stage_replenishment", "stage_refund_change", "stage_address_change",
        "stage_internal_ticket", "apply_change", "verify_change",
    ])
    assert all("approve" not in s.tool_name and "approval" not in s.tool_name for s in CORE_TOOL_SPECS)

    handlers = build_default_handlers()
    assert "operations_overview" in handlers and "selection_candidates" in handlers
    assert len(handlers) == 15
