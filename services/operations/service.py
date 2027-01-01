# -*- coding: utf-8 -*-
"""M22 read-only operations overview service.

Reads supply snapshot facts through SupplyService (hash-verified) and paid
trade order lines directly; never writes to supply/trade/control/intel tables.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from app.domain.errors import AppError, ErrorCode
from app.infrastructure.db import business_connect
from app.rules.operations import (
    DEFAULT_WINDOW_DAYS,
    build_overview_payload,
    validate_window_days,
)
from app.rules.competitor_diff import build_competitor_diff_payload
from app.rules.product_selection import build_selection_payload
from services.operations.competitor_profile import OwnProductProfileLoader
from services.operations.market_snapshot import MarketSnapshotLoader
from services.supply.procurement import ProcurementFulfillmentService
from services.supply.service import SupplyService


class OperationsService:
    def __init__(
        self,
        *,
        supply_database: str | None = None,
        trade_database: str | None = None,
        market_snapshot_path: str | Path | None = None,
        own_profile_path: str | Path | None = None,
    ):
        self.supply_database = supply_database
        self.trade_database = trade_database
        self.market_snapshot_path = market_snapshot_path
        self.own_profile_path = own_profile_path

    def _supply_connect(self):
        return business_connect("supply", self.supply_database, autocommit=True, dict_cursor=True)

    def _trade_connect(self):
        return business_connect("trade", self.trade_database, autocommit=True, dict_cursor=True)

    def _load_active_sku_ids(self) -> set[str]:
        conn = self._supply_connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT sku_id FROM skus WHERE active=1")
                return {str(r["sku_id"]) for r in cur.fetchall()}
        finally:
            conn.close()

    def _load_paid_trade_rows(self) -> list[dict[str, Any]]:
        conn = self._trade_connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT o.id AS order_id, o.order_no, o.status, o.paid_at, "
                    "oi.line_no, oi.sku, oi.title, oi.category, oi.qty, oi.unit_price_cents, "
                    "oi.discount_share_cents, oi.returned_qty "
                    "FROM orders o JOIN order_items oi ON oi.order_id = o.id "
                    "WHERE o.status IN ('PAID','SHIPPED','DELIVERED') AND o.paid_at IS NOT NULL "
                    "ORDER BY o.id, oi.line_no"
                )
                return list(cur.fetchall())
        finally:
            conn.close()

    def overview(self, warehouse_id: str, *, window_days: int = DEFAULT_WINDOW_DAYS) -> dict[str, Any]:
        if not warehouse_id or not str(warehouse_id).strip():
            raise AppError(ErrorCode.INVALID_ARGUMENT, "warehouse_id is required")
        warehouse_id = str(warehouse_id).strip()
        window_days = validate_window_days(window_days)
        snapshot = SupplyService(database=self.supply_database).get_snapshot(warehouse_id)
        all_sku_ids = self._load_active_sku_ids()
        trade_rows = self._load_paid_trade_rows()
        snapshot_meta = {
            "warehouse_id": warehouse_id,
            "warehouse_name": (snapshot.get("warehouse") or {}).get("name") or warehouse_id,
            "as_of": snapshot.get("as_of"),
            "snapshot_version": int(snapshot.get("snapshot_version") or 0),
            "snapshot_hash": str(snapshot.get("snapshot_hash") or ""),
        }
        return build_overview_payload(
            warehouse_id=warehouse_id,
            snapshot=snapshot_meta,
            items=list(snapshot.get("items") or []),
            trade_rows=trade_rows,
            all_sku_ids=all_sku_ids,
            window_days=window_days,
        )

    def selection(
        self,
        warehouse_id: str,
        *,
        tenant_id: str,
        env_id: str,
        window_days: int = DEFAULT_WINDOW_DAYS,
    ) -> dict[str, Any]:
        if not warehouse_id or not str(warehouse_id).strip():
            raise AppError(ErrorCode.INVALID_ARGUMENT, "warehouse_id is required")
        warehouse_id = str(warehouse_id).strip()
        window_days = validate_window_days(window_days)
        market_snapshot = MarketSnapshotLoader(path=self.market_snapshot_path).load(
            tenant_id=tenant_id, env_id=env_id,
        )
        overview = self.overview(warehouse_id, window_days=window_days)
        procurement_overview = ProcurementFulfillmentService(database=self.supply_database).overview(
            warehouse_id,
        )
        scorecards = list(procurement_overview.get("suppliers") or [])
        return build_selection_payload(
            warehouse_id=warehouse_id,
            window_days=window_days,
            overview=overview,
            snapshot=market_snapshot,
            scorecards=scorecards,
        )

    def competitor_diff(
        self,
        warehouse_id: str,
        *,
        tenant_id: str,
        env_id: str,
        window_days: int = DEFAULT_WINDOW_DAYS,
    ) -> dict[str, Any]:
        if not warehouse_id or not str(warehouse_id).strip():
            raise AppError(ErrorCode.INVALID_ARGUMENT, "warehouse_id is required")
        warehouse_id = str(warehouse_id).strip()
        window_days = validate_window_days(window_days)
        market_snapshot = MarketSnapshotLoader(path=self.market_snapshot_path).load(
            tenant_id=tenant_id, env_id=env_id,
        )
        own_profiles = OwnProductProfileLoader(path=self.own_profile_path).load(
            tenant_id=tenant_id, env_id=env_id,
        )
        overview = self.overview(warehouse_id, window_days=window_days)
        return build_competitor_diff_payload(
            warehouse_id=warehouse_id,
            window_days=window_days,
            overview=overview,
            snapshot=market_snapshot,
            own_profiles=own_profiles,
        )
