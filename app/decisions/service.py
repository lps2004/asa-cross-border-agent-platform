# -*- coding: utf-8 -*-
"""M4 ChangeService: freeze proposals and run the human gate ledger.

* stage_* only writes asa_control (change / gate / task / issued_ids / events / audit);
  it never writes a domain business table.
* Approval is never an agent tool: decide_gate is the API-facing service used by
  humans.  It enforces payload hash, consumer_generation, first-wins, self-approval
  ban, partial approval subset and 24h/15min expiry.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta
from typing import Any

from app.decisions.gate_ledger import (
    apply_deadline,
    audit_control,
    default_now,
    emit_event,
    expire_due_cur,
    parse_json,
)
from app.domain.errors import AppError, ErrorCode
from app.infrastructure.db import business_connect
from app.infrastructure.util import canonical_json, make_id, sha256_hex
from app.rules.replenishment_v5 import ReplenishmentPolicyV5
from app.rules.supply import SupplyPolicy
from services.supply.service import SupplyService
from services.trade.service import TradeService

DEFAULT_AS_OF = "2026-12-28T12:00:00+08:00"
DEFAULT_APPROVAL_TTL_MINUTES = 1440
DEFAULT_CONFIRM_TTL_MINUTES = 15
DEFAULT_APPLY_WINDOW_MINUTES = 15

STAGE_ACTION_BY_KIND = {
    "replenishment": ("supply", "replenishment", "replenish"),
    "refund": ("aftersales", "refund", "refund"),
    "address_change": ("aftersales", "address_change", "address_change"),
    "internal_ticket": ("crm", "internal_ticket", "internal_ticket"),
}

WRITE_ACTIONS_BY_CHANGE = {
    "replenishment": ["create_purchase_order_draft", "create_shipping_order"],
    "refund": ["refund"],
    "address_change": ["address_change"],
    "internal_ticket": ["create_internal_ticket"],
}


def _payment_error(code_str: str, message: str) -> AppError:
    try:
        code = ErrorCode(str(code_str))
    except ValueError:
        code = ErrorCode.INVALID_ARGUMENT
    return AppError(code, message or str(code_str))


class ChangeService:
    def __init__(
        self,
        control_database: str | None = None,
        *,
        supply: SupplyService | None = None,
        trade: TradeService | None = None,
    ) -> None:
        self.control_database = control_database
        self.supply = supply or SupplyService()
        self.trade = trade or TradeService()
        # When a test control DB is injected and no domain services were supplied,
        # align the domain connections to the matching *_test schemas.
        if control_database and control_database.endswith("_test"):
            from scripts import _env

            topo = _env.schema_topology()
            if supply is None:
                self.supply = SupplyService(database=topo["supply"]["test_name"])
            if trade is None:
                self.trade = TradeService(database=topo["trade"]["test_name"])

    def _conn(self, autocommit: bool = False):
        return business_connect("control", self.control_database, autocommit=autocommit, dict_cursor=True)

    # ------------------------------------------------------------------ stage
    def _issue(self, cur, session_id: str, run_id: str, id_type: str, value: str, now: datetime) -> None:
        if not value:
            return
        cur.execute(
            "INSERT IGNORE INTO issued_ids (session_id, id_type, value, run_id, issued_at) "
            "VALUES (%s,%s,%s,%s,%s)",
            (session_id, id_type, str(value), run_id, now),
        )

    def _stage(
        self,
        *,
        session_id: str,
        run_id: str,
        user_id: str,
        kind: str,
        payload: dict[str, Any],
        snapshot_version: int,
        snapshot_hash: str,
        calc_id: str | None,
        amount_cents: int | None,
        risk_tier: str,
        gate_kind: str,
        expires_minutes: int,
        issued_ids: list[tuple[str, str]],
        now: datetime,
        demand_valid_until: datetime | None = None,
        supersedes_change_id: str | None = None,
    ) -> dict[str, Any]:
        if not session_id or not run_id or not user_id:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "session_id, run_id and user_id are required")
        if risk_tier not in {"R1", "R2"}:
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"invalid risk tier: {risk_tier}")
        if gate_kind not in {"user_confirm", "approver_decision"}:
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"invalid gate kind: {gate_kind}")
        domain, action, task_kind = STAGE_ACTION_BY_KIND[kind]
        payload_text = canonical_json(payload)
        payload_hash = sha256_hex(payload_text)
        now = default_now(now)
        expires_at = now + timedelta(minutes=int(expires_minutes))
        change_id = make_id("CHG-", session_id, run_id, action, payload_hash, time.time_ns())
        gate_id = make_id("G-", change_id, "gate")
        task_id = make_id("T-", change_id, "task")
        wait_status = "REQUIRES_APPROVAL" if gate_kind == "approver_decision" else "REQUIRES_CONFIRMATION"

        conn = self._conn(autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT run_id, session_id, user_id, status, consumer_generation FROM runs "
                    "WHERE run_id=%s FOR UPDATE",
                    (run_id,),
                )
                run = cur.fetchone()
                if run is None or run["session_id"] != session_id or run["user_id"] != user_id:
                    raise AppError(ErrorCode.OBJECT_NOT_FOUND, "run not found in session/user scope")
                if run["status"] != "IN_PROGRESS":
                    raise AppError(ErrorCode.INVALID_ARGUMENT, "run is not IN_PROGRESS; cannot stage a change")
                new_gen = int(run["consumer_generation"]) + 1

                cur.execute(
                    "INSERT INTO changes (change_id, session_id, run_id, user_id, domain, action, risk_tier, "
                    " status, payload_json, payload_hash, snapshot_version, snapshot_hash, calc_id, amount_cents, "
                    " expires_at, demand_valid_until, supersedes_change_id, created_at, updated_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,'PENDING_GATE',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (
                        change_id, session_id, run_id, user_id, domain, action, risk_tier,
                        payload_text, payload_hash, int(snapshot_version), snapshot_hash, calc_id,
                        amount_cents, expires_at,
                        demand_valid_until.replace(tzinfo=None) if demand_valid_until and demand_valid_until.tzinfo else demand_valid_until,
                        supersedes_change_id, now, now,
                    ),
                )
                cur.execute(
                    "INSERT INTO gates (gate_id, change_id, kind, status, consumer_generation, "
                    " payload_hash, expires_at, created_at) "
                    "VALUES (%s,%s,%s,'PENDING',%s,%s,%s,%s)",
                    (gate_id, change_id, gate_kind, new_gen, payload_hash, expires_at, now),
                )
                cur.execute(
                    "INSERT INTO tasks (task_id, run_id, change_id, kind, status, blocked_reason, "
                    " current_attempt_id, created_at, updated_at) "
                    "VALUES (%s,%s,%s,%s,'WAITING_GATE',NULL,NULL,%s,%s)",
                    (task_id, run_id, change_id, task_kind, now, now),
                )
                cur.execute(
                    "UPDATE runs SET status=%s, consumer_generation=%s, updated_at=%s WHERE run_id=%s",
                    (wait_status, new_gen, now, run_id),
                )
                for id_type, value in issued_ids:
                    self._issue(cur, session_id, run_id, id_type, value, now)
                self._issue(cur, session_id, run_id, "change_id", change_id, now)

                emit_event(
                    cur, run_id, session_id, "change.staged",
                    {
                        "change_id": change_id, "domain": domain, "action": action,
                        "risk_tier": risk_tier, "amount_cents": amount_cents,
                        "payload_hash": payload_hash, "snapshot_version": int(snapshot_version),
                        "calc_id": calc_id,
                        "demand_valid_until": (
                            demand_valid_until.isoformat() if demand_valid_until is not None else None
                        ),
                    },
                    now,
                )
                emit_event(
                    cur, run_id, session_id, "gate.created",
                    {
                        "gate_id": gate_id, "change_id": change_id, "kind": gate_kind,
                        "expires_at": expires_at.strftime("%Y-%m-%dT%H:%M:%S"),
                        "consumer_generation": new_gen, "payload_hash": payload_hash,
                    },
                    now,
                )
                audit_control(
                    cur, at=now, actor=user_id, actor_role=None, action="change.stage",
                    target=change_id, run_id=run_id, change_id=change_id, result="STAGED",
                    detail={
                        "domain": domain, "action": action, "risk_tier": risk_tier,
                        "amount_cents": amount_cents, "payload_hash": payload_hash,
                        "snapshot_version": int(snapshot_version), "calc_id": calc_id,
                        "gate_kind": gate_kind, "expires_at": expires_at.isoformat(),
                        "demand_valid_until": (
                            demand_valid_until.isoformat() if demand_valid_until is not None else None
                        ),
                        "supersedes_change_id": supersedes_change_id,
                    },
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return {
            "change_id": change_id,
            "gate_id": gate_id,
            "task_id": task_id,
            "run_id": run_id,
            "session_id": session_id,
            "domain": domain,
            "action": action,
            "kind": kind,
            "write_actions": WRITE_ACTIONS_BY_CHANGE[action],
            "risk_tier": risk_tier,
            "gate_kind": gate_kind,
            "status": "PENDING_GATE",
            "gate_status": "PENDING",
            "task_status": "WAITING_GATE",
            "run_status": wait_status,
            "consumer_generation": new_gen,
            "amount_cents": amount_cents,
            "calc_id": calc_id,
            "payload": payload,
            "payload_hash": payload_hash,
            "snapshot_version": int(snapshot_version),
            "snapshot_hash": snapshot_hash,
            "expires_at": expires_at.isoformat(),
            "demand_valid_until": demand_valid_until.isoformat() if demand_valid_until is not None else None,
            "supersedes_change_id": supersedes_change_id,
        }

    def stage_replenishment(
        self,
        session_id: str,
        run_id: str,
        user_id: str,
        warehouse_id: str,
        sku_ids: list[str] | None = None,
        *,
        plan_calc_id: str | None = None,
        as_of: str = DEFAULT_AS_OF,
        now: datetime | None = None,
        supersedes_change_id: str | None = None,
    ) -> dict[str, Any]:
        plan = self.supply.plan_replenishment(warehouse_id, sku_ids=sku_ids, as_of=as_of)
        if plan.get("budget_exceeded"):
            raise AppError(
                ErrorCode.PLAN_EXCEEDS_BUDGET,
                f"plan cost {plan.get('total_cost_cents')} exceeds budget {plan.get('budget_cents')}",
            )
        if plan_calc_id is not None and plan_calc_id != plan["plan_calc_id"]:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "plan_calc_id does not match current calculation")
        suggestions = sorted(plan.get("suggestions") or [], key=lambda x: x["sku_id"])
        if plan.get("no_replenish_needed") or not suggestions:
            raise AppError(ErrorCode.NO_REPLENISH_NEEDED, "no SKU in scope needs replenishment")
        snap = self.supply.get_snapshot(warehouse_id, as_of=as_of)
        policy = snap.get("policy") or {}
        suggestions_ids = {s["sku_id"] for s in suggestions}
        excluded = sorted(
            l["sku_id"] for l in plan.get("lines", []) if l["sku_id"] not in suggestions_ids
        )
        lines = []
        for s in suggestions:
            line = {
                "sku_id": s["sku_id"],
                "warehouse_id": s["warehouse_id"],
                "supplier_id": s["supplier_id"],
                "qty": int(s["suggested_qty"]),
                "transport": s["transport"],
                "unit_cost_cents": int(s["unit_cost_cents"]),
                "est_cost_cents": int(s["est_cost_cents"]),
                "arrival_date": s["arrival_date"],
                "classification": s["classification"],
            }
            for key in ("latest_order_date", "order_urgent", "arrival_after_stockout"):
                if key in s and s[key] is not None:
                    line[key] = s[key]
            lines.append(line)
        total_cost = sum(l["est_cost_cents"] for l in lines)
        if total_cost <= 0:
            raise AppError(ErrorCode.NO_REPLENISH_NEEDED, "no positive-cost replenishment suggestion")
        ttl = int(policy.get("approval_ttl_minutes", DEFAULT_APPROVAL_TTL_MINUTES))
        apply_window = int(policy.get("apply_window_minutes", DEFAULT_APPLY_WINDOW_MINUTES))
        value_policy = ReplenishmentPolicyV5.from_supply_policy(SupplyPolicy.from_payload(policy))
        proposal_ttl, validity_reason = value_policy.ttl_for_lines(suggestions)
        stage_now = default_now(now)
        demand_valid_until = value_policy.demand_valid_until(stage_now, suggestions)
        if supersedes_change_id is not None:
            previous = self.get_change(supersedes_change_id)
            if previous["action"] != "replenishment" or previous["status"] != "EXPIRED":
                raise AppError(ErrorCode.INVALID_ARGUMENT, "supersedes_change_id must reference an EXPIRED replenishment change")
            if str(previous["payload"].get("warehouse_id")) != warehouse_id:
                raise AppError(ErrorCode.INVALID_ARGUMENT, "supersedes_change_id warehouse mismatch")
        payload = {
            "write_actions": WRITE_ACTIONS_BY_CHANGE["replenishment"],
            "warehouse_id": warehouse_id,
            "plan_calc_id": plan["plan_calc_id"],
            "policy_version": plan["policy_version"],
            "as_of": plan["as_of"],
            "plan_input_as_of": as_of,
            "snapshot_version": int(plan["snapshot_version"]),
            "snapshot_hash": plan["snapshot_hash"],
            "requested_sku_ids": list(dict.fromkeys(sku_ids or [])),
            "approved_scope_candidates": [l["sku_id"] for l in lines],
            "excluded_sku_ids": excluded,
            "lines": lines,
            "total_cost_cents": total_cost,
            "budget_cents": int(plan["budget_cents"]),
            "approval_ttl_minutes": ttl,
            "apply_window_minutes": apply_window,
            "proposal_ttl_minutes": proposal_ttl,
            "validity_reason": validity_reason,
            "demand_valid_until": demand_valid_until.isoformat(),
            "supersedes_change_id": supersedes_change_id,
        }
        issued = [("warehouse_id", warehouse_id), ("calc_id", plan["plan_calc_id"])]
        issued += [("sku_id", l["sku_id"]) for l in lines]
        return self._stage(
            session_id=session_id, run_id=run_id, user_id=user_id, kind="replenishment",
            payload=payload, snapshot_version=plan["snapshot_version"],
            snapshot_hash=plan["snapshot_hash"], calc_id=plan["plan_calc_id"],
            amount_cents=total_cost, risk_tier="R2", gate_kind="approver_decision",
            expires_minutes=ttl, issued_ids=issued, now=stage_now,
            demand_valid_until=demand_valid_until, supersedes_change_id=supersedes_change_id,
        )

    def stage_refund(
        self,
        session_id: str,
        run_id: str,
        user_id: str,
        order_no: str,
        reason_code: str,
        items: list[dict[str, Any]],
        *,
        calc_id: str | None = None,
        as_of: str = DEFAULT_AS_OF,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        decision = self.trade.evaluate_refund_policy(
            order_no, user_id, reason_code, items, as_of=as_of,
        )
        if not decision.get("eligible"):
            raise _payment_error(decision.get("error_code") or "INVALID_ARGUMENT", decision.get("message", ""))
        calc = self.trade.calculate_refund(order_no, user_id, reason_code, items, as_of=as_of)
        if calc_id is not None and calc_id != calc["calc_id"]:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "calc_id does not match current calculation")
        order = self.trade.get_order(order_no, user_id, as_of=as_of)
        snap = self.trade.order_snapshot(order_no, user_id)
        policy = self.trade.policy_payload()
        normalized_items = sorted(
            ({"item_id": int(it["item_id"]), "qty": int(it.get("qty", 1))} for it in items),
            key=lambda x: x["item_id"],
        )
        risk_tier = calc["risk_tier"]
        gate_kind = calc["requires_gate"]
        ttl = DEFAULT_CONFIRM_TTL_MINUTES if risk_tier == "R1" else int(
            policy.get("approval_ttl_minutes", DEFAULT_APPROVAL_TTL_MINUTES)
        )
        apply_window = int(policy.get("apply_window_minutes", DEFAULT_APPLY_WINDOW_MINUTES))
        payload = {
            "write_actions": WRITE_ACTIONS_BY_CHANGE["refund"],
            "order_no": order_no,
            "user_id": user_id,
            "reason_code": reason_code,
            "items": normalized_items,
            "lines": [
                {
                    "item_id": int(l["item_id"]),
                    "qty": int(l["qty"]),
                    "unit_price_cents": int(l["unit_price_cents"]),
                    "discount_alloc_cents": int(l["discount_alloc_cents"]),
                    "line_refund_cents": int(l["goods_refund_cents"]),
                }
                for l in calc["lines"]
            ],
            "goods_refund_cents": int(calc["goods_refund_cents"]),
            "freight_refund_cents": int(calc["freight_refund_cents"]),
            "requested_total_cents": int(calc["requested_total_cents"]),
            "whole_order": bool(calc["whole_order"]),
            "calc_id": calc["calc_id"],
            "policy_version": calc["policy_version"],
            "as_of": as_of,
            "order_snapshot_version": int(snap["snapshot_version"]),
            "order_snapshot_hash": snap["snapshot_hash"],
            "old_address": order.get("address"),
            "approval_ttl_minutes": ttl,
            "apply_window_minutes": apply_window,
        }
        issued = [("order_no", order_no), ("calc_id", calc["calc_id"])]
        issued += [("item_id", str(it["item_id"])) for it in normalized_items]
        return self._stage(
            session_id=session_id, run_id=run_id, user_id=user_id, kind="refund",
            payload=payload, snapshot_version=snap["snapshot_version"],
            snapshot_hash=snap["snapshot_hash"], calc_id=calc["calc_id"],
            amount_cents=int(calc["requested_total_cents"]),
            risk_tier=risk_tier, gate_kind=gate_kind,
            expires_minutes=ttl, issued_ids=issued, now=default_now(now),
        )

    def stage_address_change(
        self,
        session_id: str,
        run_id: str,
        user_id: str,
        order_no: str,
        new_address: dict[str, Any] | str,
        *,
        as_of: str = DEFAULT_AS_OF,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        decision = self.trade.evaluate_address_change(
            order_no, user_id, new_address, as_of=as_of,
        )
        if not decision.get("allowed"):
            raise _payment_error(decision.get("error_code") or "INVALID_ADDRESS", decision.get("message", ""))
        order = self.trade.get_order(order_no, user_id, as_of=as_of)
        snap = self.trade.order_snapshot(order_no, user_id)
        policy = self.trade.policy_payload()
        normalized = decision["new_address"]
        ttl = DEFAULT_CONFIRM_TTL_MINUTES
        apply_window = int(policy.get("apply_window_minutes", DEFAULT_APPLY_WINDOW_MINUTES))
        payload = {
            "write_actions": WRITE_ACTIONS_BY_CHANGE["address_change"],
            "order_no": order_no,
            "user_id": user_id,
            "new_address": normalized,
            "old_address": order.get("address"),
            "old_address_id": None,
            "policy_version": policy["version"],
            "as_of": as_of,
            "order_snapshot_version": int(snap["snapshot_version"]),
            "order_snapshot_hash": snap["snapshot_hash"],
            "old_address_changed_count": int(order.get("address_changed_count", 0)),
            "approval_ttl_minutes": ttl,
            "apply_window_minutes": apply_window,
        }
        issued = [("order_no", order_no)] + [("item_id", str(it["item_id"])) for it in order["items"]]
        return self._stage(
            session_id=session_id, run_id=run_id, user_id=user_id, kind="address_change",
            payload=payload, snapshot_version=snap["snapshot_version"],
            snapshot_hash=snap["snapshot_hash"], calc_id=None, amount_cents=None,
            risk_tier="R1", gate_kind="user_confirm",
            expires_minutes=ttl, issued_ids=issued, now=default_now(now),
        )

    def stage_internal_ticket(
        self,
        session_id: str,
        run_id: str,
        user_id: str,
        order_no: str,
        subject: str,
        detail: str,
        *,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        if not str(subject).strip() or not str(detail).strip():
            raise AppError(ErrorCode.INVALID_ARGUMENT, "subject and detail are required")
        if len(str(subject)) > 120 or len(str(detail)) > 1000:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "subject/detail exceeds length limit")
        order = self.trade.get_order(order_no, user_id)
        snap = self.trade.order_snapshot(order_no, user_id)
        policy = self.trade.policy_payload()
        ttl = int(policy.get("approval_ttl_minutes", DEFAULT_APPROVAL_TTL_MINUTES))
        apply_window = int(policy.get("apply_window_minutes", DEFAULT_APPLY_WINDOW_MINUTES))
        payload = {
            "write_actions": WRITE_ACTIONS_BY_CHANGE["internal_ticket"],
            "order_no": order_no,
            "requester_id": user_id,
            "subject": str(subject).strip(),
            "detail": str(detail).strip(),
            "internal_only": True,
            "policy_version": policy["version"],
            "order_snapshot_version": int(snap["snapshot_version"]),
            "order_snapshot_hash": snap["snapshot_hash"],
            "approval_ttl_minutes": ttl,
            "apply_window_minutes": apply_window,
        }
        issued = [("order_no", order_no)] + [("item_id", str(it["item_id"])) for it in order["items"]]
        return self._stage(
            session_id=session_id, run_id=run_id, user_id=user_id, kind="internal_ticket",
            payload=payload, snapshot_version=snap["snapshot_version"],
            snapshot_hash=snap["snapshot_hash"], calc_id=None, amount_cents=None,
            risk_tier="R2", gate_kind="approver_decision",
            expires_minutes=ttl, issued_ids=issued, now=default_now(now),
        )

    # ------------------------------------------------------------------- gate
    def _gate_summary(self, cur, gate_id: str) -> dict[str, Any]:
        cur.execute(
            "SELECT g.*, c.status AS change_status, c.risk_tier, c.action, c.domain, c.user_id, "
            " c.payload_json, c.run_id, c.session_id, c.apply_expires_at, c.demand_valid_until, c.amount_cents, "
            " t.task_id, t.status AS task_status, t.blocked_reason, "
            " r.status AS run_status, r.consumer_generation AS run_generation "
            "FROM gates g JOIN changes c ON c.change_id=g.change_id "
            "LEFT JOIN tasks t ON t.change_id=c.change_id "
            "JOIN runs r ON r.run_id=c.run_id WHERE g.gate_id=%s",
            (gate_id,),
        )
        row = cur.fetchone()
        if row is None:
            raise AppError(ErrorCode.OBJECT_NOT_FOUND, "gate not found")
        return row

    @staticmethod
    def _gate_result(row: dict[str, Any], *, reused: bool) -> dict[str, Any]:
        decision_json = parse_json(row.get("decision_json"))
        apply_exp = row.get("apply_expires_at")
        return {
            "gate_id": row["gate_id"],
            "change_id": row["change_id"],
            "gate_status": row["status"],
            "change_status": row["change_status"],
            "decision": row["decision"],
            "decision_json": decision_json,
            "decided_by": row["decided_by"],
            "decided_at": row["decided_at"].isoformat() if row.get("decided_at") else None,
            "decided_via": row["decided_via"],
            "apply_expires_at": apply_exp.isoformat() if apply_exp else None,
            "demand_valid_until": (
                row["demand_valid_until"].isoformat() if row.get("demand_valid_until") else None
            ),
            "run_status": row["run_status"],
            "consumer_generation": int(row["run_generation"]),
            "task_id": row.get("task_id"),
            "task_status": row.get("task_status"),
            "blocked_reason": row.get("blocked_reason"),
            "reused": reused,
        }

    def _replenishment_plan_still_current(self, payload: dict[str, Any]) -> bool:
        latest = self.supply.latest_snapshot_identity()
        if (
            latest is None
            or int(latest["snapshot_version"]) != int(payload.get("snapshot_version") or 0)
            or str(latest["snapshot_hash"]) != str(payload.get("snapshot_hash") or "")
        ):
            return False
        try:
            fresh = self.supply.plan_replenishment(
                str(payload.get("warehouse_id") or ""),
                sku_ids=payload.get("requested_sku_ids") or None,
                as_of=payload.get("plan_input_as_of") or DEFAULT_AS_OF,
            )
        except Exception:
            return False
        return fresh.get("plan_calc_id") == payload.get("plan_calc_id")

    def _supersede_replenishment_gate_cur(self, cur, row: dict[str, Any], now: datetime) -> None:
        """Expire a pending replenishment gate whose snapshot/plan drifted (task BLOCKED/REPLAN_REQUIRED)."""
        gate_id = row["gate_id"]
        change_id = row["change_id"]
        run_id = row["run_id"]
        session_id = row["session_id"]
        kind = row["kind"]
        gen = int(row.get("consumer_generation") or 1)
        cur.execute(
            "UPDATE gates SET status='EXPIRED', decided_via='timeout_job', "
            " decision=NULL, decision_json=NULL, decided_by=NULL, decided_at=NULL "
            "WHERE gate_id=%s AND status='PENDING'",
            (gate_id,),
        )
        cur.execute(
            "UPDATE changes SET status='EXPIRED', updated_at=%s WHERE change_id=%s AND status='PENDING_GATE'",
            (now, change_id),
        )
        cur.execute(
            "UPDATE tasks SET status='BLOCKED', blocked_reason='REPLAN_REQUIRED', updated_at=%s "
            "WHERE change_id=%s AND status='WAITING_GATE'",
            (now, change_id),
        )
        emit_event(
            cur, run_id, session_id, "gate.decided",
            {
                "gate_id": gate_id, "change_id": change_id, "kind": kind,
                "status": "EXPIRED", "decision": None, "decided_via": "timeout_job",
                "consumer_generation": gen,
            },
            now,
        )
        emit_event(
            cur, run_id, session_id, "change.expired",
            {"change_id": change_id, "reason": "REPLAN_REQUIRED"},
            now,
        )
        audit_control(
            cur, at=now, actor="replan_guard", actor_role=None, action="gate.expire",
            target=gate_id, run_id=run_id, change_id=change_id, result="EXPIRED",
            error_code="REPLAN_REQUIRED",
            detail={"gate_kind": kind, "reason": "SUPERSEDED_BY_SNAPSHOT"},
        )
        cur.execute(
            "SELECT COUNT(*) AS c FROM gates g JOIN changes c2 ON c2.change_id=g.change_id "
            "WHERE c2.run_id=%s AND g.status='PENDING'",
            (run_id,),
        )
        remaining = cur.fetchone()
        count = int(remaining["c"] if isinstance(remaining, dict) else remaining[0])
        if count == 0:
            cur.execute(
                "UPDATE runs SET status='EXPIRED', active=0, error_code='REPLAN_REQUIRED', "
                " updated_at=%s, ended_at=%s "
                "WHERE run_id=%s AND status IN ('REQUIRES_APPROVAL','REQUIRES_CONFIRMATION')",
                (now, now, run_id),
            )

    def decide_gate(
        self,
        gate_id: str,
        *,
        decision: str,
        decided_by: str,
        consumer_generation: int,
        actor_role: str | None = None,
        decided_via: str = "api",
        decision_json: dict[str, Any] | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        if decision not in {"approve", "reject"}:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "decision must be approve or reject")
        if not decided_by or not str(decided_by).strip():
            raise AppError(ErrorCode.INVALID_ARGUMENT, "decided_by is required")
        if decided_via != "api":
            raise AppError(ErrorCode.INVALID_ARGUMENT, "gate decisions are only accepted via api")
        now = default_now(now)
        role = str(actor_role or "").strip().upper()

        conn = self._conn(autocommit=False)
        try:
            with conn.cursor() as cur:
                expire_due_cur(cur, now)
                # Persist lazy expiry even if this decision is rejected.
                conn.commit()
                row = self._gate_summary(cur, gate_id)
                if row["status"] != "PENDING":
                    same = (
                        (row["status"] == "APPROVED" and decision == "approve")
                        or (row["status"] == "REJECTED" and decision == "reject")
                    )
                    if same and row["decided_by"] == decided_by:
                        conn.commit()
                        return self._gate_result(row, reused=True)
                    if row["status"] == "EXPIRED":
                        blocked = str(row.get("blocked_reason") or "")
                        if blocked == "PROPOSAL_EXPIRED":
                            raise AppError(ErrorCode.PLAN_EXPIRED, "replenishment demand validity expired; replan required")
                        if blocked == "REPLAN_REQUIRED":
                            raise AppError(ErrorCode.REPLAN_REQUIRED, "replenishment plan is stale; replan required")
                        raise AppError(ErrorCode.GATE_EXPIRED, "gate has expired")
                    raise AppError(ErrorCode.GATE_CONFLICT, "gate already decided with a different decision")

                if int(consumer_generation) != int(row["consumer_generation"]):
                    raise AppError(
                        ErrorCode.GENERATION_MISMATCH,
                        f"gate generation {row['consumer_generation']} does not match {consumer_generation}",
                    )
                kind = row["kind"]
                if kind == "user_confirm":
                    if decided_by != row["user_id"]:
                        raise AppError(ErrorCode.FORBIDDEN, "only the change owner can confirm user_confirm gate")
                else:
                    if role != "MANAGER":
                        raise AppError(ErrorCode.FORBIDDEN, "approver_decision requires MANAGER role")
                    if decided_by == row["user_id"]:
                        raise AppError(ErrorCode.SELF_APPROVAL_FORBIDDEN, "applicant cannot approve own change")
                if row["run_status"] not in {"REQUIRES_APPROVAL", "REQUIRES_CONFIRMATION"}:
                    raise AppError(ErrorCode.CHANGE_NOT_APPLYABLE, "run is not waiting for this gate")

                payload = parse_json(row["payload_json"]) or {}
                norm_json: dict[str, Any] | None = None
                if decision == "approve":
                    if row["action"] == "replenishment":
                        if not self._replenishment_plan_still_current(payload):
                            self._supersede_replenishment_gate_cur(cur, row, now)
                            conn.commit()
                            raise AppError(
                                ErrorCode.REPLAN_REQUIRED,
                                "inventory snapshot or plan_calc_id changed after stage; replan required",
                            )
                        candidates = [l["sku_id"] for l in payload.get("lines", [])]
                        if decision_json is not None:
                            if not isinstance(decision_json, dict) or set(decision_json.keys()) != {"approved_sku_ids"}:
                                raise AppError(
                                    ErrorCode.INVALID_APPROVAL_SCOPE,
                                    "replenishment approval only accepts approved_sku_ids",
                                )
                            approved = decision_json.get("approved_sku_ids")
                            if not isinstance(approved, list) or not approved:
                                raise AppError(ErrorCode.INVALID_APPROVAL_SCOPE, "approved_sku_ids must be non-empty")
                            if any(not isinstance(x, str) for x in approved):
                                raise AppError(ErrorCode.INVALID_APPROVAL_SCOPE, "approved_sku_ids must be strings")
                            if len(set(approved)) != len(approved) or not set(approved) <= set(candidates):
                                raise AppError(ErrorCode.INVALID_APPROVAL_SCOPE, "approved_sku_ids must be a subset of staged lines")
                            norm_json = {"approved_sku_ids": sorted(approved)}
                        else:
                            norm_json = {"approved_sku_ids": sorted(candidates)}
                    else:
                        if decision_json is not None:
                            raise AppError(ErrorCode.INVALID_APPROVAL_SCOPE, "this action does not support partial approval")
                else:
                    if decision_json is not None:
                        raise AppError(ErrorCode.INVALID_APPROVAL_SCOPE, "rejection does not accept decision_json")

                new_gate_status = "APPROVED" if decision == "approve" else "REJECTED"
                decision_text = "approve" if decision == "approve" else "reject"
                cur.execute(
                    "UPDATE gates SET status=%s, decision=%s, decision_json=%s, decided_by=%s, "
                    " decided_at=%s, decided_via=%s WHERE gate_id=%s AND status='PENDING'",
                    (
                        new_gate_status, decision_text,
                        canonical_json(norm_json) if norm_json is not None else None,
                        decided_by, now, decided_via, gate_id,
                    ),
                )
                if cur.rowcount != 1:
                    raise AppError(ErrorCode.GATE_CONFLICT, "gate decision lost race")

                if decision == "approve":
                    apply_window = int(payload.get("apply_window_minutes", DEFAULT_APPLY_WINDOW_MINUTES))
                    apply_exp = apply_deadline(now, apply_window)
                    cur.execute(
                        "UPDATE changes SET status='APPROVED', decided_by=%s, decided_at=%s, "
                        " apply_expires_at=%s, updated_at=%s WHERE change_id=%s AND status='PENDING_GATE'",
                        (decided_by, now, apply_exp, now, row["change_id"]),
                    )
                    if cur.rowcount != 1:
                        raise AppError(ErrorCode.CHANGE_NOT_APPLYABLE, "change is no longer PENDING_GATE")
                    cur.execute(
                        "UPDATE tasks SET status='READY', blocked_reason=NULL, updated_at=%s "
                        "WHERE change_id=%s AND status='WAITING_GATE'",
                        (now, row["change_id"]),
                    )
                    new_change_status = "APPROVED"
                    task_status = "READY"
                else:
                    cur.execute(
                        "UPDATE changes SET status='REJECTED', decided_by=%s, decided_at=%s, updated_at=%s "
                        "WHERE change_id=%s AND status='PENDING_GATE'",
                        (decided_by, now, now, row["change_id"]),
                    )
                    if cur.rowcount != 1:
                        raise AppError(ErrorCode.CHANGE_NOT_APPLYABLE, "change is no longer PENDING_GATE")
                    cur.execute(
                        "UPDATE tasks SET status='BLOCKED', blocked_reason='GATE_REJECTED', updated_at=%s "
                        "WHERE change_id=%s AND status='WAITING_GATE'",
                        (now, row["change_id"]),
                    )
                    new_change_status = "REJECTED"
                    task_status = "BLOCKED"

                cur.execute(
                    "UPDATE runs SET status='IN_PROGRESS', consumer_generation=consumer_generation+1, "
                    " updated_at=%s WHERE run_id=%s AND status IN ('REQUIRES_APPROVAL','REQUIRES_CONFIRMATION')",
                    (now, row["run_id"]),
                )
                if cur.rowcount != 1:
                    raise AppError(ErrorCode.CHANGE_NOT_APPLYABLE, "run is no longer waiting")
                cur.execute("SELECT consumer_generation FROM runs WHERE run_id=%s", (row["run_id"],))
                new_gen = int(cur.fetchone()["consumer_generation"])

                emit_event(
                    cur, row["run_id"], row["session_id"], "gate.decided",
                    {
                        "gate_id": gate_id, "change_id": row["change_id"], "kind": kind,
                        "status": new_gate_status, "decision": decision_text,
                        "decided_by": decided_by, "decided_via": decided_via,
                        "decision_json": norm_json, "consumer_generation": new_gen,
                    },
                    now,
                )
                audit_control(
                    cur, at=now, actor=decided_by, actor_role=role or None, action="gate.decide",
                    target=gate_id, run_id=row["run_id"], change_id=row["change_id"],
                    result=new_gate_status, detail={
                        "decision": decision_text, "decision_json": norm_json,
                        "gate_kind": kind, "apply_expires_at": (
                            apply_exp.isoformat() if decision == "approve" else None
                        ),
                    },
                )
                from app.infrastructure.outbox import enqueue_event, resolve_outbox_scope

                outbox_tenant, outbox_env = resolve_outbox_scope(self.control_database, row["user_id"])
                enqueue_event(
                    cur, tenant_id=outbox_tenant, env_id=outbox_env, event_type="gate.decided",
                    aggregate_type="gate", aggregate_id=gate_id,
                    payload={
                        "gate_id": gate_id, "change_id": row["change_id"], "kind": kind,
                        "status": new_gate_status, "decision": decision_text,
                        "decided_by": decided_by, "decided_via": decided_via,
                        "decision_json": norm_json, "consumer_generation": new_gen,
                        "run_id": row["run_id"],
                    },
                    now=now,
                )
                updated = self._gate_summary(cur, gate_id)
            conn.commit()
            return self._gate_result(updated, reused=False)
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def expire_due(self, now: datetime | None = None) -> list[str]:
        now = default_now(now)
        conn = self._conn(autocommit=False)
        try:
            with conn.cursor() as cur:
                expired = expire_due_cur(cur, now)
            conn.commit()
            return expired
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def get_change(self, change_id: str) -> dict[str, Any]:
        conn = self._conn(autocommit=True)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT c.*, g.gate_id, g.kind AS gate_kind, g.status AS gate_status, "
                    " g.decision_json, g.decided_via, t.task_id, t.status AS task_status, "
                    " t.blocked_reason, r.status AS run_status, r.consumer_generation "
                    "FROM changes c LEFT JOIN gates g ON g.change_id=c.change_id "
                    "LEFT JOIN tasks t ON t.change_id=c.change_id "
                    "LEFT JOIN runs r ON r.run_id=c.run_id WHERE c.change_id=%s",
                    (change_id,),
                )
                row = cur.fetchone()
        finally:
            conn.close()
        if row is None:
            raise AppError(ErrorCode.OBJECT_NOT_FOUND, "change not found")
        payload = parse_json(row["payload_json"])
        return {
            "change_id": row["change_id"],
            "session_id": row["session_id"],
            "run_id": row["run_id"],
            "user_id": row["user_id"],
            "domain": row["domain"],
            "action": row["action"],
            "risk_tier": row["risk_tier"],
            "status": row["status"],
            "payload": payload,
            "payload_hash": row["payload_hash"],
            "snapshot_version": int(row["snapshot_version"]),
            "snapshot_hash": row["snapshot_hash"],
            "calc_id": row["calc_id"],
            "amount_cents": row["amount_cents"],
            "expires_at": row["expires_at"].isoformat() if row["expires_at"] else None,
            "apply_expires_at": row["apply_expires_at"].isoformat() if row["apply_expires_at"] else None,
            "demand_valid_until": row["demand_valid_until"].isoformat() if row.get("demand_valid_until") else None,
            "supersedes_change_id": row.get("supersedes_change_id"),
            "decided_by": row["decided_by"],
            "decided_at": row["decided_at"].isoformat() if row["decided_at"] else None,
            "status_history": {
                "gate_id": row.get("gate_id"),
                "gate_kind": row.get("gate_kind"),
                "gate_status": row.get("gate_status"),
                "decision_json": parse_json(row.get("decision_json")),
                "decided_via": row.get("decided_via"),
                "task_id": row.get("task_id"),
                "task_status": row.get("task_status"),
                "blocked_reason": row.get("blocked_reason"),
            },
            "run_status": row.get("run_status"),
            "consumer_generation": int(row["consumer_generation"]) if row.get("consumer_generation") else None,
        }