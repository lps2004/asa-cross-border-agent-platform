# -*- coding: utf-8 -*-
"""Seed idempotent dev-only demo workflow data for the Web workbench.

Creates real ledger/read-model rows through the same services used by the app:
- one candidate-comparison proposal (v1 SUPERSEDED -> v2 DRAFT, two versions)
- OPEN alerts (proposal-linked + SKU-linked) for claim/close demo
- PENDING_DATA and OBSERVED effect records
- one PENDING R2 replenishment gate for U-2001 (approver_decision), visible to A-01

This script writes only the local dev databases (never *_test). It is safe to
run before a manual demo; rerunning reuses the existing proposal/alerts/effects/
pending gate. After a demo gate is approved/executed, rerunning creates a fresh
pending gate for the next demo.

Run: python scripts/seed_demo_workflow.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
ROOT = SCRIPTS_DIR.parent
for p in (str(SCRIPTS_DIR), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

import _env  # noqa: E402

_env.load_env()

from app.agents.execution import ExecutionControl  # noqa: E402
from app.decisions.alerts import AlertService  # noqa: E402
from app.decisions.proposals import ProposalService  # noqa: E402
from app.decisions.service import ChangeService  # noqa: E402
from app.execution.effects import EffectRecordService  # noqa: E402
from app.infrastructure.db import business_connect  # noqa: E402
from app.infrastructure.util import now_db  # noqa: E402
from services.supply.service import SupplyService  # noqa: E402

TENANT_ID = "TNT-000001"
ENV_ID = "ENV-000001"
USER_ID = "U-2001"
WAREHOUSE_ID = "WH-US-01"
SNAPSHOT_ID = "SNP-000001"
AS_OF = "2026-12-28T12:00:00+08:00"

CANDIDATES = [
    {
        "candidate_id": "C1",
        "hypothesis": "全部空运抢时效，补货最快但单位物流成本最高",
        "alternative": "全量空运，优先保障断货风险 SKU",
        "cost_cents": 286000,
        "risk": "HIGH",
        "evidence_refs": ["EVD-DEMO-REPLENISH-1"],
        "snapshot_id": SNAPSHOT_ID,
    },
    {
        "candidate_id": "C2",
        "hypothesis": "按断货风险分级：高风险空运 + 其余海运，在预算内平衡时效与成本",
        "alternative": "分级运输组合（推荐）",
        "cost_cents": 248000,
        "risk": "MEDIUM",
        "evidence_refs": ["EVD-DEMO-REPLENISH-1", "EVD-DEMO-REPLENISH-2"],
        "snapshot_id": SNAPSHOT_ID,
    },
    {
        "candidate_id": "C3",
        "hypothesis": "全部海运压成本，但部分 SKU 观察窗口内缺货风险上升",
        "alternative": "全量海运，压缩物流预算",
        "cost_cents": 196000,
        "risk": "HIGH",
        "non_executable_reason": "缺货风险超过策略容忍窗口",
        "evidence_refs": ["EVD-DEMO-REPLENISH-2"],
        "snapshot_id": SNAPSHOT_ID,
    },
]


def _existing_pending_gate() -> dict | None:
    conn = business_connect("control", None, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT g.gate_id, g.change_id, g.consumer_generation, g.expires_at, c.action, c.amount_cents "
                "FROM gates g JOIN changes c ON c.change_id=g.change_id "
                "WHERE c.user_id=%s AND g.status='PENDING' AND g.expires_at > %s "
                "ORDER BY g.created_at DESC LIMIT 1",
                (USER_ID, now_db()),
            )
            row = cur.fetchone()
            return dict(row) if row else None
    finally:
        conn.close()


def _seed_proposal() -> dict:
    svc = ProposalService()
    proposal = svc.create_candidate_comparison(
        tenant_id=TENANT_ID, env_id=ENV_ID, snapshot_id=SNAPSHOT_ID,
        candidates=CANDIDATES, action="create_purchase_order_draft",
        target={"warehouse_id": WAREHOUSE_ID}, actor="demo_seed",
    )
    proposal_id = proposal["proposal_id"]
    versions = svc.list_versions(proposal_id, tenant_id=TENANT_ID, env_id=ENV_ID)
    if len(versions) == 1:
        svc.revise(
            proposal_id, tenant_id=TENANT_ID, env_id=ENV_ID,
            candidates=CANDIDATES, target={"warehouse_id": WAREHOUSE_ID},
            selected_candidate_id="C2", actor="demo_seed",
        )
        versions = svc.list_versions(proposal_id, tenant_id=TENANT_ID, env_id=ENV_ID)
    proposal = svc.get(proposal_id, tenant_id=TENANT_ID, env_id=ENV_ID)
    return {
        "proposal_id": proposal_id, "latest_version": proposal["version"],
        "versions": len(versions), "selected_candidate_id": proposal["params_json"].get("selected_candidate_id"),
        "candidates": len(proposal["params_json"].get("candidates") or []),
    }


def _seed_alerts(proposal_id: str) -> list[dict]:
    svc = AlertService()
    alerts = []
    for spec in (
        ("REPLENISHMENT", "PROPOSAL", proposal_id, "2026-W52", "m6-v1"),
        ("REPLENISHMENT", "SKU", "SKU-1001", "2026-W52", "sp-2026-12-v1"),
        ("FULFILLMENT", "ORDER", "ORD-DEMO-0001", "2026-W52", "m6-v1"),
    ):
        row, created = svc.raise_alert(
            tenant_id=TENANT_ID, env_id=ENV_ID, scene=spec[0], object_type=spec[1],
            object_id=spec[2], window_key=spec[3], rule_version=spec[4], actor="demo_seed",
        )
        alerts.append({"alert_id": row["alert_id"], "status": row["status"], "created": created})
    return alerts


def _seed_effects(proposal_id: str) -> list[dict]:
    svc = EffectRecordService()
    out = []
    existing = set()
    conn = business_connect("intel", None, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT metric_key FROM effect_records WHERE tenant_id=%s AND env_id=%s",
                (TENANT_ID, ENV_ID),
            )
            existing = {r["metric_key"] for r in cur.fetchall()}
    finally:
        conn.close()
    if "inventory_available_total" not in existing:
        row = svc.create(
            tenant_id=TENANT_ID, env_id=ENV_ID, metric_key="inventory_available_total",
            baseline={"value": 480, "unit": "qty"},
            window={"days": 7, "start": "2026-12-29", "end": "2027-01-05"},
            confounders=["promo_calendar"], proposal_id=proposal_id, actor="demo_seed",
        )
        out.append({"effect_id": row["effect_id"], "status": row["status"], "created": True})
    if "stockout_rate" not in existing:
        row = svc.create(
            tenant_id=TENANT_ID, env_id=ENV_ID, metric_key="stockout_rate",
            baseline={"value": 0.06, "unit": "ratio"},
            window={"days": 7, "start": "2026-12-29", "end": "2027-01-05"},
            observed={"value": 0.04, "unit": "ratio"},
            confounders=["seasonality", "promo_calendar"], proposal_id=proposal_id,
            actor="demo_seed",
        )
        out.append({"effect_id": row["effect_id"], "status": row["status"], "created": True})
    return out


def _seed_pending_gate() -> dict:
    existing = _existing_pending_gate()
    if existing:
        return {**existing, "created": False}
    control = ExecutionControl()
    session_id = f"SES-DEMO-{now_db().strftime('%m%d%H%M%S')}"
    run_id = control.create_run(session_id, USER_ID)
    supply = SupplyService()
    plan = supply.plan_replenishment(WAREHOUSE_ID, as_of=AS_OF)
    skus = sorted(s["sku_id"] for s in plan["suggestions"])
    plan = supply.plan_replenishment(WAREHOUSE_ID, sku_ids=skus, as_of=AS_OF)
    stage = ChangeService().stage_replenishment(
        session_id, run_id, USER_ID, WAREHOUSE_ID, skus,
        plan_calc_id=plan["plan_calc_id"], as_of=AS_OF, now=now_db(),
    )
    return {
        "gate_id": stage["gate_id"], "change_id": stage["change_id"],
        "consumer_generation": stage["consumer_generation"],
        "expires_at": stage["expires_at"], "action": "replenishment",
        "amount_cents": stage["amount_cents"], "created": True,
    }


def main() -> int:
    proposal = _seed_proposal()
    alerts = _seed_alerts(proposal["proposal_id"])
    effects = _seed_effects(proposal["proposal_id"])
    gate = _seed_pending_gate()
    print(json.dumps({
        "ok": True, "env": "dev", "tenant_id": TENANT_ID, "env_id": ENV_ID,
        "proposal": proposal, "alerts": alerts, "effects": effects, "pending_gate": gate,
    }, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())