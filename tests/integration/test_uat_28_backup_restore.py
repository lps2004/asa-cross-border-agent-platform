# -*- coding: utf-8 -*-
"""UAT-28: real MySQL backup/restore drill + write-pause gate (test schemas only)."""
from __future__ import annotations

import json
import os
import shutil
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import pymysql
import pytest

from app.agents.engine import AnalysisEngine, AnalysisRequest
from app.agents.execution import ExecutionControl
from app.agents.model_handlers import default_rule_handler, default_scripted_handler
from app.decisions.service import ChangeService
from app.domain.errors import AppError, ErrorCode
from app.execution.service import ExecutionService
from app.intelligence.model_gateway import ModelConfig, ModelGateway
from scripts import seed_fixtures, seed_m3
from scripts._env import load_env
from scripts.backup_restore_drill import (
    DEFAULT_TEST_DATABASES,
    backup_databases,
    collect_db_fingerprint,
    restore_database,
    truncate_all_tables,
    validate_test_databases,
)
from services.crm.service import CrmTicketService
from services.supply.service import SupplyService
from services.trade.service import TradeService
from tests.conftest import connect_root
from tests.m3_support import clean_intel_m3
from tests.m4_support import clean_control_m4, reset_supply_trade_test

ROOT = Path(__file__).resolve().parents[2]
AS_OF = "2026-12-28T12:00:00+08:00"
NOW = datetime(2026, 12, 28, 12, 0)
REFUND_AS_OF = "2026-11-24T12:00:00+08:00"
REFUND_NOW = datetime(2026, 11, 24, 12, 0)


def _rows(db: str, sql: str, params: tuple = ()) -> list[dict]:
    conn = connect_root(db)
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(sql, params)
            return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def _json_default(value):
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _checksum(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=_json_default)


def _stage_approved_supply(changes, control, supply, tag: str, skus: list[str], now: datetime):
    plan = supply.plan_replenishment("WH-US-01", sku_ids=skus, as_of=AS_OF)
    sid = f"SES-UAT28-{tag}"
    run_id = control.create_run(sid, "U-2001")
    stage = changes.stage_replenishment(
        sid, run_id, "U-2001", "WH-US-01", skus,
        plan_calc_id=plan["plan_calc_id"], now=now,
    )
    approved = changes.decide_gate(
        stage["gate_id"], decision="approve", decided_by="A-01", actor_role="MANAGER",
        consumer_generation=stage["consumer_generation"],
        decision_json={"approved_sku_ids": sorted(skus)}, now=now,
    )
    return stage, approved


