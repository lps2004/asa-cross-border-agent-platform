# -*- coding: utf-8 -*-
"""UAT-23: execution receipt is not business completion; effect stays PENDING_DATA without observation."""
from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from app.agents.execution import ExecutionControl
from app.decisions.service import ChangeService
from app.domain.errors import AppError, ErrorCode
from app.execution.effects import EffectRecordService
from app.execution.service import ExecutionService
from services.crm.service import CrmTicketService
from services.supply.service import SupplyService
from services.trade.service import TradeService
from tests.conftest import connect_root

AS_OF = "2026-12-28T12:00:00+08:00"
NOW = datetime(2026, 12, 28, 12, 0)


def _services(env) -> SimpleNamespace:
    supply = SupplyService(database=env["supply_db"])
    trade = TradeService(database=env["trade_db"])
    crm = CrmTicketService(env["crm_path"])
    changes = ChangeService(env["control_db"], supply=supply, trade=trade)
    execution = ExecutionService(env["control_db"], supply=supply, trade=trade, crm=crm)
    control = ExecutionControl(database=env["control_db"])
    return SimpleNamespace(supply=supply, changes=changes, execution=execution, control=control)


def _q(db: str, sql: str, params=()):
    conn = connect_root(db)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return list(cur.fetchall())
    finally:
        conn.close()


def test_uat_23_draft_waits_for_erp_approval_and_unobserved_effect_is_pending(m4_env):
    svc = _services(m4_env)
    run_id = svc.control.create_run("SES-UAT23", "U-2001")
    plan = svc.supply.plan_replenishment("WH-US-01", as_of=AS_OF)
    skus = [s["sku_id"] for s in plan["suggestions"]]
    assert len(skus) >= 2
    plan = svc.supply.plan_replenishment("WH-US-01", sku_ids=skus, as_of=AS_OF)
    stage = svc.changes.stage_replenishment(
        "SES-UAT23", run_id, "U-2001", "WH-US-01", skus,
        plan_calc_id=plan["plan_calc_id"], now=NOW,
    )
    approved = svc.changes.decide_gate(
        stage["gate_id"], decision="approve", decided_by="A-01", actor_role="MANAGER",
        consumer_generation=stage["consumer_generation"], now=NOW,
    )
    assert approved["change_status"] == "APPROVED"
    applied = svc.execution.apply_change(
        stage["change_id"], actor_role="X01", consumer_generation=approved["consumer_generation"],
        now=NOW + timedelta(minutes=1),
    )
    assert applied["state"] == "SUCCEEDED"
    receipt = applied["receipt"]
    assert receipt["write_actions"] == ["create_purchase_order_draft", "create_shipping_order"]
    assert receipt["purchase_orders"] and receipt["shipping_orders"]
    assert all(po["status"] == "DRAFT" for po in receipt["purchase_orders"])
    assert all(so["status"] == "DRAFT" for so in receipt["shipping_orders"])

    # Drafts exist in the ERP-like supply sandbox but remain DRAFT waiting for ERP approval (not placed).
    po_ids = [po["po_no"] for po in receipt["purchase_orders"]]
    rows = _q(
        m4_env["supply_db"],
        f"SELECT po_no, status FROM purchase_orders WHERE po_no IN ({','.join(['%s'] * len(po_ids))})",
        tuple(po_ids),
    )
    assert len(rows) == len(po_ids)
    assert all(r[1] == "DRAFT" for r in rows)

    # No observation window data yet -> effect record must be PENDING_DATA, not faked OBSERVED.
    effects = EffectRecordService(database=env_intel(m4_env))
    record = effects.create(
        tenant_id="TNT-000001", env_id="ENV-000001", metric_key="sku_available_qty",
        baseline={"window": "pre", "value": 29},
        window={"start": "2026-12-28", "end": "2026-12-31"},
        confounders=["promo"], observed=None, change_id=stage["change_id"],
    )
    assert record["status"] == "PENDING_DATA"
    assert record["observed_json"] is None
    assert effects.get(record["effect_id"], tenant_id="TNT-000001", env_id="ENV-000001")["status"] == "PENDING_DATA"
    with pytest.raises(AppError) as exc:
        effects.observe(record["effect_id"], tenant_id="TNT-000001", env_id="ENV-000001", observed={})
    assert exc.value.code == ErrorCode.INVALID_ARGUMENT
    assert effects.get(record["effect_id"], tenant_id="TNT-000001", env_id="ENV-000001")["status"] == "PENDING_DATA"


def env_intel(env) -> str:
    return env["topology"]["intel"]["test_name"]