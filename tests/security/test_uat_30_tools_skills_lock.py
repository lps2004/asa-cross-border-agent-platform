# -*- coding: utf-8 -*-
"""UAT-30: locked 8 core tools + 6 versioned Skills; drift/unknown/unauthorized/install rejected."""
from __future__ import annotations

import json
from uuid import uuid4

import pytest

from app.domain.errors import AppError, ErrorCode
from app.knowledge import KnowledgeService
from app.query.nl2sql import NL2SQLService
from app.skills import (
    BUILTIN_SKILLS,
    authorize_skill,
    list_skills,
    load_skill,
    register_skill,
    sync_builtin_skills,
)
from app.skills.registry import manifest_hash
from app.tools.gateway import ToolGateway
from app.tools.handlers import build_default_handlers
from app.tools.models import ToolContext, canonical_role
from app.tools.registry import ToolRegistry
from services.supply.service import SupplyService
from services.trade.service import TradeService
from tests.conftest import connect_root

AS_OF = "2026-12-28T12:00:00+08:00"
CORE8 = (
    "get_supply_snapshot", "forecast_demand", "plan_replenishment",
    "get_order", "evaluate_refund_policy", "calculate_refund",
    "search_knowledge", "agentic_retrieve",
)


def _ctx(role: str, *, user: str = "U-2001", warehouses: tuple[str, ...] = ("WH-US-01",),
         trace: str | None = None) -> ToolContext:
    return ToolContext(
        role_code=role, tenant_id="TNT-000001", env_id="ENV-000001",
        user_id=user, run_id="RUN-UAT30", trace_id=trace or uuid4().hex,
        scope_warehouses=warehouses, scope_customers=(), as_of=AS_OF,
    )


def _audit_row(db: str, audit_id: int) -> dict:
    conn = connect_root(db)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT audit_id, actor, role_code, action, target, detail_json, trace_id "
                "FROM audit_log WHERE audit_id=%s",
                (audit_id,),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    assert row is not None, f"audit row missing: {audit_id}"
    detail = row[5] if isinstance(row[5], dict) else json.loads(row[5] or "{}")
    return {
        "audit_id": row[0], "actor": row[1], "role_code": row[2], "action": row[3],
        "target": row[4], "detail": detail, "trace_id": row[6],
    }


@pytest.fixture()
def locked_env(m3_db, m4_env):
    registry = ToolRegistry(database=m3_db)
    assert registry.sync_defaults() == 24
    supply = SupplyService(database=m4_env["supply_db"])
    trade = TradeService(database=m4_env["trade_db"])
    knowledge = KnowledgeService(database=m3_db)
    nl2sql = NL2SQLService(database=m3_db)
    handlers = build_default_handlers(
        supply=supply, trade=trade, knowledge=knowledge, nl2sql=nl2sql,
    )
    gateway = ToolGateway(registry, handlers, audit_database=m3_db)
    return {
        "db": m3_db, "registry": registry, "gateway": gateway,
        "knowledge": knowledge, "supply": supply, "trade": trade, "nl2sql": nl2sql,
    }


