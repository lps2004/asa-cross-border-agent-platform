# -*- coding: utf-8 -*-
"""DB-backed SupplyService: loads seeded policy/snapshot/history and calls pure rules."""
from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta
from typing import Any, Iterable

from app.domain.errors import AppError, ErrorCode
from app.infrastructure.db import business_connect
from app.infrastructure.util import canonical_json, format_db_iso, sha256_hex
from app.rules.common import to_local_date, to_local_naive_datetime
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
                    "SELECT snapshot_version, as_of, snapshot_hash FROM inventory_snapshots "
                    "WHERE as_of <= %s ORDER BY snapshot_version DESC LIMIT 1",
                    (as_of_dt,),
                )
                snap = cur.fetchone()
                if not snap:
                    raise AppError(ErrorCode.DATA_INCOMPLETE, "inventory snapshot is missing")
                version = int(snap["snapshot_version"])
                cur.execute(
                    "SELECT i.sku_id, i.on_hand_qty, i.in_transit_qty, i.reserved_qty, "
                    "s.title, s.category, s.supplier_id, s.unit_cost_cents, s.moq, s.pack_size "
                    "FROM inventory_items i JOIN skus s ON s.sku_id=i.sku_id "
                    "WHERE i.snapshot_version=%s AND s.warehouse_id=%s AND s.active=1 "
                    "ORDER BY i.sku_id",
                    (version, warehouse_id),
                )
                all_rows = list(cur.fetchall())
                # Verify snapshot hash against frozen as_of and all rows in snapshot.
                cur.execute(
                    "SELECT i.sku_id, i.on_hand_qty, i.in_transit_qty, i.reserved_qty "
                    "FROM inventory_items i WHERE i.snapshot_version=%s ORDER BY i.sku_id",
                    (version,),
                )
                hash_rows = list(cur.fetchall())
                cur.execute("SELECT meta_value FROM meta WHERE meta_key='as_of_frozen'")
                meta = cur.fetchone()
                frozen_as_of = meta["meta_value"] if meta else format_db_iso(snap["as_of"])
                payload = {
                    "snapshot_version": version,
                    "as_of": frozen_as_of,
                    "items": [
                        {
                            "sku_id": r["sku_id"],
                            "on_hand_qty": int(r["on_hand_qty"]),
                            "in_transit_qty": int(r["in_transit_qty"]),
                            "reserved_qty": int(r["reserved_qty"]),
                        }
                        for r in sorted(hash_rows, key=lambda x: x["sku_id"])
                    ],
                }
                actual_hash = sha256_hex(canonical_json(payload))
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
                available = max(0, int(r["on_hand_qty"]) - int(r["reserved_qty"])) + int(r["in_transit_qty"])
                item = {
                    "sku_id": r["sku_id"],
                    "warehouse_id": warehouse_id,
                    "title": r["title"],
                    "category": r["category"],
                    "supplier_id": r["supplier_id"],
                    "unit_cost_cents": int(r["unit_cost_cents"]),
                    "moq": int(r["moq"]),
                    "pack_size": int(r["pack_size"]),
                    "on_hand_qty": int(r["on_hand_qty"]),
                    "in_transit_qty": int(r["in_transit_qty"]),
                    "reserved_qty": int(r["reserved_qty"]),
                    "available_qty": available,
                }
                items.append(item)
                citations.append(f"inventory:{r['sku_id']}:on_hand_qty")
                citations.append(f"inventory:{r['sku_id']}:available_qty")
            citations.append(f"supply_policy:{policy.version}:plan_budget_cents")
            return {
                "warehouse": wh,
                "snapshot_version": version,
                "snapshot_hash": snap["snapshot_hash"],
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

    @staticmethod
    def require_within_budget(plan: dict[str, Any]) -> None:
        if plan.get("budget_exceeded"):
            raise AppError(
                ErrorCode.PLAN_EXCEEDS_BUDGET,
                f"plan cost {plan.get('total_cost_cents')} exceeds budget {plan.get('budget_cents')}",
            )
        if plan.get("no_replenish_needed"):
            raise AppError(ErrorCode.NO_REPLENISH_NEEDED, "no SKU needs replenishment")