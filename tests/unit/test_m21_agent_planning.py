# -*- coding: utf-8 -*-
"""M21 unit: replenishment-planning scene routing, DAG, read-only tool specs and handlers."""
from __future__ import annotations

import json

import pytest

from app.agents.artifacts import validate_artifact
from app.agents.contracts import evaluate_hard_checks
from app.agents.dag import build_dag
from app.agents.scenes import route_scene
from app.domain.errors import AppError, ErrorCode
from app.tools.definitions import CORE_TOOL_SPECS, SUPPLY_READ_ROLES, get_spec
from app.tools.handlers import build_default_handlers
from app.tools.models import ToolContext


def _ctx(role: str = "A03", warehouses=("WH-US-01",)) -> ToolContext:
    return ToolContext(
        role_code=role, tenant_id="TNT-000001", env_id="ENV-000001",
        user_id="U-2001", run_id="ANL-M21", trace_id="trace-m21",
        scope_warehouses=tuple(warehouses), as_of="2026-12-28T12:00:00+08:00",
    )


def test_scene_routing_plan_keywords_and_legacy_scenes_unchanged():
    assert route_scene("请为 WH-US-01 做一份补货规划", None) == "REPLENISHMENT_PLAN"
    assert route_scene("看看 WH-US-01 的补货方案", None) == "REPLENISHMENT_PLAN"
    assert route_scene("WH-US-01 应该如何补货", None) == "REPLENISHMENT_PLAN"
    assert route_scene("任意问题", "replenishment_plan") == "REPLENISHMENT_PLAN"
    # Frozen legacy routing must not regress.
    assert route_scene("请为 WH-US-01 制定补货建议", None) == "REPLENISHMENT"
    assert route_scene("补货和履约风险一起看", None) == "JOINT"
    assert route_scene("请做履约、VOC、经营贡献和补货的联合分析", None) == "JOINT"
    assert route_scene("补货规划结合履约风险一起看", None) == "JOINT"


def test_plan_dag_uses_same_active_roles_as_replenishment_but_isolated_scene():
    dag = build_dag("REPLENISHMENT_PLAN")
    assert dag["scene"] == "REPLENISHMENT_PLAN"
    assert dag["active_roles"] == ["A01", "A02", "A03", "A07", "A08"]
    a07 = next(n for n in dag["nodes"] if n["role_code"] == "A07")
    assert a07["depends_on"] == ["A02", "A03"]
    skipped = [n for n in dag["nodes"] if n["status"] == "SKIPPED"]
    assert {n["role_code"] for n in skipped} == {"A04", "A05", "A06"}


def test_plan_tools_are_read_only_supply_tools_and_never_write_tools():
    names = {s.tool_name for s in CORE_TOOL_SPECS}
    assert len(names) == len(CORE_TOOL_SPECS) == 29
    for name in ("replenishment_workbench", "procurement_overview"):
        spec = get_spec(name)
        assert spec is not None
        assert spec.kind == "READ"
        assert spec.allowed_roles == SUPPLY_READ_ROLES
        assert spec.status == "ACTIVE"
        assert spec.schema["required"] == ["warehouse_id"]
        assert spec.schema["additionalProperties"] is False
        assert spec.schema["properties"]["warehouse_id"]["pattern"] == "^WH-[A-Za-z0-9-]+$"
    assert "sku_ids" in get_spec("replenishment_workbench").schema["properties"]
    assert "sku_ids" not in get_spec("procurement_overview").schema["properties"]
    # Analysis roles never receive write tools.
    for write_name in ("stage_replenishment", "stage_refund_change", "apply_change"):
        assert all(role not in get_spec(write_name).allowed_roles for role in SUPPLY_READ_ROLES)


class _FakeSupply:
    database = "fake_supply"

    def __init__(self) -> None:
        self.calls = []

    def replenishment_workbench(self, warehouse_id, *, sku_ids=None, as_of=None):
        self.calls.append((warehouse_id, sku_ids, as_of))
        return {
            "policy_version": "SP-2027-04-v5",
            "plan_calc_id": "CALC-ABC",
            "as_of": "2026-12-28",
            "warehouse_id": warehouse_id,
            "snapshot_version": 1,
            "snapshot_hash": "a" * 64,
            "summary": {"sku_total": 1, "suggestion_count": 1},
            "total_cost_cents": 1000,
            "budget_cents": 500000,
            "budget_ok": True,
            "budget_exceeded": False,
            "no_replenish_needed": False,
            "error_code": None,
            "suggestions": [{
                "sku_id": "SKU-1001", "supplier_id": "SUP-01", "classification": "STOCKOUT_RISK",
                "suggested_qty": 40, "transport": "air", "est_cost_cents": 1000,
                "arrival_date": "2027-01-04", "latest_order_date": "2026-12-27",
                "order_urgent": True, "stockout_date": "2027-01-03",
                "arrival_after_stockout": True, "supply_blocked": False,
                "block_reasons": [], "projection": [{"date": "2026-12-28"}] * 37,
            }],
            "lines": [],
            "citations": ["snapshot:1:inventory_items", "policy:SP-2027-04-v5"],
            "assumptions": ["assumption"],
        }