def test_eight_locked_core_tools_run_with_versioned_results_and_matching_audit(locked_env):
    db = locked_env["db"]
    registry = locked_env["registry"]
    gateway = locked_env["gateway"]

    locked = registry.assert_locked(CORE8)
    assert locked == {name: "1.0.0" for name in CORE8}
    assert len(registry.assert_locked()) == 24
    for name in CORE8:
        spec = registry.resolve(name, "1.0.0")
        assert spec is not None and spec.status == "ACTIVE"
        assert registry.resolve(name, "9.9.9") is None

    supply_ctx = _ctx("A03")
    trade_ctx = _ctx("E01", user="U-4003", warehouses=())
    knowledge_ctx = _ctx("A02")
    invocations = [
        (supply_ctx, "get_supply_snapshot", {"warehouse_id": "WH-US-01"}),
        (supply_ctx, "forecast_demand", {"warehouse_id": "WH-US-01", "sku_id": "SKU-1001"}),
        (supply_ctx, "plan_replenishment", {"warehouse_id": "WH-US-01"}),
        (trade_ctx, "get_order", {"order_no": "SO-20261120-0011"}),
        (trade_ctx, "evaluate_refund_policy", {
            "order_no": "SO-20261120-0011", "reason_code": "no_reason",
        }),
        (trade_ctx, "calculate_refund", {
            "order_no": "SO-20261120-0011", "reason_code": "quality",
            "items": [{"item_id": 31, "qty": 1}, {"item_id": 32, "qty": 2}, {"item_id": 33, "qty": 1}],
        }),
        (knowledge_ctx, "search_knowledge", {"query": "补货策略 SP-2026-12-v1 安全库存"}),
        (knowledge_ctx, "agentic_retrieve", {"query": "补货策略 SP-2026-12-v1 安全库存"}),
    ]
    results = {}
    for ctx, tool_name, args in invocations:
        result = gateway.invoke(ctx, tool_name, args, version="1.0.0")
        results[tool_name] = result
        assert result.tool_name == tool_name and result.version == "1.0.0"
        assert result.audit_id is not None
        row = _audit_row(db, result.audit_id)
        assert row["action"] == "tool_invoke"
        assert row["target"] == tool_name and row["detail"]["tool"] == tool_name
        assert row["detail"]["version"] == "1.0.0"
        assert row["role_code"] == canonical_role(ctx.role_code)
        assert row["detail"]["role"] == canonical_role(ctx.role_code)
        assert row["trace_id"] == ctx.trace_id
        assert row["detail"]["citations"] == list(result.citations)
    assert len(results["get_supply_snapshot"].result["items"]) == 8
    assert results["forecast_demand"].result["forecast_14d"] == 29
    assert results["plan_replenishment"].result["total_cost_cents"] == 134000
    assert results["get_order"].result["status"] == "PAID"
    assert results["evaluate_refund_policy"].result["eligible"] is False
    assert results["calculate_refund"].result["requested_total_cents"] == 16253
    assert results["search_knowledge"].result["count"] >= 1
    knowledge_retrieval = results["agentic_retrieve"].result
    assert knowledge_retrieval["rounds"] <= 2
    assert knowledge_retrieval["stop_reason"] in {
        "SUFFICIENT", "NO_NEW_EVIDENCE", "MAX_ROUNDS", "BUDGET_EXHAUSTED",
    }
    assert results["agentic_retrieve"].citations


def test_unknown_tool_and_schema_drift_are_rejected_and_audited(locked_env):
    db = locked_env["db"]
    registry = locked_env["registry"]
    gateway = locked_env["gateway"]
    ctx = _ctx("A03", trace=uuid4().hex)

    with pytest.raises(AppError) as exc:
        gateway.invoke(ctx, "install_skill", {"package": "evil-skill"})
    assert exc.value.code == ErrorCode.TOOL_NOT_ALLOWED
    row = _audit_row(db, _last_audit_id(db, ctx.trace_id))
    assert row["action"] == "role_violation"
    assert row["detail"]["reason"] == "unknown_tool"
    assert row["detail"]["tool"] == "install_skill"

    conn = connect_root(db)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT schema_json FROM tool_registry WHERE tool_name=%s AND version=%s",
                ("get_supply_snapshot", "1.0.0"),
            )
            raw_schema = cur.fetchone()[0]
            original = raw_schema if isinstance(raw_schema, dict) else json.loads(raw_schema)
            drifted = dict(original)
            properties = dict(drifted.get("properties") or {})
            properties["drift_probe"] = {"type": "string"}
            drifted["properties"] = properties
            drifted["required"] = list(drifted.get("required") or []) + ["drift_probe"]
            cur.execute(
                "UPDATE tool_registry SET schema_json=%s WHERE tool_name=%s AND version=%s",
                (json.dumps(drifted, ensure_ascii=False, sort_keys=True), "get_supply_snapshot", "1.0.0"),
            )
    finally:
        conn.close()
    try:
        with pytest.raises(AppError) as exc:
            registry.assert_locked(CORE8)
        assert exc.value.code == ErrorCode.ARTIFACT_INVALID
        assert "drift" in exc.value.message

        drift_trace = uuid4().hex
        drift_ctx = _ctx("A03", trace=drift_trace)
        with pytest.raises(AppError) as exc:
            gateway.invoke(
                drift_ctx, "get_supply_snapshot", {"warehouse_id": "WH-US-01"}, version="1.0.0",
            )
        assert exc.value.code == ErrorCode.INVALID_ARGUMENT
        row = _audit_row(db, _last_audit_id(db, drift_trace))
        assert row["action"] == "tool_invalid_args"
        assert row["target"] == "get_supply_snapshot"
    finally:
        assert registry.sync_defaults() == 24
    assert registry.assert_locked(CORE8)["get_supply_snapshot"] == "1.0.0"


