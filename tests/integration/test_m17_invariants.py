# -*- coding: utf-8 -*-
"""M17 invariant checker: canonical clean state and reversible tamper detection."""
from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace

import pytest

from app.decisions.service import ChangeService
from app.execution.service import ExecutionService
from app.quality.invariants import check_invariants
from services.crm.service import CrmTicketService
from services.supply.service import SupplyService
from services.trade.service import TradeService
import pymysql
from scripts import _env

AS_OF = "2026-12-28T12:00:00+08:00"
NOW = datetime(2026, 12, 28, 12, 0)


def _exec_sql(database: str, sql: str, params=()):
    kw = _env.mysql_root_config()
    kw["database"] = database
    conn = pymysql.connect(
        autocommit=True,
        cursorclass=pymysql.cursors.DictCursor,
        **kw,
    )
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return list(cur.fetchall()) if cur.description else cur.rowcount
    finally:
        conn.close()


def _violation_codes(report) -> set[str]:
    return {v.code for v in report.violations}


@pytest.fixture
def clean_test_dbs(topology):
    from tests.m4_support import clean_control_m4, reset_supply_trade_test

    control_db = topology["control"]["test_name"]
    reset_supply_trade_test(topology)
    clean_control_m4(control_db)
    try:
        yield topology
    finally:
        clean_control_m4(control_db)
        reset_supply_trade_test(topology)


def test_invariants_clean_on_canonical_test_databases(clean_test_dbs):
    report = check_invariants(env="test")
    assert report.ok, [v.__dict__ for v in report.violations]


def test_invariants_detect_tampered_supply_snapshot(clean_test_dbs):
    topology = clean_test_dbs
    supply_db = topology["supply"]["test_name"]
    before = _exec_sql(
        supply_db,
        "SELECT snapshot_version, on_hand_qty FROM inventory_items "
        "WHERE sku_id='SKU-1001' ORDER BY snapshot_version DESC LIMIT 1",
    )[0]
    version = int(before["snapshot_version"])
    original = int(before["on_hand_qty"])
    try:
        _exec_sql(
            supply_db,
            "UPDATE inventory_items SET on_hand_qty=%s WHERE snapshot_version=%s AND sku_id='SKU-1001'",
            (original + 3, version),
        )
        report = check_invariants(env="test")
        assert "supply_snapshot_hash" in _violation_codes(report)
    finally:
        _exec_sql(
            supply_db,
            "UPDATE inventory_items SET on_hand_qty=%s WHERE snapshot_version=%s AND sku_id='SKU-1001'",
            (original, version),
        )
    assert check_invariants(env="test").ok


def _ensure_graph_projection(intel_db: str, snapshot_id: str = "SNP-000001") -> None:
    rows = _exec_sql(
        intel_db,
        "SELECT hash FROM graph_projections WHERE snapshot_id=%s AND status='READY'",
        (snapshot_id,),
    )
    if rows:
        return
    snapshots = _exec_sql(
        intel_db,
        "SELECT snapshot_id FROM analysis_snapshots WHERE snapshot_id=%s AND status='READY'",
        (snapshot_id,),
    )
    if not snapshots:
        from scripts.seed_m3 import seed_m3_database

        seed_m3_database(intel_db)
    from app.graph.config import Neo4jConfig
    from app.graph.projection import build_projection

    _env.load_env()
    build_projection(snapshot_id, database=intel_db, config=Neo4jConfig.from_env())
    check = _exec_sql(
        intel_db,
        "SELECT hash FROM graph_projections WHERE snapshot_id=%s AND status='READY'",
        (snapshot_id,),
    )
    assert check, f"graph projection fixture failed for {snapshot_id}"


def test_invariants_detect_tampered_graph_projection_hash(clean_test_dbs):
    topology = clean_test_dbs
    intel_db = topology["intel"]["test_name"]
    _ensure_graph_projection(intel_db)
    original = _exec_sql(
        intel_db, "SELECT hash FROM graph_projections WHERE snapshot_id='SNP-000001'"
    )[0]["hash"]
    try:
        _exec_sql(
            intel_db,
            "UPDATE graph_projections SET hash=%s WHERE snapshot_id='SNP-000001'",
            ("0" * 64,),
        )
        report = check_invariants(env="test")
        assert "intel_graph_projection" in _violation_codes(report)
    finally:
        _exec_sql(
            intel_db,
            "UPDATE graph_projections SET hash=%s WHERE snapshot_id='SNP-000001'",
            (original,),
        )
    assert check_invariants(env="test").ok