class _FakeProcurement:
    def __init__(self) -> None:
        self.calls = []

    def overview(self, warehouse_id, *, as_of=None):
        self.calls.append((warehouse_id, as_of))
        return {
            "warehouse_id": warehouse_id,
            "warehouse_name": "US Warehouse",
            "as_of": "2026-12-28",
            "snapshot_version": 1,
            "snapshot_hash": "a" * 64,
            "scorecard_window_days": 90,
            "scorecard_min_sample": 3,
            "summary": {"order_count": 1, "scored_supplier_count": 0},
            "orders": [{
                "po_no": "PO-1", "supplier_id": "SUP-01", "status": "PARTIAL",
                "is_overdue": True, "overdue_days": 2, "qc_exception": False,
                "qc_exception_reasons": [], "has_qty_discrepancy": False,
                "qty_discrepancy_reasons": [], "ordered_qty": 10, "received_qty": 5,
                "expected_arrival_date": "2026-12-26", "timeline": ["x"] * 50,
            }],
            "suppliers": [{
                "supplier_id": "SUP-01", "supplier_name": "Supplier One",
                "status": "INSUFFICIENT_SAMPLE", "score": None, "on_time_rate_bps": None,
                "sample_size": 1, "min_sample": 3, "overdue_po_count": 1,
                "qc_exception_po_count": 0, "qty_discrepancy_po_count": 0,
                "open_po_count": 1, "window_days": 90, "message": "样本不足",
                "extra_huge": "x" * 5000,
            }],
            "citations": ["purchase_orders:WH-US-01:1", "purchase_order:PO-1"],
        }


def test_handlers_enforce_warehouse_scope_and_return_compact_cited_payloads():
    supply = _FakeSupply()
    procurement = _FakeProcurement()
    handlers = build_default_handlers(supply=supply, procurement=procurement)
    ctx = _ctx("A03")
    workbench = handlers["replenishment_workbench"](ctx, {"warehouse_id": "WH-US-01"})
    assert workbench.citations == ("snapshot:1:inventory_items", "policy:SP-2027-04-v5")
    assert "citations" not in workbench.result
    assert workbench.result["policy_version"] == "SP-2027-04-v5"
    sku = workbench.result["suggestions"][0]
    assert sku["suggested_qty"] == 40 and sku["supplier_id"] == "SUP-01"
    assert "projection" not in sku
    assert supply.calls[-1] == ("WH-US-01", None, "2026-12-28T12:00:00+08:00")

    overview = handlers["procurement_overview"](ctx, {"warehouse_id": "WH-US-01"})
    assert overview.citations == ("purchase_orders:WH-US-01:1", "purchase_order:PO-1")
    assert "citations" not in overview.result
    sup = overview.result["suppliers"][0]
    assert sup["status"] == "INSUFFICIENT_SAMPLE" and sup["score"] is None
    assert "extra_huge" not in sup
    assert "timeline" not in overview.result["orders"][0]
    assert len(json.dumps(overview.result, ensure_ascii=False).encode("utf-8")) < 20 * 1024

    for tool in ("replenishment_workbench", "procurement_overview"):
        with pytest.raises(AppError) as exc:
            handlers[tool](_ctx("A03", warehouses=("WH-DE-01",)), {"warehouse_id": "WH-US-01"})
        assert exc.value.code == ErrorCode.OBJECT_NOT_FOUND