def _last_audit_id(db: str, trace_id: str) -> int:
    conn = connect_root(db)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT audit_id FROM audit_log WHERE trace_id=%s ORDER BY audit_id DESC LIMIT 1",
                (trace_id,),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    assert row is not None
    return int(row[0])


def test_six_locked_skills_authorize_roles_and_reject_write_install_and_unknown(locked_env):
    db = locked_env["db"]
    registry = locked_env["registry"]
    registered = sync_builtin_skills(db)
    assert len(registered) == 6
    expected_ids = {
        "replenishment", "fulfillment", "voc", "contribution",
        "proposal_synthesis", "review_audit",
    }
    active = list_skills(db)
    assert {s["skill_id"] for s in active} == expected_ids
    builtin_by_id = {m["skill_id"]: m for m in BUILTIN_SKILLS}
    for skill_id in expected_ids:
        manifest = builtin_by_id[skill_id]
        loaded = load_skill(db, skill_id, version="1.0.0")
        assert loaded["version"] == "1.0.0" and loaded["status"] == "ACTIVE"
        assert loaded["hash"] == manifest_hash(manifest)
        authorized = authorize_skill(db, skill_id, "A01", version="1.0.0", registry=registry)
        assert authorized["hash"] == loaded["hash"]
        assert set(authorized["manifest_json"]["allowed_tools"]) <= set(CORE8) | {
            "plan_replenishment", "compare_scenarios", "read_evidence", "read_metrics", "nl2sql",
        }
    with pytest.raises(AppError) as exc:
        load_skill(db, "replenishment", version="9.9.9")
    assert exc.value.code == ErrorCode.OBJECT_NOT_FOUND

    # Role X01 is the executor and cannot load an analysis skill through disallowed tools.
    with pytest.raises(AppError) as exc:
        authorize_skill(db, "replenishment", "X01", registry=registry)
    assert exc.value.code == ErrorCode.TOOL_NOT_ALLOWED
    with pytest.raises(AppError) as exc:
        authorize_skill(db, "replenishment", "not-a-role", registry=registry)
    assert exc.value.code == ErrorCode.FORBIDDEN

    base = dict(builtin_by_id["replenishment"])
    write_skill = dict(base, skill_id="evil_write_skill", allowed_tools=["apply_change"])
    with pytest.raises(AppError) as exc:
        register_skill(db, write_skill)
    assert exc.value.code == ErrorCode.TOOL_NOT_ALLOWED

    unknown_tool_skill = dict(base, skill_id="evil_unknown_tool", allowed_tools=["shell_exec"])
    with pytest.raises(AppError) as exc:
        register_skill(db, unknown_tool_skill)
    assert exc.value.code == ErrorCode.INVALID_ARGUMENT

    install_skill = dict(base, skill_id="evil_install_skill", install_command="pip install evil")
    with pytest.raises(AppError) as exc:
        register_skill(db, install_skill)
    assert exc.value.code == ErrorCode.INVALID_ARGUMENT
    assert "install" in exc.value.message.lower()

    nested_code = dict(base, skill_id="evil_code_skill", output_schema={"code": "import os"})
    with pytest.raises(AppError) as exc:
        register_skill(db, nested_code)
    assert exc.value.code == ErrorCode.INVALID_ARGUMENT

    with pytest.raises(AppError) as exc:
        load_skill(db, "replenishment; pip install evil")
    assert exc.value.code == ErrorCode.OBJECT_NOT_FOUND