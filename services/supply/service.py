# -*- coding: utf-8 -*-
"""DB-backed SupplyService: loads seeded policy/snapshot/history and calls pure rules."""
from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta
from typing import Any, Iterable

from app.domain.errors import AppError, ErrorCode
from app.infrastructure.db import business_connect
from app.infrastructure.util import canonical_json, format_db_iso, now_db, sha256_hex
from app.rules.common import to_local_date, to_local_naive_datetime
from app.rules.replenishment_v3 import InboundBatch
from app.rules.replenishment_v4 import (
    ReceiptFact,
    ReplenishmentPolicyV4,
    SkuInputV4,
    build_workbench_v4,
    evaluate_sku_v4,
)
from app.rules.replenishment_v5 import ReplenishmentPolicyV5
from app.rules.snapshot_hashes import snapshot_hash_v1, snapshot_hash_v2
from app.rules.supply import (
    SkuInput,
    SupplyPolicy,
    build_plan,
    evaluate_sku,
    forecast_demand as rule_forecast_demand,
)

DEFAULT_AS_OF = "2026-12-28T12:00:00+08:00"


def _default_as_of() -> datetime:
    return to_local_naive_datetime(os.environ.get("ASA_AS_OF", DEFAULT_AS_OF))


def _json_obj(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, (str, bytes)):
        return json.loads(value)
    return {}


