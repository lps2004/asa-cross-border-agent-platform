# -*- coding: utf-8 -*-
"""M2 integration: ToolRegistry + ToolGateway whitelist, budget, timeout, audit and handlers."""
from __future__ import annotations

import json
import time
from datetime import datetime
from uuid import uuid4

import pytest

from app.domain.errors import AppError, ErrorCode
from app.infrastructure.budget import RunBudget
from app.knowledge import KnowledgeService
from app.metrics.definitions import ensure_metric_definitions
from app.query.nl2sql import NL2SQLService
from app.tools.definitions import CORE_TOOL_SPECS
from app.tools.gateway import ToolGateway
from app.tools.handlers import build_default_handlers
from app.tools.models import ToolContext, ToolOutput, ToolSpec
from app.tools.registry import ToolRegistry
from scripts import _env
from services.supply.service import SupplyService
from services.trade.service import TradeService
from tests.conftest import connect_root

AS_OF = "2026-12-28T12:00:00+08:00"


def _ctx(role="A01", *, user="U-2001", warehouses=("WH-US-01",), trace=None, budget=None, metadata=None):
    return ToolContext(
        role_code=role, tenant_id="TNT-000001", env_id="ENV-000001",
        user_id=user, run_id="RUN-TEST", trace_id=trace or uuid4().hex,
        scope_warehouses=tuple(warehouses), scope_customers=(), as_of=AS_OF,
        budget=budget, metadata=metadata or {},
    )


def _audit_rows(trace_id: str, db: str):
    conn = connect_root(db)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT audit_id, actor, role_code, action, target, detail_json, trace_id "
                "FROM audit_log WHERE trace_id=%s ORDER BY audit_id",
                (trace_id,),
            )
            rows = cur.fetchall()
            return [
                {
                    "audit_id": r[0], "actor": r[1], "role_code": r[2], "action": r[3],
                    "target": r[4],
                    "detail": r[5] if isinstance(r[5], dict) else json.loads(r[5] or "{}"),
                    "trace_id": r[6],
                }
                for r in rows
            ]
    finally:
        conn.close()


@pytest.fixture()
def gateway_env(m2_db):
    registry = ToolRegistry(database=m2_db)
    registry.sync_defaults()
    supply = SupplyService(database=_env.schema_topology()["supply"]["test_name"])
    trade = TradeService(database=_env.schema_topology()["trade"]["test_name"])
    knowledge = KnowledgeService(database=m2_db)
    nl2sql = NL2SQLService(database=m2_db)
    handlers = build_default_handlers(supply=supply, trade=trade, knowledge=knowledge, nl2sql=nl2sql)
    gateway = ToolGateway(registry, handlers, audit_database=m2_db)
    return gateway, registry, m2_db, knowledge


def test_registry_sync_is_idempotent_and_resolves_specs(gateway_env):
    _gateway, registry, _db, _knowledge = gateway_env
    assert registry.sync_defaults() == len(CORE_TOOL_SPECS)
    assert registry.sync_defaults() == len(CORE_TOOL_SPECS)
    assert len(registry.list_all()) == 29
    spec = registry.resolve("get_supply_snapshot")
    assert spec is not None and spec.kind == "READ" and spec.allowed_roles[0] == "A01"
    assert registry.resolve("does_not_exist") is None


