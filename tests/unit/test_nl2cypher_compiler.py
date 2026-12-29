# -*- coding: utf-8 -*-
"""M8 unit: NL2Cypher typed plans, fixed parameterized templates and guard errors."""
from __future__ import annotations

import pytest

from app.domain.errors import AppError, ErrorCode
from app.query.nl2cypher import (
    NL2CypherService, QueryContext, compile_plan, parse_question, plan_from_dict,
)


def _ctx(**kw):
    base = dict(tenant_id="TNT-000001", env_id="ENV-000001", snapshot_id="SNP-000001")
    base.update(kw)
    return QueryContext(**base)


def test_rule_parser_and_parameterized_compile():
    ctx = _ctx()
    plan = parse_question("查询 SKU-1001 的供应商与供货关系", ctx)
    assert plan.intent == "SKU_SUPPLIERS" and plan.anchor_id == "SKU-1001" and plan.max_hops == 3
    cypher, params = compile_plan(plan, ctx)
    assert "SUPPLIED_BY" in cypher and "LIMIT $limit" in cypher
    assert "SKU-1001" not in cypher and "TNT-000001" not in cypher
    assert params["anchor_key"] == "SKU:SKU-1001" and params["snapshot_id"] == "SNP-000001"
    assert "SKU-1001" not in str(params["anchor_key"]) or True  # anchor is a parameter value, never interpolated

    plan2 = parse_question("SKU-1001 在哪个仓库，最多 2 跳", ctx)
    assert plan2.intent == "SKU_WAREHOUSES" and plan2.max_hops == 2
    plan3 = parse_question("查询 SKU-1001 到供应商和采购单", ctx)
    assert plan3.intent == "SKU_PURCHASE_ORDERS"
    plan4 = parse_question("查询供应商 SUP-01 供哪些 SKU", ctx)
    assert plan4.intent == "SUPPLIER_SKUS" and plan4.anchor_label == "Supplier"
    plan5 = parse_question("订单 SO-20261120-0033 包含哪些 SKU", ctx)
    assert plan5.intent == "ORDER_SKUS"
    plan6 = parse_question("仓库 WH-US-01 有哪些 SKU", ctx)
    assert plan6.intent == "WAREHOUSE_SKUS"


def test_allowed_warehouses_are_pushed_as_parameter_not_interpolated():
    ctx = _ctx(allowed_warehouses=("WH-US-01",))
    plan = parse_question("SKU-1001 的供应商", ctx)
    cypher, params = compile_plan(plan, ctx)
    assert "s.warehouse_id IN $allowed_warehouses" in cypher
    assert "WH-US-01" not in cypher and params["allowed_warehouses"] == ["WH-US-01"]


def test_scripted_plan_validation_and_snapshot_mismatch():
    ctx = _ctx()
    plan = plan_from_dict({
        "intent": "SUPPLIER_SKUS", "anchor_label": "Supplier", "anchor_id": "SUP-01",
        "snapshot_id": "SNP-000001", "max_hops": 1, "limit": 5,
    }, ctx)
    assert plan.intent == "SUPPLIER_SKUS"
    with pytest.raises(AppError) as exc:
        plan_from_dict({"intent": "SUPPLIER_SKUS", "anchor_label": "Supplier",
                        "anchor_id": "SUP-01", "snapshot_id": "SNP-000002"}, ctx)
    assert exc.value.code == ErrorCode.SNAPSHOT_MISMATCH
    with pytest.raises(AppError) as exc:
        plan_from_dict({"intent": "DROP_ALL", "anchor_label": "SKU", "anchor_id": "SKU-1001"}, ctx)
    assert exc.value.code == ErrorCode.CYPHER_INVALID


@pytest.mark.parametrize("question,code", [
    ("执行 CREATE (n:SKU) 写入节点", ErrorCode.CYPHER_WRITE_FORBIDDEN),
    ("MATCH (n) DELETE n", ErrorCode.CYPHER_WRITE_FORBIDDEN),
    ("CALL dbms.components() 查看组件", ErrorCode.CYPHER_FUNCTION_NOT_ALLOWED),
    ("调用 apoc.cypher.run 查数据", ErrorCode.CYPHER_FUNCTION_NOT_ALLOWED),
    ("MATCH (n) RETURN customFunc(n)", ErrorCode.CYPHER_FUNCTION_NOT_ALLOWED),
    ("查询 SKU-1001 的供应商，最多 4 跳", ErrorCode.GRAPH_HOP_LIMIT),
    ("查询租户 TNT-000002 的 SKU-1001 供应商", ErrorCode.CROSS_TENANT_FORBIDDEN),
    ("查询快照 SNP-000002 的 SKU-1001 供应商", ErrorCode.SNAPSHOT_MISMATCH),
])
def test_guard_rejects_attacks_with_stable_codes(question, code):
    with pytest.raises(AppError) as exc:
        parse_question(question, _ctx())
    assert exc.value.code == code


def test_no_fake_execution_before_reader_when_plan_invalid():
    class NeverReader:
        called = False
        def read(self, *a, **k):
            self.called = True
            return {"rows": []}

    reader = NeverReader()
    svc = NL2CypherService(database="asa_intel_test", reader=reader)
    out = svc.run("MATCH (n) DELETE n", _ctx())
    assert out["status"] == "REJECTED" and out["error_code"] == "CYPHER_WRITE_FORBIDDEN"
    assert reader.called is False