def test_invariants_detect_bad_mutation_receipt(clean_test_dbs):
    topology = clean_test_dbs
    control_db = topology["control"]["test_name"]
    _exec_sql(
        control_db,
        "INSERT INTO mutation_receipts (caller_fingerprint, request_id, method, path, payload_hash, "
        "status, response_status, response_json, created_at, completed_at) "
        "VALUES (%s,%s,'POST','/api/v1/test',%s,'pending',200,%s,NOW(3),NOW(3))",
        ("a" * 64, "m17-bad-receipt", "b" * 64, json.dumps({"ok": True})),
    )
    try:
        report = check_invariants(env="test")
        assert "control_mutation_receipt" in _violation_codes(report)
    finally:
        _exec_sql(
            control_db,
            "DELETE FROM mutation_receipts WHERE caller_fingerprint=%s AND request_id=%s",
            ("a" * 64, "m17-bad-receipt"),
        )
    assert check_invariants(env="test").ok


def test_invariants_detect_bad_analysis_task(clean_test_dbs):
    topology = clean_test_dbs
    intel_db = topology["intel"]["test_name"]
    analysis_id = "ANL-M17-BADTASK"
    _exec_sql(
        intel_db,
        "INSERT INTO analysis_tasks (analysis_id, tenant_id, env_id, user_id, session_id, run_id, "
        "question, status, mode, budget_json, plan_version, snapshot_id, report_id, created_at, finished_at) "
        "VALUES (%s,'TNT-000001','ENV-000001','U-2001',NULL,NULL,'m17 invariant probe','COMPLETED','rule',%s,1,NULL,NULL,NOW(3),NULL)",
        (analysis_id, json.dumps({})),
    )
    try:
        report = check_invariants(env="test")
        assert "intel_analysis_task" in _violation_codes(report)
    finally:
        _exec_sql(intel_db, "DELETE FROM analysis_tasks WHERE analysis_id=%s", (analysis_id,))
    assert check_invariants(env="test").ok


def _m4_services(env) -> SimpleNamespace:
    supply = SupplyService(database=env["supply_db"])
    trade = TradeService(database=env["trade_db"])
    crm = CrmTicketService(env["crm_path"])
    changes = ChangeService(env["control_db"], supply=supply, trade=trade)
    execution = ExecutionService(env["control_db"], supply=supply, trade=trade, crm=crm)
    return SimpleNamespace(supply=supply, changes=changes, execution=execution)


def test_invariants_detect_applied_change_without_execution(m4_env):
    from app.agents.execution import ExecutionControl

    svc = _m4_services(m4_env)
    control = ExecutionControl(database=m4_env["control_db"])
    session_id = "SES-M17-INV"
    run_id = control.create_run(session_id, "U-2001")
    plan = svc.supply.plan_replenishment("WH-US-01", as_of=AS_OF)
    skus = [s["sku_id"] for s in plan["suggestions"]]
    assert len(skus) >= 2
    plan = svc.supply.plan_replenishment("WH-US-01", sku_ids=skus, as_of=AS_OF)
    stage = svc.changes.stage_replenishment(
        session_id, run_id, "U-2001", "WH-US-01", skus,
        plan_calc_id=plan["plan_calc_id"], now=NOW,
    )
    svc.changes.decide_gate(
        stage["gate_id"], decision="approve", decided_by="A-01",
        actor_role="MANAGER", consumer_generation=stage["consumer_generation"], now=NOW,
    )
    applied = svc.execution.apply_change(
        stage["change_id"], actor_role="X01", consumer_generation=3,
        now=datetime(2026, 12, 28, 12, 1),
    )
    assert applied["receipt"]
    assert check_invariants(env="test").ok

    _exec_sql(
        m4_env["control_db"],
        "DELETE FROM attempts WHERE execution_id IN (SELECT execution_id FROM executions WHERE change_id=%s)",
        (stage["change_id"],),
    )
    _exec_sql(m4_env["control_db"], "DELETE FROM executions WHERE change_id=%s", (stage["change_id"],))
    report = check_invariants(env="test")
    assert "control_applied_missing_execution" in _violation_codes(report)
    assert "cross_schema_receipt" in _violation_codes(report)