def test_whitelist_role_violation_unknown_and_missing_handler_are_audited(gateway_env):
    gateway, _registry, db, _knowledge = gateway_env
    trace = uuid4().hex
    with pytest.raises(AppError) as err:
        gateway.invoke(_ctx("A01", trace=trace), "stage_replenishment", {
            "warehouse_id": "WH-US-01", "sku_ids": ["SKU-1001"],
        })
    assert err.value.code == ErrorCode.TOOL_NOT_ALLOWED
    rows = _audit_rows(trace, db)
    assert rows[-1]["action"] == "role_violation"
    assert rows[-1]["detail"]["reason"] == "role_not_in_whitelist"
    assert rows[-1]["detail"]["allowed_roles"] == ["X01"]

    trace2 = uuid4().hex
    with pytest.raises(AppError) as err:
        gateway.invoke(_ctx("X01", trace=trace2), "get_supply_snapshot", {"warehouse_id": "WH-US-01"})
    assert err.value.code == ErrorCode.TOOL_NOT_ALLOWED
    assert _audit_rows(trace2, db)[-1]["action"] == "role_violation"

    trace3 = uuid4().hex
    with pytest.raises(AppError) as err:
        gateway.invoke(_ctx("A01", trace=trace3), "exec_sql", {"sql": "SELECT 1"})
    assert err.value.code == ErrorCode.TOOL_NOT_ALLOWED
    row = _audit_rows(trace3, db)[-1]
    assert row["action"] == "role_violation" and row["detail"]["reason"] == "unknown_tool"

    trace4 = uuid4().hex
    # M8 registers a real nl2cypher handler; omit it to exercise the missing-handler path.
    partial = type(gateway)(
        gateway.registry,
        {k: v for k, v in gateway.handlers.items() if k != "nl2cypher"},
        audit_database=db,
    )
    with pytest.raises(AppError) as err:
        partial.invoke(_ctx("A01", trace=trace4), "nl2cypher", {"question": "x"})
    assert err.value.code == ErrorCode.TOOL_NOT_AVAILABLE
    assert _audit_rows(trace4, db)[-1]["action"] == "tool_unavailable"


def test_schema_validation_extra_and_missing_args_audited(gateway_env):
    gateway, _registry, db, _knowledge = gateway_env
    trace = uuid4().hex
    with pytest.raises(AppError) as err:
        gateway.invoke(_ctx("A01", user="U-4003", warehouses=(), trace=trace), "get_order", {})
    assert err.value.code == ErrorCode.INVALID_ARGUMENT
    assert _audit_rows(trace, db)[-1]["action"] == "tool_invalid_args"
    trace2 = uuid4().hex
    with pytest.raises(AppError) as err:
        gateway.invoke(_ctx("A01", user="U-4003", warehouses=(), trace=trace2), "get_order", {
            "order_no": "SO-20261120-0011", "sql": "DROP TABLE orders",
        })
    assert err.value.code == ErrorCode.INVALID_ARGUMENT
    assert _audit_rows(trace2, db)[-1]["action"] == "tool_invalid_args"