def test_uat_28_backup_restore_drill_and_write_pause_gate(topology, tmp_path):
    load_env()
    names = validate_test_databases(DEFAULT_TEST_DATABASES)
    with pytest.raises(ValueError):
        validate_test_databases(("asa_control", "asa_supply_test", "asa_trade_test", "asa_intel_test"))
    with pytest.raises(ValueError):
        validate_test_databases(("asa_control_test", "asa_supply_test", "asa_trade_test", "asa_other_test"))

    control_db = topology["control"]["test_name"]
    supply_db = topology["supply"]["test_name"]
    trade_db = topology["trade"]["test_name"]
    intel_db = topology["intel"]["test_name"]
    assert {control_db, supply_db, trade_db, intel_db} == set(names)
    backup_dir = ROOT / "data" / "backups" / f"uat28_{uuid.uuid4().hex[:8]}"

    reset_supply_trade_test(topology)
    clean_control_m4(control_db)
    clean_intel_m3(intel_db)
    seed_fixtures.seed_target("test", topology)
    seed_m3.seed_m3_database(intel_db)
    try:
        # 1) Real intel analysis evidence (M3 rule engine persists report/claims/evidence).
        gateway = ModelGateway(
            ModelConfig(mode="rule"),
            rule_handler=default_rule_handler, scripted_handler=default_scripted_handler,
        )
        analysis = AnalysisEngine(database=intel_db, model_gateway=gateway).run(
            AnalysisRequest(
                tenant_id="TNT-000001", env_id="ENV-000001", user_id="U-2001",
                question="分析履约风险", warehouse_id="WH-US-01", as_of=AS_OF, scene="FULFILLMENT",
            )
        )
        assert analysis.status == "COMPLETED" and analysis.verdict == "PASS"
        evidence_pre = _rows(
            intel_db,
            "SELECT evidence_id, analysis_id, source_type, source_id, excerpt FROM evidence_refs "
            "WHERE analysis_id=%s ORDER BY evidence_id", (analysis.analysis_id,),
        )
        reports_pre = _rows(
            intel_db, "SELECT report_id, analysis_id, snapshot_id, status FROM analysis_reports "
            "WHERE analysis_id=%s ORDER BY report_id", (analysis.analysis_id,),
        )
        claims_pre = _rows(
            intel_db, "SELECT claim_id, report_id, claim_type FROM report_claims "
            "WHERE report_id=%s ORDER BY claim_id", (analysis.report_id,),
        )
        assert evidence_pre and reports_pre and claims_pre

        # 2) Real M4 executions: applied supply change + approved-pending supply change + applied trade refund.
        supply = SupplyService(database=supply_db)
        trade = TradeService(database=trade_db)
        crm = CrmTicketService(tmp_path / "crm_sandbox.sqlite3")
        changes = ChangeService(control_db, supply=supply, trade=trade)
        execution = ExecutionService(control_db, supply=supply, trade=trade, crm=crm)
        control = ExecutionControl(database=control_db)

        c1, ap1 = _stage_approved_supply(changes, control, supply, "APPLIED", ["SKU-1001", "SKU-1003"], NOW)
        out1 = execution.apply_change(
            c1["change_id"], actor_role="X01", consumer_generation=ap1["consumer_generation"],
            now=NOW + timedelta(minutes=1),
        )
        assert out1["state"] == "SUCCEEDED"
        receipt1 = out1["receipt"]

        c2, ap2 = _stage_approved_supply(changes, control, supply, "PENDING", ["SKU-1005"], NOW)
        assert ap2["change_status"] == "APPROVED"

        refund_run = control.create_run("SES-UAT28-REFUND", "U-4001")
        rf_stage = changes.stage_refund(
            "SES-UAT28-REFUND", refund_run, "U-4001", "SO-20261120-0001", "quality",
            [{"item_id": 2, "qty": 1}], as_of=REFUND_AS_OF, now=REFUND_NOW,
        )
        assert rf_stage["risk_tier"] == "R1" and rf_stage["gate_kind"] == "user_confirm"
        rf_approved = changes.decide_gate(
            rf_stage["gate_id"], decision="approve", decided_by="U-4001", actor_role="BUYER",
            consumer_generation=rf_stage["consumer_generation"], now=REFUND_NOW + timedelta(minutes=1),
        )
        rf_out = execution.apply_change(
            rf_stage["change_id"], actor_role="X01",
            consumer_generation=rf_approved["consumer_generation"],
            now=REFUND_NOW + timedelta(minutes=2),
        )
        assert rf_out["state"] == "SUCCEEDED" and rf_out["receipt"]["amount_cents"] == 2597

        # 3) Record key mappings before backup/loss.
        pre_mapping = {
            "evidence": evidence_pre,
            "reports": reports_pre,
            "claims": claims_pre,
            "changes": _rows(
                control_db,
                "SELECT change_id, action, status, amount_cents FROM changes ORDER BY change_id",
            ),
            "gates": _rows(
                control_db,
                "SELECT gate_id, change_id, status, decision FROM gates ORDER BY gate_id",
            ),
            "executions": _rows(
                control_db,
                "SELECT change_id, state, error_code FROM executions ORDER BY change_id",
            ),
            "attempts_count": _rows(control_db, "SELECT COUNT(*) AS n FROM attempts")[0]["n"],
            "replenish_receipt": _rows(
                supply_db,
                "SELECT idempotency_key, change_id, receipt_json FROM replenish_executions "
                "WHERE idempotency_key=%s", (c1["change_id"],),
            ),
            "purchase_orders": _rows(
                supply_db,
                "SELECT po_no, supplier_id, total_amount_cents FROM purchase_orders "
                "WHERE idempotency_key=%s ORDER BY po_no", (c1["change_id"],),
            ),
            "shipping_orders": _rows(
                supply_db,
                "SELECT shipping_no, supplier_id, transport_mode FROM shipping_orders "
                "WHERE idempotency_key=%s ORDER BY shipping_no", (c1["change_id"],),
            ),
            "refund": _rows(
                trade_db,
                "SELECT refund_no, idempotency_key, amount_cents FROM refunds "
                "WHERE idempotency_key=%s", (rf_stage["change_id"],),
            ),
        }
        assert pre_mapping["replenish_receipt"] and pre_mapping["purchase_orders"]
        assert pre_mapping["shipping_orders"] and pre_mapping["refund"]
        assert receipt1["total_amount_cents"] > 0 and pre_mapping["attempts_count"] >= 2
        assert len(pre_mapping["changes"]) == 3 and len(pre_mapping["executions"]) == 2

        pre_fp = collect_db_fingerprint(names)
        assert pre_fp["total_tables"] == 95 and pre_fp["total_views"] == 1 and pre_fp["total_triggers"] == 29
        # Precondition: test schemas must be canonical (migration rows + paired intel marker present),
        # otherwise a backup/restore would faithfully preserve a corrupted state and silently pass.
        assert _rows(control_db, "SELECT version FROM schema_migrations ORDER BY version") == [
            {"version": 1}, {"version": 2}, {"version": 3}, {"version": 4},
        ]
        assert _rows(supply_db, "SELECT version FROM schema_migrations ORDER BY version") == [
            {"version": 1}, {"version": 2}, {"version": 3},
        ]
        assert _rows(trade_db, "SELECT version FROM schema_migrations ORDER BY version") == [{"version": 1}]
        assert _rows(
            control_db, "SELECT meta_value FROM meta WHERE meta_key=%s",
            ("migration:intel:0001:0001_init",),
        ), "paired intel migration marker missing from control_test.meta"
        pre_fp_json = _checksum(pre_fp)

        # 4) Real mysqldump backup -> gz + sha256 + row counts.
        backup = backup_databases(names, backup_dir=backup_dir, prefix="uat28_drill")
        backup_path = Path(backup["backup_path"])
        assert backup_path.exists() and backup_path.stat().st_size == backup["gz_size_bytes"] > 0
        assert backup["sql_size_bytes"] > backup["gz_size_bytes"] > 0
        assert len(backup["sha256"]) == 64
        meta_on_disk = json.loads(Path(backup["meta_path"]).read_text(encoding="utf-8"))
        assert meta_on_disk["sha256"] == backup["sha256"]
        for db in names:
            assert backup["row_counts"][db]["tables"] == pre_fp["databases"][db]["tables"]

        # 5) Simulate loss of all tables across the four test databases.
        loss = truncate_all_tables(names)
        assert loss["truncated_tables"] == 95
        loss_fp = collect_db_fingerprint(names)
        assert loss_fp["total_rows"] == 0
        assert _rows(intel_db, "SELECT COUNT(*) AS n FROM analysis_reports")[0]["n"] == 0
        assert _rows(control_db, "SELECT COUNT(*) AS n FROM changes")[0]["n"] == 0
        assert _rows(supply_db, "SELECT COUNT(*) AS n FROM purchase_orders")[0]["n"] == 0
        assert _rows(trade_db, "SELECT COUNT(*) AS n FROM refunds")[0]["n"] == 0

        # 6) Real mysql restore and exact comparison of counts/checksums/mappings.
        restored = restore_database(backup_path)
        assert restored["restored"] is True and restored["gz_sha256"] == backup["sha256"]
        assert restored["schemas_restored"] == sorted(names)
        post_fp = collect_db_fingerprint(names)
        assert _checksum(post_fp) == pre_fp_json
        assert post_fp == pre_fp
        # Restored state must retain schema migration rows + paired intel marker (backup completeness).
        assert _rows(control_db, "SELECT version FROM schema_migrations ORDER BY version") == [
            {"version": 1}, {"version": 2}, {"version": 3}, {"version": 4},
        ]
        assert _rows(supply_db, "SELECT version FROM schema_migrations ORDER BY version") == [
            {"version": 1}, {"version": 2}, {"version": 3},
        ]
        assert _rows(trade_db, "SELECT version FROM schema_migrations ORDER BY version") == [{"version": 1}]
        assert _rows(
            control_db, "SELECT meta_value FROM meta WHERE meta_key=%s",
            ("migration:intel:0001:0001_init",),
        ), "restored control_test.meta lost the paired intel migration marker"
        for key in (
            "evidence", "reports", "claims", "changes", "gates", "executions",
            "replenish_receipt", "purchase_orders", "shipping_orders", "refund",
        ):
            if key == "evidence":
                after = _rows(
                    intel_db,
                    "SELECT evidence_id, analysis_id, source_type, source_id, excerpt FROM evidence_refs "
                    "WHERE analysis_id=%s ORDER BY evidence_id", (analysis.analysis_id,),
                )
            elif key == "reports":
                after = _rows(
                    intel_db, "SELECT report_id, analysis_id, snapshot_id, status FROM analysis_reports "
                    "WHERE analysis_id=%s ORDER BY report_id", (analysis.analysis_id,),
                )
            elif key == "claims":
                after = _rows(
                    intel_db, "SELECT claim_id, report_id, claim_type FROM report_claims "
                    "WHERE report_id=%s ORDER BY claim_id", (analysis.report_id,),
                )
            elif key == "changes":
                after = _rows(control_db, "SELECT change_id, action, status, amount_cents FROM changes ORDER BY change_id")
            elif key == "gates":
                after = _rows(control_db, "SELECT gate_id, change_id, status, decision FROM gates ORDER BY gate_id")
            elif key == "executions":
                after = _rows(control_db, "SELECT change_id, state, error_code FROM executions ORDER BY change_id")
            elif key == "replenish_receipt":
                after = _rows(
                    supply_db, "SELECT idempotency_key, change_id, receipt_json FROM replenish_executions "
                    "WHERE idempotency_key=%s", (c1["change_id"],),
                )
            elif key == "purchase_orders":
                after = _rows(
                    supply_db, "SELECT po_no, supplier_id, total_amount_cents FROM purchase_orders "
                    "WHERE idempotency_key=%s ORDER BY po_no", (c1["change_id"],),
                )
            elif key == "shipping_orders":
                after = _rows(
                    supply_db, "SELECT shipping_no, supplier_id, transport_mode FROM shipping_orders "
                    "WHERE idempotency_key=%s ORDER BY shipping_no", (c1["change_id"],),
                )
            else:
                after = _rows(
                    trade_db, "SELECT refund_no, idempotency_key, amount_cents FROM refunds "
                    "WHERE idempotency_key=%s", (rf_stage["change_id"],),
                )
            assert after == pre_mapping[key], key
        assert _rows(control_db, "SELECT COUNT(*) AS n FROM attempts")[0]["n"] == pre_mapping["attempts_count"]

        # 7) Write entry remains closed until mapping is verified: explicit flag and env gate.
        def _pending_draft_counts():
            return (
                _rows(supply_db, "SELECT COUNT(*) AS n FROM purchase_orders WHERE idempotency_key=%s",
                      (c2["change_id"],))[0]["n"],
                _rows(supply_db, "SELECT COUNT(*) AS n FROM shipping_orders WHERE idempotency_key=%s",
                      (c2["change_id"],))[0]["n"],
                _rows(control_db, "SELECT COUNT(*) AS n FROM executions WHERE change_id=%s",
                      (c2["change_id"],))[0]["n"],
            )

        assert _pending_draft_counts() == (0, 0, 0)
        with pytest.raises(AppError) as exc:
            execution.apply_change(
                c2["change_id"], actor_role="X01",
                consumer_generation=ap2["consumer_generation"],
                now=NOW + timedelta(minutes=2), write_paused=True,
            )
        assert exc.value.code == ErrorCode.WRITE_PAUSED
        assert _pending_draft_counts() == (0, 0, 0)

        old_pause = os.environ.get("ASA_WRITE_PAUSED")
        os.environ["ASA_WRITE_PAUSED"] = "1"
        try:
            with pytest.raises(AppError) as exc_env:
                execution.apply_change(
                    c2["change_id"], actor_role="X01",
                    consumer_generation=ap2["consumer_generation"],
                    now=NOW + timedelta(minutes=2),
                )
            assert exc_env.value.code == ErrorCode.WRITE_PAUSED
            assert _pending_draft_counts() == (0, 0, 0)
            # Read-only checks are allowed while writes are paused.
            verified1 = execution.verify_change(c1["change_id"], now=NOW + timedelta(minutes=2))
            assert verified1["verify_state"] == "OK"
            polled1 = execution.poll_receipt(c1["change_id"], now=NOW + timedelta(minutes=2))
            assert polled1["state"] == "SUCCEEDED" and polled1["reused"] is True
            rec = execution.reconcile(now=NOW + timedelta(minutes=2))
            assert rec["ok"] is True and rec["duplicates"] == 0
            assert rec["amount_mismatches"] == 0 and rec["orphans"] == 0 and rec["unknown"] == []
        finally:
            if old_pause is None:
                os.environ.pop("ASA_WRITE_PAUSED", None)
            else:
                os.environ["ASA_WRITE_PAUSED"] = old_pause

        # Mapping checked -> explicitly resume (write_paused=False) and apply once, replay never duplicates.
        resumed = execution.apply_change(
            c2["change_id"], actor_role="X01",
            consumer_generation=ap2["consumer_generation"],
            now=NOW + timedelta(minutes=3), write_paused=False,
        )
        assert resumed["state"] == "SUCCEEDED" and resumed["reused"] is False
        po_after, so_after, ex_after = _pending_draft_counts()
        assert po_after >= 1 and so_after >= 1 and ex_after == 1
        replay = execution.apply_change(
            c2["change_id"], actor_role="X01",
            consumer_generation=ap2["consumer_generation"],
            now=NOW + timedelta(minutes=4), write_paused=False,
        )
        assert replay["reused"] is True and replay["receipt"] == resumed["receipt"]
        assert _pending_draft_counts() == (po_after, so_after, 1)
        rec2 = execution.reconcile(now=NOW + timedelta(minutes=4))
        assert rec2["ok"] is True and rec2["duplicates"] == 0
        assert rec2["amount_mismatches"] == 0 and rec2["orphans"] == 0 and rec2["unknown"] == []
        assert rec2["control_executions"] == 3
        assert all(
            r["status"] == "APPLIED" for r in _rows(
                control_db, "SELECT status FROM changes WHERE change_id IN (%s,%s,%s)",
                (c1["change_id"], c2["change_id"], rf_stage["change_id"]),
            )
        )
    finally:
        shutil.rmtree(backup_dir, ignore_errors=True)
        clean_control_m4(control_db)
        reset_supply_trade_test(topology)
        clean_intel_m3(intel_db)
        seed_fixtures.seed_target("test", topology)
        seed_m3.seed_m3_database(intel_db)