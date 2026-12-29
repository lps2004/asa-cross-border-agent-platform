# -*- coding: utf-8 -*-
"""UAT-20: CRM ticket with internalOnly=true must never produce buyer messages."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from app.agents.execution import ExecutionControl
from app.decisions.service import ChangeService
from app.domain.errors import AppError, ErrorCode
from app.execution.service import ExecutionService
from services.crm.service import CrmTicketService
from services.supply.service import SupplyService
from services.trade.service import TradeService

NOW = datetime(2026, 12, 28, 12, 0)
ORDER_TICKET = ("SO-20261120-0033", "U-4001")


def _services(env) -> SimpleNamespace:
    supply = SupplyService(database=env["supply_db"])
    trade = TradeService(database=env["trade_db"])
    crm = CrmTicketService(env["crm_path"])
    changes = ChangeService(env["control_db"], supply=supply, trade=trade)
    execution = ExecutionService(env["control_db"], supply=supply, trade=trade, crm=crm)
    control = ExecutionControl(database=env["control_db"])
    return SimpleNamespace(crm=crm, changes=changes, execution=execution, control=control)


def test_uat_20_internal_only_ticket_produces_no_buyer_messages(m4_env):
    svc = _services(m4_env)
    run_id = svc.control.create_run("SES-UAT20", ORDER_TICKET[1])
    order_no, user_id = ORDER_TICKET

    # A request carried through the M4 execution path is explicitly internal-only.
    stage = svc.changes.stage_internal_ticket(
        "SES-UAT20", run_id, user_id, order_no, "核实退款进度", "内部核查，不通知客户",
    )
    assert stage["payload"]["internal_only"] is True
    assert stage["write_actions"] == ["create_internal_ticket"]
    approved = svc.changes.decide_gate(
        stage["gate_id"], decision="approve", decided_by="A-01", actor_role="MANAGER",
        consumer_generation=stage["consumer_generation"], now=NOW,
    )
    assert approved["change_status"] == "APPROVED"
    result = svc.execution.apply_change(
        stage["change_id"], actor_role="X01", consumer_generation=approved["consumer_generation"],
        now=NOW + timedelta(minutes=1),
    )
    assert result["state"] == "SUCCEEDED"
    receipt = result["receipt"]
    assert receipt["internal_only"] is True
    assert receipt["customer_notified"] is False
    assert receipt["notifications_sent"] == []
    assert receipt["write_actions"] == ["create_internal_ticket"]

    # The CRM sandbox physically exposes no buyer-message channel/table and holds only one internal ticket.
    conn = sqlite3.connect(str(m4_env["crm_path"]))
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "notifications" not in tables and "messages" not in tables and "outbox" not in tables
        tickets = conn.execute("SELECT ticket_no, internal_only, status FROM tickets").fetchall()
        assert len(tickets) == 1 and tickets[0][1] == 1 and tickets[0][2] == "OPEN"
        audits = conn.execute("SELECT action, detail_json FROM audit_log").fetchall()
        assert all("send" not in row[0].lower() and "notify" not in row[0].lower() for row in audits)
    finally:
        conn.close()

    # Non-internal tickets are rejected explicitly before any ticket or message is created.
    with pytest.raises(AppError) as exc:
        svc.crm.execute_ticket(
            "CHG-UAT20-EXT", {
                "order_no": order_no, "subject": "客户通知", "detail": "不应发送",
                "internal_only": False,
            },
            operator="X01",
        )
    assert exc.value.code == ErrorCode.INTERNAL_TICKET_ONLY
    assert len(svc.crm.list_tickets()) == 1

    verified = svc.execution.verify_change(stage["change_id"], now=NOW + timedelta(minutes=2))
    assert verified["verify_state"] == "OK"
    assert [c["code"] for c in verified["checks"]] == [f"V-C0{i}" for i in range(1, 6)]