def test_supply_and_trade_tools_execute_with_scope_and_citations(gateway_env):
    gateway, _registry, db, _knowledge = gateway_env
    trace = uuid4().hex
    ctx = _ctx("supply_specialist", trace=trace, warehouses=("WH-US-01",))
    snap = gateway.invoke(ctx, "get_supply_snapshot", {"warehouse_id": "WH-US-01"})
    assert len(snap.result["items"]) == 8
    assert "inventory:SKU-1001:on_hand_qty" in snap.citations
    assert snap.audit_id is not None
    rows = _audit_rows(trace, db)
    assert rows[-1]["action"] == "tool_invoke" and rows[-1]["role_code"] == "A03"
    assert rows[-1]["detail"]["tool"] == "get_supply_snapshot"

    plan = gateway.invoke(ctx, "plan_replenishment", {"warehouse_id": "WH-US-01"})
    assert plan.result["total_cost_cents"] == 134000
    fc = gateway.invoke(ctx, "forecast_demand", {"warehouse_id": "WH-US-01", "sku_id": "SKU-1001"})
    assert fc.result["forecast_14d"] == 29

    # out-of-scope warehouse fails without leaking data and is audited as tool_error
    trace_scope = uuid4().hex
    with pytest.raises(AppError) as err:
        gateway.invoke(_ctx("A03", trace=trace_scope, warehouses=("WH-US-01",)),
                       "get_supply_snapshot", {"warehouse_id": "WH-DE-01"})
    assert err.value.code == ErrorCode.OBJECT_NOT_FOUND
    assert _audit_rows(trace_scope, db)[-1]["action"] == "tool_error"

    # trade tools: E01 with user scope
    trade_ctx = _ctx("aftersales_specialist", user="U-4003", warehouses=(), trace=uuid4().hex)
    order = gateway.invoke(trade_ctx, "get_order", {"order_no": "SO-20261120-0011"})
    assert order.result["status"] == "PAID"
    decision = gateway.invoke(trade_ctx, "evaluate_refund_policy", {
        "order_no": "SO-20261120-0011", "reason_code": "no_reason",
    })
    assert decision.result["eligible"] is False
    assert decision.result["error_code"] == "INELIGIBLE_CATEGORY"
    calc = gateway.invoke(trade_ctx, "calculate_refund", {
        "order_no": "SO-20261120-0011", "reason_code": "quality",
        "items": [{"item_id": 31, "qty": 1}, {"item_id": 32, "qty": 2}, {"item_id": 33, "qty": 1}],
    })
    assert calc.result["requested_total_cents"] == 16253
    assert "calc:requested_total_cents" in calc.citations
    # other buyer cannot see order
    with pytest.raises(AppError) as err:
        gateway.invoke(_ctx("A01", user="U-4001", warehouses=(), trace=uuid4().hex),
                       "get_order", {"order_no": "SO-20261120-0011"})
    assert err.value.code == ErrorCode.OBJECT_NOT_FOUND


def test_knowledge_and_nl2sql_tools_through_gateway(gateway_env, m2_db):
    gateway, _registry, _db, knowledge = gateway_env
    doc = knowledge.ingest_document(
        doc_id="KD-101", tenant_id="TNT-000001", env_id="ENV-000001", title="退货政策",
        version=1, valid_from="2026-12-01T00:00:00+08:00", valid_until=None,
        scope={"roles": ["A02", "A01"]}, text="退货政策：无理由7天，质量问题15天，最终销售7天。",
    )
    assert doc["created"] is True
    ctx = _ctx("evidence", user="U-2001", warehouses=("WH-US-01",), trace=uuid4().hex)
    search = gateway.invoke(ctx, "search_knowledge", {"query": "退货政策 质量问题", "top_k": 3})
    assert search.result["count"] >= 1
    assert search.citations == ("KD-101:v1#c1",)
    agentic = gateway.invoke(ctx, "agentic_retrieve", {"query": "退货政策", "max_rounds": 2})
    assert agentic.result["rounds"] == 1 and agentic.result["sufficient"] is True

    # seed NL2SQL snapshot in test schema
    conn = connect_root(m2_db)
    try:
        with conn.cursor() as cur:
            now = datetime(2026, 12, 28, 12, 0, 0)
            ensure_metric_definitions(cur, now)
            cur.execute(
                "INSERT INTO analysis_snapshots "
                "(snapshot_id, tenant_id, env_id, as_of, version, hash, status, created_at) "
                "VALUES ('SNP-TOOL-0001','TNT-000001','ENV-000001',%s,1,%s,'READY',%s)",
                (now, "c" * 64, now),
            )
            cur.execute(
                "INSERT INTO metric_values "
                "(metric_value_id, snapshot_id, metric_key, metric_version, dimension_key, "
                "value_decimal, unit, lineage_json, computed_at) "
                "VALUES ('MV-TOOL-0001','SNP-TOOL-0001','sku_available_qty','v1','sku=SKU-1001',12,'qty','{}',%s)",
                (now,),
            )
    finally:
        conn.close()
    sql_ctx = _ctx("A02", user="U-2001", warehouses=("WH-US-01",), trace=uuid4().hex,
                   metadata={"snapshot_id": "SNP-TOOL-0001"})
    out = gateway.invoke(sql_ctx, "nl2sql", {"question": "查询 SNP-TOOL-0001 的可用库存"})
    assert out.result["rows"] == [{"dimension": "", "value": "12.000000", "unit": "qty"}]
    assert out.citations == ("sql:lineage:sku_available_qty",)