def _planning_fixtures():
    bundle = {
        "items": [{
            "type": "METRIC", "source_id": "snapshot:SNP-000001", "source_version": "v1",
            "citation": "snapshot:1:inventory_items", "summary": "快照读取成功", "payload": {},
        }, {
            "type": "SQL", "source_id": "nl2sql:inventory_available_total", "source_version": "v1",
            "citation": "sql:lineage:inventory_available_total", "summary": "指标查询",
            "payload": {"rows": [{"value": "480.000000", "unit": "qty"}]},
        }],
        "gaps": [],
        "quality": {"snapshot_id": "SNP-000001", "snapshot_hash": "b" * 64, "status": "READY"},
    }
    planning = {
        "policy_version": "SP-2027-04-v5",
        "base_summary": "WH-US-01 基于 SP-2027-04-v5：1 个正建议。",
        "blocked_sku_ids": [],
        "blocked_skus": [],
        "supplier_risks": [{
            "supplier_id": "SUP-01", "supplier_name": "Supplier One",
            "status": "INSUFFICIENT_SAMPLE", "score": None, "on_time_rate_bps": None,
            "sample_size": 0, "min_sample": 3, "overdue_po_count": 1,
            "qc_exception_po_count": 0, "qty_discrepancy_po_count": 0,
            "risk_notes": ["样本不足，暂不评分"],
        }],
        "risk_notes": ["供应商 SUP-01：样本不足"],
        "recommended_actions": ["按 SP-2027-04-v5 基准建议提交人工审批。"],
        "scope_basis": "V5_WORKBENCH_POSITIVE_SUGGESTIONS",
    }
    proposal = {
        "action": "replenishment", "domain": "supply",
        "target": {"warehouse_id": "WH-US-01", "sku_ids": ["SKU-1001"]},
        "params": {
            "suggestions": [{
                "sku_id": "SKU-1001", "classification": "STOCKOUT_RISK",
                "suggested_qty": 40, "transport": "air", "est_cost_cents": 4000,
            }],
            "total_cost_cents": 4000, "budget_cents": 500000, "budget_ok": True,
            "policy_version": "SP-2027-04-v5", "planning": planning,
        },
        "calc_id": "CALC-1", "policy_version": "SP-2027-04-v5", "snapshot_version": 1,
        "snapshot_hash": "b" * 64, "expected_payload_hash": "c" * 64,
        "evidence_refs": ["snapshot:1:inventory_items"],
    }
    report = {
        "title": "WH-US-01 补货规划报告（v5 规则基准 + 履约风险）",
        "summary": "1 个 SKU 正建议。", "facts": ["基准口径"], "hypotheses": ["假设"],
        "limitations": ["Agent 不改写 v5 数量，不冻结/审批/执行。"],
        "findings": [{
            "sku_id": "SKU-1001", "classification": "STOCKOUT_RISK",
            "suggested_qty": 40, "transport": "air", "est_cost_cents": 4000,
            "citation": "snapshot:1:inventory_items",
        }],
        "metrics": [],
        "citations": ["snapshot:1:inventory_items", "sql:lineage:inventory_available_total"],
        "scope": {
            "tenant_id": "TNT-000001", "env_id": "ENV-000001", "warehouse_id": "WH-US-01",
            "sku_ids": [], "snapshot_id": "SNP-000001", "policy_version": "SP-2027-04-v5",
            "as_of": "2026-12-28T12:00:00+08:00",
        },
        "evidence_bundle_artifact_id": "ART-EV", "proposal_brief_artifact_id": "ART-PR",
        "revision": 0, "revision_notes": [],
    }
    return report, bundle, proposal


def test_planning_proposal_schema_and_hard_checks_reject_write_fields_or_fake_scores():
    report, bundle, proposal = _planning_fixtures()
    validate_artifact("PROPOSAL_BRIEF", proposal)
    assert evaluate_hard_checks(report, bundle, proposal) == {"ok": True, "issues": []}

    report, bundle, proposal = _planning_fixtures()
    proposal["params"]["planning"]["change_id"] = "CHG-1"
    codes = {i["code"] for i in evaluate_hard_checks(report, bundle, proposal)["issues"]}
    assert "WRITE_IN_PROPOSAL" in codes

    report, bundle, proposal = _planning_fixtures()
    proposal["params"]["planning"]["supplier_risks"][0]["score"] = 88.0
    codes = {i["code"] for i in evaluate_hard_checks(report, bundle, proposal)["issues"]}
    assert "SUPPLIER_SCORE_FABRICATED" in codes

    report, bundle, proposal = _planning_fixtures()
    risk = proposal["params"]["planning"]["supplier_risks"][0]
    risk.update({"status": "SCORED", "score": 90.0, "on_time_rate_bps": 9000, "sample_size": 1, "min_sample": 3})
    codes = {i["code"] for i in evaluate_hard_checks(report, bundle, proposal)["issues"]}
    assert "SUPPLIER_SCORE_FABRICATED" in codes

    report, bundle, proposal = _planning_fixtures()
    report["change_id"] = "CHG-1"
    codes = {i["code"] for i in evaluate_hard_checks(report, bundle, proposal)["issues"]}
    assert "WRITE_IN_PROPOSAL" in codes