class SupplyService:
    def __init__(self, database: str | None = None):
        self.database = database

    def _connect(self):
        return business_connect("supply", self.database, autocommit=True, dict_cursor=True)

    @staticmethod
    def _load_policy(cur) -> SupplyPolicy:
        cur.execute("SELECT version, payload_json FROM supply_policies WHERE active=1 ORDER BY created_at DESC LIMIT 1")
        row = cur.fetchone()
        if not row:
            raise AppError(ErrorCode.DATA_INCOMPLETE, "active supply policy is missing")
        return SupplyPolicy.from_payload(_json_obj(row["payload_json"]))

    def get_snapshot(
        self,
        warehouse_id: str,
        *,
        as_of: datetime | str | None = None,
        sku_ids: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        if not warehouse_id or not str(warehouse_id).strip():
            raise AppError(ErrorCode.INVALID_ARGUMENT, "warehouse_id is required")
        as_of_dt = to_local_naive_datetime(as_of) if as_of is not None else _default_as_of()
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT warehouse_id, name, country FROM warehouses WHERE warehouse_id=%s", (warehouse_id,))
                wh = cur.fetchone()
                if not wh:
                    raise AppError(ErrorCode.OBJECT_NOT_FOUND, f"warehouse {warehouse_id} not found")
                cur.execute(
                    "SELECT snapshot_version, as_of, snapshot_hash, snapshot_schema, source_system, source_ref "
                    "FROM inventory_snapshots "
                    "WHERE as_of <= %s ORDER BY snapshot_version DESC LIMIT 1",
                    (as_of_dt,),
                )
                snap = cur.fetchone()
                if not snap:
                    raise AppError(ErrorCode.DATA_INCOMPLETE, "inventory snapshot is missing")
                version = int(snap["snapshot_version"])
                schema = int(snap.get("snapshot_schema") or 1)
                cur.execute(
                    "SELECT i.sku_id, i.on_hand_qty, i.in_transit_qty, i.reserved_qty, "
                    "i.frozen_qty, i.unusable_qty, "
                    "s.title, s.category, s.supplier_id, s.unit_cost_cents, s.moq, s.pack_size "
                    "FROM inventory_items i JOIN skus s ON s.sku_id=i.sku_id "
                    "WHERE i.snapshot_version=%s AND s.warehouse_id=%s AND s.active=1 "
                    "ORDER BY i.sku_id",
                    (version, warehouse_id),
                )
                all_rows = list(cur.fetchall())
                # Verify snapshot hash against frozen as_of and every frozen fact row.
                cur.execute(
                    "SELECT i.sku_id, i.on_hand_qty, i.in_transit_qty, i.reserved_qty, "
                    "i.frozen_qty, i.unusable_qty "
                    "FROM inventory_items i WHERE i.snapshot_version=%s ORDER BY i.sku_id",
                    (version,),
                )
                hash_rows = list(cur.fetchall())
                if schema == 1:
                    cur.execute("SELECT meta_value FROM meta WHERE meta_key='as_of_frozen'")
                    meta = cur.fetchone()
                    frozen_as_of = meta["meta_value"] if meta else format_db_iso(snap["as_of"])
                    actual_hash = snapshot_hash_v1(version, frozen_as_of, hash_rows)
                elif schema == 2:
                    frozen_as_of = format_db_iso(snap["as_of"])
                    cur.execute(
                        "SELECT batch_id, sku_id, warehouse_id, qty, eta_date, transport_mode, source_ref, status "
                        "FROM inventory_inbound_batches WHERE snapshot_version=%s ORDER BY batch_id",
                        (version,),
                    )
                    hash_batches = list(cur.fetchall())
                    cur.execute(
                        "SELECT receipt_id, sku_id, warehouse_id, purchase_order_ref, expected_qty, "
                        "received_qty, qualified_qty, inspection_status, source_ref, source_updated_at "
                        "FROM inventory_receipt_facts WHERE snapshot_version=%s ORDER BY receipt_id",
                        (version,),
                    )
                    hash_receipts = list(cur.fetchall())
                    actual_hash = snapshot_hash_v2(
                        version, frozen_as_of, hash_rows, hash_batches, hash_receipts,
                    )
                else:
                    raise AppError(ErrorCode.DATA_INCOMPLETE, f"unsupported snapshot schema: {schema}")
                if actual_hash != snap["snapshot_hash"]:
                    raise AppError(ErrorCode.SNAPSHOT_CONFLICT, "snapshot hash mismatch")
                policy = self._load_policy(cur)

            row_map = {r["sku_id"]: r for r in all_rows}
            if sku_ids is not None:
                requested = list(dict.fromkeys(str(s) for s in sku_ids))
                if not requested:
                    raise AppError(ErrorCode.INVALID_ARGUMENT, "sku_ids must not be empty")
                missing = [s for s in requested if s not in row_map]
                if missing:
                    raise AppError(ErrorCode.OBJECT_NOT_FOUND, f"sku not in snapshot/warehouse: {missing[0]}")
                selected = [row_map[s] for s in requested]
            else:
                selected = all_rows
            items: list[dict[str, Any]] = []
            citations: list[str] = []
            for r in selected:
                on_hand_qty = int(r["on_hand_qty"])
                reserved_qty = int(r["reserved_qty"])
                frozen_qty = int(r.get("frozen_qty") or 0)
                unusable_qty = int(r.get("unusable_qty") or 0)
                available = max(0, on_hand_qty - reserved_qty) + int(r["in_transit_qty"])
                sellable = max(0, on_hand_qty - reserved_qty - frozen_qty - unusable_qty)
                item = {
                    "sku_id": r["sku_id"],
                    "warehouse_id": warehouse_id,
                    "title": r["title"],
                    "category": r["category"],
                    "supplier_id": r["supplier_id"],
                    "unit_cost_cents": int(r["unit_cost_cents"]),
                    "moq": int(r["moq"]),
                    "pack_size": int(r["pack_size"]),
                    "on_hand_qty": on_hand_qty,
                    "in_transit_qty": int(r["in_transit_qty"]),
                    "reserved_qty": reserved_qty,
                    "frozen_qty": frozen_qty,
                    "unusable_qty": unusable_qty,
                    "available_qty": available,
                    "sellable_qty": sellable,
                }
                items.append(item)
                citations.append(f"inventory:{r['sku_id']}:on_hand_qty")
                citations.append(f"inventory:{r['sku_id']}:available_qty")
            citations.append(f"supply_policy:{policy.version}:plan_budget_cents")
            return {
                "warehouse": wh,
                "snapshot_version": version,
                "snapshot_schema": schema,
                "snapshot_hash": snap["snapshot_hash"],
                "source_system": snap.get("source_system"),
                "source_ref": snap.get("source_ref"),
                "as_of": frozen_as_of,
                "policy": policy.to_payload(),
                "policy_version": policy.version,
                "items": items,
                "citations": citations,
            }
        finally:
            conn.close()

    @staticmethod
    def _load_sales_and_promos(cur, sku_id: str, d0: date, policy: SupplyPolicy, horizon: int):
        start = d0 - timedelta(days=policy.lookback_days)
        end = d0 - timedelta(days=1)
        cur.execute(
            "SELECT sale_date, qty FROM sales_history WHERE sku_id=%s AND sale_date BETWEEN %s AND %s",
            (sku_id, start, end),
        )
        sales = {to_local_date(r["sale_date"]): int(r["qty"]) for r in cur.fetchall()}
        promo_end = d0 + timedelta(days=horizon - 1)
        cur.execute(
            "SELECT promo_date FROM promo_calendar WHERE sku_id=%s AND promo_date BETWEEN %s AND %s",
            (sku_id, d0, promo_end),
        )
        promos = frozenset(to_local_date(r["promo_date"]) for r in cur.fetchall())
        return sales, promos

    def forecast_demand(
        self,
        warehouse_id: str,
        sku_id: str,
        *,
        horizon_days: int | None = None,
        as_of: datetime | str | None = None,
    ) -> dict[str, Any]:
        snap = self.get_snapshot(warehouse_id, as_of=as_of, sku_ids=[sku_id])
        policy = SupplyPolicy.from_payload(snap["policy"])
        horizon = policy.horizon_days if horizon_days is None else int(horizon_days)
        d0 = to_local_date(snap["as_of"] if as_of is None else as_of)
        item = snap["items"][0]
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                sales, promos = self._load_sales_and_promos(cur, sku_id, d0, policy, horizon)
            res = rule_forecast_demand(sales, promos, d0, policy, horizon_days=horizon)
        finally:
            conn.close()
        effective_supply = max(0, item["on_hand_qty"] - item["reserved_qty"]) + item["in_transit_qty"]
        return {
            "warehouse_id": warehouse_id,
            "sku_id": sku_id,
            "as_of": snap["as_of"],
            "policy_version": policy.version,
            "d1": f"{res.d1:.2f}",
            "d2": f"{res.d2:.2f}",
            "d3": f"{res.d3:.2f}",
            "base_daily": f"{res.base_daily:.2f}",
            "promo_days": res.promo_days,
            "horizon_days": res.horizon_days,
            "forecast_14d": res.forecast_14d,
            "forecast_qty": res.forecast_qty,
            "safety_stock": res.safety_stock,
            "effective_supply": effective_supply,
            "citations": [
                f"forecast:{sku_id}:forecast_14d",
                f"supply_policy:{policy.version}:lead_time_days",
            ],
        }

    def plan_replenishment(
        self,
        warehouse_id: str,
        *,
        sku_ids: Iterable[str] | None = None,
        as_of: datetime | str | None = None,
    ) -> dict[str, Any]:
        snap = self.get_snapshot(warehouse_id, as_of=as_of, sku_ids=sku_ids)
        policy = SupplyPolicy.from_payload(snap["policy"])
        d0 = to_local_date(snap["as_of"] if as_of is None else as_of)
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                evaluations = []
                for item in snap["items"]:
                    sales, promos = self._load_sales_and_promos(cur, item["sku_id"], d0, policy, policy.horizon_days)
                    sku = SkuInput(
                        sku_id=item["sku_id"],
                        warehouse_id=warehouse_id,
                        supplier_id=item["supplier_id"],
                        unit_cost_cents=item["unit_cost_cents"],
                        moq=item["moq"],
                        pack_size=item["pack_size"],
                        on_hand_qty=item["on_hand_qty"],
                        in_transit_qty=item["in_transit_qty"],
                        reserved_qty=item["reserved_qty"],
                        sales_by_date=sales,
                        promo_dates=promos,
                    )
                    evaluations.append(evaluate_sku(sku, policy, d0))
        finally:
            conn.close()
        plan = build_plan(evaluations, policy, d0, warehouse_id=warehouse_id)
        result = plan.to_dict()
        result.update({
            "snapshot_version": snap["snapshot_version"],
            "snapshot_hash": snap["snapshot_hash"],
            "citations": (
                [f"sku:{line.sku_id}:classification" for line in plan.lines]
                + [f"supply_policy:{policy.version}:plan_budget_cents"]
            ),
        })
        return result

    def replenishment_workbench(
        self,
        warehouse_id: str,
        *,
        sku_ids: Iterable[str] | None = None,
        as_of: datetime | str | None = None,
    ) -> dict[str, Any]:
        """Read-only SP-2027-04-v5 replenishment workbench (v1–v4 stay frozen)."""
        snap = self.get_snapshot(warehouse_id, as_of=as_of, sku_ids=sku_ids)
        base_policy = SupplyPolicy.from_payload(snap["policy"])
        policy = ReplenishmentPolicyV5.from_supply_policy(base_policy)
        d0 = to_local_date(snap["as_of"] if as_of is None else as_of)
        items = snap["items"]
        sales_map: dict[str, dict[date, int]] = {i["sku_id"]: {} for i in items}
        flag_map: dict[str, set[date]] = {i["sku_id"]: set() for i in items}
        promo_map: dict[str, set[date]] = {i["sku_id"]: set() for i in items}
        batch_map: dict[str, list[InboundBatch]] = {i["sku_id"]: [] for i in items}
        receipt_map: dict[str, list[ReceiptFact]] = {i["sku_id"]: [] for i in items}
        if items:
            conn = self._connect()
            try:
                with conn.cursor() as cur:
                    placeholders = ",".join(["%s"] * len(items))
                    ids = [i["sku_id"] for i in items]
                    sales_start = d0 - timedelta(days=policy.lookback_days)
                    sales_end = d0 - timedelta(days=1)
                    cur.execute(
                        f"SELECT sku_id, sale_date, qty, promo_flag FROM sales_history "
                        f"WHERE sku_id IN ({placeholders}) AND sale_date BETWEEN %s AND %s",
                        (*ids, sales_start, sales_end),
                    )
                    for row in cur.fetchall():
                        day = to_local_date(row["sale_date"])
                        sales_map[row["sku_id"]][day] = int(row["qty"])
                        if int(row.get("promo_flag") or 0) == 1:
                            flag_map[row["sku_id"]].add(day)
                    promo_end = d0 + timedelta(days=policy.projection_days - 1)
                    cur.execute(
                        f"SELECT sku_id, promo_date FROM promo_calendar "
                        f"WHERE sku_id IN ({placeholders}) AND promo_date BETWEEN %s AND %s "
                        f"ORDER BY sku_id, promo_date",
                        (*ids, sales_start, promo_end),
                    )
                    for row in cur.fetchall():
                        promo_map[row["sku_id"]].add(to_local_date(row["promo_date"]))
                    cur.execute(
                        f"SELECT sku_id, batch_id, qty, eta_date, transport_mode, source_ref "
                        f"FROM inventory_inbound_batches "
                        f"WHERE snapshot_version=%s AND status='IN_TRANSIT' "
                        f"AND sku_id IN ({placeholders}) "
                        f"ORDER BY sku_id, eta_date, batch_id",
                        (snap["snapshot_version"], *ids),
                    )
                    for row in cur.fetchall():
                        batch_map[row["sku_id"]].append(InboundBatch(
                            batch_id=row["batch_id"],
                            qty=int(row["qty"]),
                            eta_date=to_local_date(row["eta_date"]),
                            transport_mode=row.get("transport_mode"),
                            source_ref=row.get("source_ref"),
                        ))
                    cur.execute(
                        f"SELECT sku_id, receipt_id, purchase_order_ref, expected_qty, received_qty, "
                        f"qualified_qty, inspection_status, source_ref, source_updated_at "
                        f"FROM inventory_receipt_facts "
                        f"WHERE snapshot_version=%s AND sku_id IN ({placeholders}) "
                        f"ORDER BY sku_id, receipt_id",
                        (snap["snapshot_version"], *ids),
                    )
                    for row in cur.fetchall():
                        receipt_map[row["sku_id"]].append(ReceiptFact(
                            receipt_id=row["receipt_id"],
                            purchase_order_ref=row.get("purchase_order_ref"),
                            expected_qty=int(row["expected_qty"]),
                            received_qty=int(row["received_qty"]),
                            qualified_qty=int(row["qualified_qty"]),
                            inspection_status=row["inspection_status"],
                            source_ref=row.get("source_ref"),
                            source_updated_at=format_db_iso(row.get("source_updated_at")),
                        ))
            finally:
                conn.close()

        evaluations = []
        for item in items:
            sku_id = item["sku_id"]
            sku = SkuInputV4(
                sku_id=sku_id,
                title=str(item.get("title") or ""),
                warehouse_id=warehouse_id,
                supplier_id=item["supplier_id"],
                unit_cost_cents=item["unit_cost_cents"],
                moq=item["moq"],
                pack_size=item["pack_size"],
                on_hand_qty=item["on_hand_qty"],
                in_transit_qty=item["in_transit_qty"],
                reserved_qty=item["reserved_qty"],
                sales_by_date=sales_map[sku_id],
                promo_flag_dates=flag_map[sku_id],
                calendar_promo_dates=promo_map[sku_id],
                inbound_batches=tuple(batch_map[sku_id]),
                frozen_qty=int(item.get("frozen_qty") or 0),
                unusable_qty=int(item.get("unusable_qty") or 0),
                receipt_facts=tuple(receipt_map[sku_id]),
            )
            evaluations.append(evaluate_sku_v4(sku, policy, d0))

        result = build_workbench_v4(evaluations, policy, d0, warehouse_id=warehouse_id)
        promo_citations = [
            f"promo_calendar:{sku_id}:{d.isoformat()}"
            for sku_id in sorted(promo_map)
            for d in sorted(promo_map[sku_id])
            if d0 <= d <= d0 + timedelta(days=policy.horizon_days - 1)
        ]
        batch_citations = [
            f"inventory_inbound_batches:{snap['snapshot_version']}:{sku_id}:{b.batch_id}"
            for sku_id in sorted(batch_map)
            for b in batch_map[sku_id]
        ]
        receipt_citations = [
            f"inventory_receipt_facts:{snap['snapshot_version']}:{sku_id}:{r.receipt_id}"
            for sku_id in sorted(receipt_map)
            for r in receipt_map[sku_id]
        ]
        result.update({
            "snapshot_version": snap["snapshot_version"],
            "snapshot_schema": snap.get("snapshot_schema", 1),
            "snapshot_hash": snap["snapshot_hash"],
            "snapshot_as_of": snap["as_of"],
            "source_system": snap.get("source_system"),
            "source_ref": snap.get("source_ref"),
            "warehouse_name": snap["warehouse"].get("name") if snap.get("warehouse") else None,
            "citations": (
                [f"snapshot:{snap['snapshot_version']}:inventory_items"]
                + [f"snapshot:{snap['snapshot_version']}:inventory_inbound_batches"]
                + [f"snapshot:{snap['snapshot_version']}:inventory_receipt_facts"]
                + [f"sales_history:{i['sku_id']}:{policy.lookback_days}d" for i in sorted(items, key=lambda x: x["sku_id"])]
                + promo_citations
                + batch_citations
                + receipt_citations
                + [f"supply_policy:{policy.version}:service_level_bps"]
            ),
            "assumptions": [
                "可售在库 = max(0, 在库 - 预留 - 冻结 - 不可售)；冻结/不可售库存不计入可用供给。",
                "在途库存按批次 ETA 逐日入账：仅预计在断货日前能到的批次参与本次断货模拟；到货日当天计入当日供给。",
                "14 天计划期目标只扣减 ETA 在 14 天内的批次；计划期内的迟到在途不能避免先发生的断货，若存在订单到货前过渡缺口会另行建议补货。",
                "逾期未到、未分批、批次合计大于在途合计数或超过 37 天投影窗口的在途保守不计入可用供给，并在页面提示核对。",
                "收货质检事实存在短收/超收、待检、部分或不合格质检时阻断该 SKU 的补货建议，不把未确认数量当作可用供给。",
                "历史断货识别为启发式：回看窗口内有正销量的 SKU，其 0 销量日按疑似断货剔除。",
                "v1–v4 策略与旧分析/评测输出保持冻结；本工作台默认使用独立的 v5 策略版本（计算继承 v4）。",
                f"补货需求提交后开始计时：常规需求 {policy.proposal_ttl_minutes} 分钟，含紧急下单或到货晚于断货日的 SKU 时 {policy.urgent_proposal_ttl_minutes} 分钟；到期需按最新快照重新计算。",
            ],
            "validity": {
                "proposal_ttl_minutes": int(policy.proposal_ttl_minutes),
                "urgent_proposal_ttl_minutes": int(policy.urgent_proposal_ttl_minutes),
                "generated_at": now_db().isoformat(),
                "ttl_note": (
                    f"提交后开始计时：常规需求 {policy.proposal_ttl_minutes} 分钟，"
                    f"含紧急下单/到货晚于断货 SKU 时 {policy.urgent_proposal_ttl_minutes} 分钟；到期需重新计算。"
                ),
            },
        })
        return result

    @staticmethod
    def require_within_budget(plan: dict[str, Any]) -> None:
        if plan.get("budget_exceeded"):
            raise AppError(
                ErrorCode.PLAN_EXCEEDS_BUDGET,
                f"plan cost {plan.get('total_cost_cents')} exceeds budget {plan.get('budget_cents')}",
            )
        if plan.get("no_replenish_needed"):
            raise AppError(ErrorCode.NO_REPLENISH_NEEDED, "no SKU needs replenishment")

    # ------------------------------------------------------------------ M4
    @staticmethod
    def _tx_now(now: datetime | None) -> datetime:
        if now is None:
            from app.infrastructure.util import now_db

            return now_db()
        return now.replace(tzinfo=None) if now.tzinfo is not None else now

    @staticmethod
    def _next_seq(cur, name: str) -> int:
        cur.execute("SELECT seq_value FROM sequences WHERE name=%s FOR UPDATE", (name,))
        row = cur.fetchone()
        if row is None:
            cur.execute("INSERT INTO sequences (name, seq_value) VALUES (%s, 1)", (name,))
            return 1
        seq = int(row["seq_value"]) + 1
        cur.execute("UPDATE sequences SET seq_value=%s WHERE name=%s", (seq, name))
        return seq

    @staticmethod
    def _audit(
        cur,
        *,
        at: datetime,
        action: str,
        target: str,
        idempotency_key: str | None,
        args_digest: str,
        result: str,
        error_code: str | None = None,
        snapshot_version: int | None = None,
        detail: dict[str, Any] | None = None,
        operator: str | None = None,
        via: str = "replenish_agent",
    ) -> None:
        cur.execute(
            "INSERT INTO audit_log (at, actor, on_behalf_of, via, action, target, idempotency_key, "
            " args_digest, result, error_code, snapshot_version, detail_json) "
            "VALUES (%s,'supply_service',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                at, operator, via, action, target, idempotency_key, args_digest, result,
                error_code, snapshot_version,
                canonical_json(detail) if detail is not None else None,
            ),
        )

    @staticmethod
    def _request_hash(payload: dict[str, Any]) -> str:
        return sha256_hex(canonical_json(payload))

    @staticmethod
    def _parse_arrival(line: dict[str, Any], transport: str, d0: date) -> date:
        raw = line.get("arrival_date")
        if raw:
            try:
                return date.fromisoformat(str(raw))
            except ValueError as exc:
                raise AppError(ErrorCode.APPROVAL_MISMATCH, f"invalid arrival_date: {raw}") from exc
        return d0 + timedelta(days=30 if transport == "sea" else 7)

    def latest_snapshot_identity(self) -> dict[str, Any] | None:
        """Return the newest inventory snapshot identity without loading all rows."""
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT snapshot_version, snapshot_hash FROM inventory_snapshots "
                    "ORDER BY snapshot_version DESC LIMIT 1"
                )
                row = cur.fetchone()
                return (
                    {"snapshot_version": int(row["snapshot_version"]), "snapshot_hash": str(row["snapshot_hash"])}
                    if row else None
                )
        finally:
            conn.close()

    def _normalize_replenishment_lines(
        self,
        cur,
        payload: dict[str, Any],
        *,
        now: datetime,
        drift_code: ErrorCode | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, str]]:
        """Validate snapshot + frozen lines against current rows (shared by execute/preflight)."""
        def fail(code: ErrorCode, message: str) -> None:
            raise AppError(drift_code or code, message)

        snapshot_version = int(payload.get("snapshot_version") or 0)
        snapshot_hash = str(payload.get("snapshot_hash") or "")
        warehouse_id = str(payload.get("warehouse_id") or "")
        lines_in = sorted(payload.get("lines") or [], key=lambda x: str(x.get("sku_id")))
        approved_sku_ids = sorted(payload.get("approved_sku_ids") or [l.get("sku_id") for l in lines_in])
        if not lines_in or not approved_sku_ids:
            fail(ErrorCode.INVALID_APPROVAL_SCOPE, "replenishment requires at least one approved SKU")

        cur.execute(
            "SELECT snapshot_version, snapshot_hash FROM inventory_snapshots "
            "ORDER BY snapshot_version DESC LIMIT 1"
        )
        snap = cur.fetchone()
        if (
            snap is None
            or str(snap["snapshot_hash"]) != snapshot_hash
            or int(snap["snapshot_version"]) != snapshot_version
        ):
            fail(ErrorCode.SNAPSHOT_CHANGED, "inventory snapshot changed after stage")

        if set(approved_sku_ids) != {str(l.get("sku_id")) for l in lines_in}:
            fail(ErrorCode.APPROVAL_MISMATCH, "approved SKU set does not match payload lines")
        if len({str(l.get("sku_id")) for l in lines_in}) != len(lines_in):
            fail(ErrorCode.APPROVAL_MISMATCH, "duplicate sku_id in payload lines")
        d0 = to_local_date(payload.get("as_of") or now.date().isoformat())
        normalized: list[dict[str, Any]] = []
        classifications: dict[str, str] = {}
        for line in lines_in:
            sku_id = str(line.get("sku_id") or "")
            cur.execute(
                "SELECT s.sku_id, s.warehouse_id, s.supplier_id, s.unit_cost_cents, s.active "
                "FROM skus s WHERE s.sku_id=%s",
                (sku_id,),
            )
            sku = cur.fetchone()
            if sku is None or int(sku["active"]) != 1:
                fail(ErrorCode.APPROVAL_MISMATCH, f"sku not active: {sku_id}")
            classification = str(line.get("classification") or "")
            if classification not in {"STOCKOUT_RISK", "PROMO_STOCK", "REGULAR"}:
                fail(ErrorCode.APPROVAL_MISMATCH, f"sku not replenishable: {sku_id}")
            qty = int(line.get("qty") or 0)
            unit_cost = int(line.get("unit_cost_cents") or 0)
            est_cost = int(line.get("est_cost_cents") or 0)
            transport = str(line.get("transport") or "")
            if qty <= 0 or transport not in {"sea", "air"}:
                fail(ErrorCode.APPROVAL_MISMATCH, f"invalid quantity/transport for {sku_id}")
            if (
                str(sku["warehouse_id"]) != warehouse_id
                or str(sku["supplier_id"]) != str(line.get("supplier_id") or "")
                or int(sku["unit_cost_cents"]) != unit_cost
                or qty * unit_cost != est_cost
            ):
                fail(ErrorCode.APPROVAL_MISMATCH, f"frozen line drifted from current sku: {sku_id}")
            arrival = self._parse_arrival(line, transport, d0)
            classifications[sku_id] = classification
            normalized.append({
                "sku_id": sku_id,
                "warehouse_id": warehouse_id,
                "supplier_id": str(sku["supplier_id"]),
                "qty": qty,
                "unit_cost_cents": unit_cost,
                "line_amount_cents": qty * unit_cost,
                "transport": transport,
                "arrival_date": arrival.isoformat(),
            })
        return normalized, classifications

    def check_replenishment_current(self, payload: dict[str, Any], *, now: datetime | None = None) -> None:
        """Read-only preflight used before a replenishment change enters APPLYING."""
        now_dt = self._tx_now(now)
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                self._normalize_replenishment_lines(
                    cur, payload, now=now_dt, drift_code=ErrorCode.REPLAN_REQUIRED,
                )
        finally:
            conn.close()

    def _reject_audit(
        self, *, at: datetime, change_id: str, args_digest: str, error_code: str,
        snapshot_version: int | None, operator: str | None, message: str,
    ) -> None:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                self._audit(
                    cur, at=at, action="replenishment.create", target=change_id,
                    idempotency_key=change_id, args_digest=args_digest, result="REJECTED",
                    error_code=error_code, snapshot_version=snapshot_version,
                    detail={"message": message[:200]}, operator=operator,
                )
        finally:
            conn.close()

    def execute_replenishment(
        self,
        change_id: str,
        payload: dict[str, Any],
        *,
        operator: str,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """T5: idempotent replenishment write (PO drafts + shipping drafts atomically)."""
        now = self._tx_now(now)
        payload = dict(payload)
        request_hash = self._request_hash(payload)
        snapshot_version = int(payload.get("snapshot_version") or 0)
        snapshot_hash = str(payload.get("snapshot_hash") or "")
        warehouse_id = str(payload.get("warehouse_id") or "")
        lines_in = sorted(payload.get("lines") or [], key=lambda x: str(x.get("sku_id")))
        approved_sku_ids = sorted(payload.get("approved_sku_ids") or [l.get("sku_id") for l in lines_in])
        if not lines_in or not approved_sku_ids:
            raise AppError(ErrorCode.INVALID_APPROVAL_SCOPE, "replenishment requires at least one approved SKU")
        conn = business_connect("supply", self.database, autocommit=False, dict_cursor=True)
        try:
            with conn.cursor() as cur:
                # 1) idempotency first
                cur.execute(
                    "SELECT request_hash, receipt_json FROM replenish_executions WHERE idempotency_key=%s",
                    (change_id,),
                )
                existing = cur.fetchone()
                if existing is not None:
                    if existing["request_hash"] != request_hash:
                        self._audit(
                            cur, at=now, action="replenishment.create", target=change_id,
                            idempotency_key=change_id, args_digest=request_hash, result="CONFLICT",
                            error_code=ErrorCode.IDEMPOTENCY_CONFLICT.value,
                            snapshot_version=snapshot_version, operator=operator,
                        )
                        conn.commit()
                        raise AppError(ErrorCode.IDEMPOTENCY_CONFLICT, "same idempotency key with different payload")
                    receipt = _json_obj(existing["receipt_json"])
                    conn.commit()
                    return {"state": "SUCCEEDED", "reused": True, "receipt": receipt, "request_hash": request_hash}

                # 2) snapshot + 3) server-side recompute against current SKUs
                normalized, classifications = self._normalize_replenishment_lines(
                    cur, payload, now=now,
                )

                # 4) group PO by supplier, shipping by (supplier, transport)
                po_groups: dict[str, list[dict[str, Any]]] = {}
                so_groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
                for item in normalized:
                    po_groups.setdefault(item["supplier_id"], []).append(item)
                    so_groups.setdefault((item["supplier_id"], item["transport"]), []).append(item)

                date_tag = now.strftime("%Y%m%d")
                purchase_orders: list[dict[str, Any]] = []
                shipping_orders: list[dict[str, Any]] = []
                for supplier_id in sorted(po_groups):
                    group = po_groups[supplier_id]
                    total = sum(x["line_amount_cents"] for x in group)
                    arrival_max = max(date.fromisoformat(x["arrival_date"]) for x in group)
                    seq = self._next_seq(cur, f"po:{date_tag}")
                    po_no = f"PO-{date_tag}-{seq:04d}"
                    cur.execute(
                        "INSERT INTO purchase_orders (po_no, idempotency_key, change_id, supplier_id, "
                        " warehouse_id, currency, total_amount_cents, status, expected_arrival_date, "
                        " request_hash, operator, via, created_at) "
                        "VALUES (%s,%s,%s,%s,%s,'USD',%s,'DRAFT',%s,%s,%s,'replenish_agent',%s)",
                        (
                            po_no, change_id, change_id, supplier_id, warehouse_id, total,
                            arrival_max, request_hash, operator, now,
                        ),
                    )
                    po_id = int(cur.lastrowid)
                    po_lines = []
                    for idx, item in enumerate(group, start=1):
                        cur.execute(
                            "INSERT INTO purchase_order_lines (purchase_order_id, line_no, sku_id, qty, "
                            " unit_cost_cents, line_amount_cents) VALUES (%s,%s,%s,%s,%s,%s)",
                            (
                                po_id, idx, item["sku_id"], item["qty"],
                                item["unit_cost_cents"], item["line_amount_cents"],
                            ),
                        )
                        po_lines.append({
                            "line_no": idx, "sku_id": item["sku_id"], "qty": item["qty"],
                            "unit_cost_cents": item["unit_cost_cents"],
                            "line_amount_cents": item["line_amount_cents"],
                        })
                    purchase_orders.append({
                        "po_no": po_no, "supplier_id": supplier_id, "warehouse_id": warehouse_id,
                        "currency": "USD", "total_amount_cents": total,
                        "expected_arrival_date": arrival_max.isoformat(),
                        "status": "DRAFT", "lines": po_lines,
                    })

                for supplier_id, transport in sorted(so_groups):
                    group = so_groups[(supplier_id, transport)]
                    eta = max(date.fromisoformat(x["arrival_date"]) for x in group)
                    seq = self._next_seq(cur, f"shp:{date_tag}")
                    shipping_no = f"SHP-{date_tag}-{seq:04d}"
                    cur.execute(
                        "INSERT INTO shipping_orders (shipping_no, idempotency_key, change_id, supplier_id, "
                        " warehouse_id, transport_mode, status, eta_date, request_hash, operator, via, created_at) "
                        "VALUES (%s,%s,%s,%s,%s,%s,'DRAFT',%s,%s,%s,'replenish_agent',%s)",
                        (
                            shipping_no, change_id, change_id, supplier_id, warehouse_id, transport,
                            eta, request_hash, operator, now,
                        ),
                    )
                    so_id = int(cur.lastrowid)
                    so_lines = []
                    for idx, item in enumerate(group, start=1):
                        cur.execute(
                            "INSERT INTO shipping_order_lines (shipping_order_id, line_no, sku_id, qty) "
                            "VALUES (%s,%s,%s,%s)",
                            (so_id, idx, item["sku_id"], item["qty"]),
                        )
                        so_lines.append({
                            "line_no": idx, "sku_id": item["sku_id"], "qty": item["qty"],
                        })
                    shipping_orders.append({
                        "shipping_no": shipping_no, "supplier_id": supplier_id,
                        "warehouse_id": warehouse_id, "transport_mode": transport,
                        "eta_date": eta.isoformat(), "status": "DRAFT", "lines": so_lines,
                    })

                total_amount = sum(po["total_amount_cents"] for po in purchase_orders)
                receipt = {
                    "change_id": change_id,
                    "idempotency_key": change_id,
                    "action": "replenishment",
                    "write_actions": ["create_purchase_order_draft", "create_shipping_order"],
                    "approved_sku_ids": approved_sku_ids,
                    "classifications": classifications,
                    "snapshot_version": snapshot_version,
                    "snapshot_hash": snapshot_hash,
                    "total_amount_cents": total_amount,
                    "purchase_orders": purchase_orders,
                    "shipping_orders": shipping_orders,
                    "request_hash": request_hash,
                }
                cur.execute(
                    "INSERT INTO replenish_executions (idempotency_key, change_id, request_hash, "
                    " receipt_json, created_at) VALUES (%s,%s,%s,%s,%s)",
                    (change_id, change_id, request_hash, canonical_json(receipt), now),
                )
                self._audit(
                    cur, at=now, action="replenishment.create", target=change_id,
                    idempotency_key=change_id, args_digest=request_hash, result="SUCCEEDED",
                    snapshot_version=snapshot_version, operator=operator,
                    detail={
                        "approved_sku_ids": approved_sku_ids,
                        "purchase_orders": [po["po_no"] for po in purchase_orders],
                        "shipping_orders": [so["shipping_no"] for so in shipping_orders],
                        "total_amount_cents": total_amount,
                    },
                )
            conn.commit()
            return {"state": "SUCCEEDED", "reused": False, "receipt": receipt, "request_hash": request_hash}
        except AppError as exc:
            conn.rollback()
            if exc.code != ErrorCode.IDEMPOTENCY_CONFLICT:
                self._reject_audit(
                    at=now, change_id=change_id, args_digest=request_hash,
                    error_code=exc.code.value, snapshot_version=snapshot_version,
                    operator=operator, message=exc.message,
                )
            raise
        except Exception as exc:
            conn.rollback()
            from pymysql.err import IntegrityError

            if isinstance(exc, IntegrityError):
                # Concurrent same-key request won the PK: re-read and replay/reject.
                conn2 = self._connect()
                try:
                    with conn2.cursor() as cur:
                        cur.execute(
                            "SELECT request_hash, receipt_json FROM replenish_executions "
                            "WHERE idempotency_key=%s",
                            (change_id,),
                        )
                        row = cur.fetchone()
                finally:
                    conn2.close()
                if row is not None and row["request_hash"] == request_hash:
                    return {
                        "state": "SUCCEEDED", "reused": True,
                        "receipt": _json_obj(row["receipt_json"]), "request_hash": request_hash,
                    }
                raise AppError(ErrorCode.IDEMPOTENCY_CONFLICT, "idempotency key conflict") from exc
            raise
        finally:
            conn.close()

    def get_replenishment_receipt(self, change_id: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT change_id, request_hash, receipt_json, created_at FROM replenish_executions "
                    "WHERE idempotency_key=%s",
                    (change_id,),
                )
                row = cur.fetchone()
        finally:
            conn.close()
        if row is None:
            return None
        receipt = _json_obj(row["receipt_json"])
        receipt["_request_hash"] = row["request_hash"]
        return receipt

    def verify_replenishment(self, change_id: str) -> dict[str, Any]:
        checks: list[dict[str, Any]] = []

        def add(code: str, name: str, ok: bool, detail: Any = None) -> None:
            checks.append({"code": code, "name": name, "ok": bool(ok), "detail": detail})

        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT change_id, request_hash, receipt_json FROM replenish_executions "
                    "WHERE idempotency_key=%s",
                    (change_id,),
                )
                ex = cur.fetchone()
                if ex is None:
                    add("V-S01", "replenishment receipt exists", False, "receipt not found")
                    return {"verify_state": "MISMATCH", "checks": checks, "mismatches": ["V-S01"]}
                receipt = _json_obj(ex["receipt_json"])
                cur.execute(
                    "SELECT id, po_no, supplier_id, warehouse_id, total_amount_cents, status "
                    "FROM purchase_orders WHERE idempotency_key=%s ORDER BY supplier_id, id",
                    (change_id,),
                )
                pos = list(cur.fetchall())
                cur.execute(
                    "SELECT purchase_order_id, sku_id, qty, unit_cost_cents, line_amount_cents "
                    "FROM purchase_order_lines WHERE purchase_order_id IN ("
                    "SELECT id FROM purchase_orders WHERE idempotency_key=%s) ORDER BY purchase_order_id, line_no",
                    (change_id,),
                )
                po_lines = list(cur.fetchall())
                cur.execute(
                    "SELECT id, shipping_no, supplier_id, transport_mode, warehouse_id, status "
                    "FROM shipping_orders WHERE idempotency_key=%s ORDER BY supplier_id, transport_mode, id",
                    (change_id,),
                )
                sos = list(cur.fetchall())
                cur.execute(
                    "SELECT shipping_order_id, sku_id, qty FROM shipping_order_lines "
                    "WHERE shipping_order_id IN (SELECT id FROM shipping_orders WHERE idempotency_key=%s) "
                    "ORDER BY shipping_order_id, line_no",
                    (change_id,),
                )
                so_lines = list(cur.fetchall())
                cur.execute(
                    "SELECT snapshot_version, snapshot_hash FROM inventory_snapshots "
                    "ORDER BY snapshot_version DESC LIMIT 1"
                )
                snap = cur.fetchone()
                cur.execute(
                    "SELECT COUNT(*) AS c FROM audit_log WHERE target=%s AND action='replenishment.create' "
                    "AND result='SUCCEEDED'",
                    (change_id,),
                )
                audit_ok = int(cur.fetchone()["c"]) >= 1
        finally:
            conn.close()

        approved = sorted(receipt.get("approved_sku_ids") or [])
        classifications = receipt.get("classifications") or {}
        add("V-S01", "replenishment receipt exists", ex is not None and receipt.get("change_id") == change_id,
            {"approved_sku_ids": approved})
        rec_pos = receipt.get("purchase_orders") or []
        rec_sos = receipt.get("shipping_orders") or []
        add("V-S02", "purchase orders grouped per supplier once",
            len([p for p in pos if p["supplier_id"]]) == len({p["supplier_id"] for p in pos})
            and sorted(p["supplier_id"] for p in pos) == sorted(p["supplier_id"] for p in rec_pos),
            {"actual": len(pos), "expected": len(rec_pos)})
        po_skus = sorted({r["sku_id"] for r in po_lines})
        add("V-S03", "approved SKU set matches purchase order lines", po_skus == approved,
            {"po_skus": po_skus, "approved_sku_ids": approved})
        line_by_po: dict[int, list[dict[str, Any]]] = {}
        for ln in po_lines:
            line_by_po.setdefault(int(ln["purchase_order_id"]), []).append(ln)
        amount_ok = sum(int(p["total_amount_cents"]) for p in pos) == int(receipt.get("total_amount_cents") or 0)
        for p in pos:
            lines = line_by_po.get(int(p["id"]), [])
            amount_ok = amount_ok and sum(int(x["line_amount_cents"]) for x in lines) == int(p["total_amount_cents"])
            amount_ok = amount_ok and all(
                int(x["line_amount_cents"]) == int(x["qty"]) * int(x["unit_cost_cents"]) for x in lines
            )
        add("V-S04", "purchase order totals match receipt and line math", amount_ok, None)
        so_groups = sorted((s["supplier_id"], s["transport_mode"]) for s in sos)
        rec_groups = sorted((s["supplier_id"], s["transport_mode"]) for s in rec_sos)
        add("V-S05", "shipping orders grouped per (supplier, transport) once",
            len(so_groups) == len(set(so_groups)) and so_groups == rec_groups,
            {"actual": len(sos), "expected": len(rec_sos)})
        so_skus = sorted({r["sku_id"] for r in so_lines})
        add("V-S06", "no unapproved / non-replenishable SKU written",
            so_skus == approved and all(v in {"STOCKOUT_RISK", "PROMO_STOCK", "REGULAR"} for v in classifications.values()),
            {"so_skus": so_skus})
        snap_ok = (
            snap is not None
            and int(snap["snapshot_version"]) == int(receipt.get("snapshot_version") or 0)
            and str(snap["snapshot_hash"]) == str(receipt.get("snapshot_hash") or "")
        )
        add("V-S07", "inventory snapshot unchanged by draft write", snap_ok, None)
        add("V-S08", "supply audit log has succeeded entry", audit_ok, None)
        mismatches = [c["code"] for c in checks if not c["ok"]]
        return {
            "verify_state": "OK" if not mismatches else "MISMATCH",
            "checks": checks,
            "mismatches": mismatches,
        }

    def list_replenishment_receipts(self) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT idempotency_key, change_id, request_hash, receipt_json, created_at "
                    "FROM replenish_executions ORDER BY created_at, idempotency_key"
                )
                rows = list(cur.fetchall())
        finally:
            conn.close()
        return [
            {
                "idempotency_key": r["idempotency_key"],
                "change_id": r["change_id"],
                "request_hash": r["request_hash"],
                "receipt": _json_obj(r["receipt_json"]),
                "created_at": format_db_iso(r["created_at"]),
            }
            for r in rows
        ]

    def has_replenishment_receipt(self, change_id: str) -> bool:
        return self.get_replenishment_receipt(change_id) is not None