def test_budget_exhaustion_is_enforced_and_audited(gateway_env):
    gateway, _registry, db, _knowledge = gateway_env
    budget = RunBudget(max_tool_calls=1, max_model_calls=1, timeout_s=30)
    trace = uuid4().hex
    ctx = _ctx("A03", trace=trace, budget=budget, warehouses=("WH-US-01",))
    res = gateway.invoke(ctx, "get_supply_snapshot", {"warehouse_id": "WH-US-01"})
    assert res.result["snapshot_version"] == 1
    with pytest.raises(AppError) as err:
        gateway.invoke(ctx, "forecast_demand", {"warehouse_id": "WH-US-01", "sku_id": "SKU-1001"})
    assert err.value.code == ErrorCode.BUDGET_EXHAUSTED
    assert budget.snapshot()["tool_calls"] == 1
    rows = _audit_rows(trace, db)
    assert rows[-1]["action"] == "budget_exhausted"


def test_timeout_result_limit_and_sensitive_arg_redaction_in_audit(gateway_env, m2_db):
    gateway, registry, db, _knowledge = gateway_env
    registry.sync_specs((
        ToolSpec("test_slow", "1.0.0", "READ", ("A01",),
                 {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
                 timeout_ms=30),
        ToolSpec("test_big", "1.0.0", "READ", ("A01",),
                 {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
                 timeout_ms=1000),
        ToolSpec("test_echo_contact", "1.0.0", "READ", ("A01",),
                 {"type": "object",
                  "properties": {"phone": {"type": "string"}, "recipient": {"type": "string"}},
                  "required": ["phone", "recipient"], "additionalProperties": False},
                 timeout_ms=1000),
    ))
    def slow(ctx, args):
        time.sleep(0.2)
        return ToolOutput({"ok": True})

    gateway.handlers.update({
        "test_slow": slow,
        "test_big": lambda ctx, args: ToolOutput({"blob": "x" * 2000}),
        "test_echo_contact": lambda ctx, args: ToolOutput({"ok": True}),
    })
    # timeout
    trace_t = uuid4().hex
    with pytest.raises(AppError) as err:
        gateway.invoke(_ctx("A01", trace=trace_t), "test_slow", {})
    assert err.value.code == ErrorCode.TOOL_TIMEOUT
    assert _audit_rows(trace_t, db)[-1]["action"] == "tool_timeout"

    # result size limit (gateway configured with 20KiB; set small gateway for this assertion)
    small_gateway = ToolGateway(registry, gateway.handlers, audit_database=db, max_result_bytes=512)
    trace_b = uuid4().hex
    with pytest.raises(AppError) as err:
        small_gateway.invoke(_ctx("A01", trace=trace_b), "test_big", {})
    assert err.value.code == ErrorCode.TOOL_RESULT_TOO_LARGE
    assert _audit_rows(trace_b, db)[-1]["action"] == "tool_result_too_large"

    # sensitive args are redacted in audit detail but digest is present
    trace_s = uuid4().hex
    res = gateway.invoke(
        _ctx("A01", trace=trace_s), "test_echo_contact",
        {"phone": "13800009999", "recipient": "敏感收货人"},
    )
    assert res.result == {"ok": True}
    row = _audit_rows(trace_s, db)[-1]
    assert row["action"] == "tool_invoke"
    serialized = json.dumps(row["detail"], ensure_ascii=False)
    assert "13800009999" not in serialized and "敏感收货人" not in serialized
    assert row["detail"]["args_summary"]["phone"] == "[REDACTED]"
    assert row["detail"]["args_summary"]["recipient"] == "[REDACTED]"
    assert len(row["detail"]["args_digest"]) == 64