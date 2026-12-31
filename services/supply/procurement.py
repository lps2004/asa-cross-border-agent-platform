# -*- coding: utf-8 -*-
"""M20 read-only procurement fulfillment read model.

Reuses existing purchase_orders / purchase_order_lines / inventory_receipt_facts /
inventory_inbound_batches; verifies the selected warehouse snapshot hash through
SupplyService.get_snapshot and never writes to any table.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from app.domain.errors import AppError, ErrorCode
from app.infrastructure.db import business_connect
from app.rules.common import to_local_date
from app.rules.procurement_fulfillment import (
    SCORECARD_MIN_SAMPLE,
    SCORECARD_WINDOW_DAYS,
    ProcurementReceiptFact,
    PurchaseOrderLine,
    PurchaseOrderRecord,
    SupplierInfo,
    build_order_timeline,
    evaluate_purchase_order,
    evaluate_supplier_scorecards,
    normalize_receipt,
    summarize_procurement,
)
from services.supply.service import SupplyService

PROCUREMENT_ASSUMPTIONS = [
    "到货状态按采购单行合计数量与关联收货事实实收合计比较：实收为 0 为待收货，0 < 实收 < 订购量为部分到货，实收 >= 订购量为已到齐；质检/数量差异与到货状态分开标记。",
    "逾期仅针对未到齐采购单：as_of 晚于预计到货日才计逾期，到期日当天不算逾期。",
    "收货事实按 purchase_order_ref = po_no 关联；无法关联到当前仓库采购单的事实单独列示，不静默丢弃。",
    f"供应商评分窗口为 as_of 前 {SCORECARD_WINDOW_DAYS} 天；已完成采购单少于 {SCORECARD_MIN_SAMPLE} 张时显示样本不足、不给出分数。",
    "准时判定仅使用收货事实 source_updated_at；缺失时间戳记为无法判定，不按预计到货日猜测交期偏差。",
    "在途批次没有采购单外键，仅按 SKU 归集展示，不代表与具体采购单直接绑定。",
    "本页为只读履约读模型，不修改采购单、库存、补货策略或审批执行账本。",
]


class ProcurementFulfillmentService:
    def __init__(self, database: str | None = None):
        self.database = database

    def _connect(self):
        return business_connect("supply", self.database, autocommit=True, dict_cursor=True)

    @staticmethod
    def _validate_po_no(po_no: str) -> str:
        value = (po_no or "").strip()
        if not value:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "po_no is required")
        return value

    def _load(self, warehouse_id: str, *, as_of: str | datetime | None) -> dict[str, Any]:
        if not warehouse_id or not str(warehouse_id).strip():
            raise AppError(ErrorCode.INVALID_ARGUMENT, "warehouse_id is required")
        warehouse_id = str(warehouse_id).strip()
        supply = SupplyService(database=self.database)
        snap = supply.get_snapshot(warehouse_id, as_of=as_of)
        eval_date = to_local_date(snap["as_of"] if as_of is None else as_of)
        version = int(snap["snapshot_version"])

        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT po.id, po.po_no, po.change_id, po.supplier_id, po.warehouse_id, po.currency, "
                    "po.total_amount_cents, po.status, po.expected_arrival_date, po.operator, po.via, "
                    "po.created_at, s.name AS supplier_name "
                    "FROM purchase_orders po LEFT JOIN suppliers s ON s.supplier_id=po.supplier_id "
                    "WHERE po.warehouse_id=%s ORDER BY po.expected_arrival_date, po.po_no",
                    (warehouse_id,),
                )
                po_rows = list(cur.fetchall())

                lines_by_po: dict[int, list[PurchaseOrderLine]] = {}
                if po_rows:
                    po_ids = [int(r["id"]) for r in po_rows]
                    placeholders = ",".join(["%s"] * len(po_ids))
                    cur.execute(
                        f"SELECT pol.purchase_order_id, pol.line_no, pol.sku_id, pol.qty, pol.unit_cost_cents, "
                        f"pol.line_amount_cents, sku.title FROM purchase_order_lines pol "
                        f"JOIN skus sku ON sku.sku_id=pol.sku_id "
                        f"WHERE pol.purchase_order_id IN ({placeholders}) "
                        f"ORDER BY pol.purchase_order_id, pol.line_no",
                        tuple(po_ids),
                    )
                    for row in cur.fetchall():
                        lines_by_po.setdefault(int(row["purchase_order_id"]), []).append(PurchaseOrderLine(
                            line_no=int(row["line_no"]),
                            sku_id=row["sku_id"],
                            title=row.get("title") or "",
                            qty=int(row["qty"]),
                            unit_cost_cents=int(row["unit_cost_cents"]),
                            line_amount_cents=int(row["line_amount_cents"]),
                        ))

                cur.execute(
                    "SELECT receipt_id, sku_id, warehouse_id, purchase_order_ref, expected_qty, received_qty, "
                    "qualified_qty, inspection_status, source_ref, source_updated_at "
                    "FROM inventory_receipt_facts WHERE snapshot_version=%s AND warehouse_id=%s ORDER BY receipt_id",
                    (version, warehouse_id),
                )
                receipt_rows = list(cur.fetchall())

                cur.execute(
                    "SELECT batch_id, sku_id, warehouse_id, qty, eta_date, transport_mode, source_ref, status "
                    "FROM inventory_inbound_batches WHERE snapshot_version=%s AND warehouse_id=%s "
                    "ORDER BY eta_date, batch_id",
                    (version, warehouse_id),
                )
                batch_rows = list(cur.fetchall())
        finally:
            conn.close()

        records: dict[str, PurchaseOrderRecord] = {}
        supplier_names: dict[str, str] = {}
        po_list: list[tuple[PurchaseOrderRecord, str]] = []
        for row in po_rows:
            lines = tuple(lines_by_po.get(int(row["id"]), ()))
            record = PurchaseOrderRecord(
                po_no=row["po_no"],
                supplier_id=row["supplier_id"],
                warehouse_id=row["warehouse_id"],
                expected_arrival_date=row["expected_arrival_date"],
                created_at=row.get("created_at"),
                total_amount_cents=int(row["total_amount_cents"]),
                currency=row.get("currency") or "USD",
                status=row.get("status") or "DRAFT",
                lines=lines,
            )
            records[record.po_no] = record
            supplier_names[record.supplier_id] = row.get("supplier_name") or record.supplier_id
            po_list.append((record, row.get("supplier_name") or record.supplier_id))

        linked: dict[str, list[ProcurementReceiptFact]] = {po_no: [] for po_no in records}
        unlinked: list[dict[str, Any]] = []
        for row in receipt_rows:
            raw = ProcurementReceiptFact(
                receipt_id=row["receipt_id"],
                sku_id=row["sku_id"],
                purchase_order_ref=row.get("purchase_order_ref"),
                expected_qty=int(row["expected_qty"]),
                received_qty=int(row["received_qty"]),
                qualified_qty=int(row["qualified_qty"]),
                inspection_status=row["inspection_status"],
                source_ref=row.get("source_ref"),
                source_updated_at=row.get("source_updated_at"),
            )
            ref = (raw.purchase_order_ref or "").strip()
            if ref and ref in linked:
                linked[ref].append(raw)
            else:
                item = normalize_receipt(raw)
                item["warehouse_id"] = row.get("warehouse_id") or warehouse_id
                item["unlinked_reason"] = "NO_PO_REF" if not ref else "PO_NOT_FOUND_IN_WAREHOUSE"
                unlinked.append(item)

        evaluations = [
            evaluate_purchase_order(record, linked.get(record.po_no, []), eval_date)
            for record, _name in po_list
        ]
        suppliers = [
            SupplierInfo(supplier_id=sid, name=name)
            for sid, name in sorted(supplier_names.items())
        ]
        scorecards = evaluate_supplier_scorecards(
            suppliers,
            [(record, linked.get(record.po_no, [])) for record, _name in po_list],
            eval_date,
        )
        batches = [
            {
                "batch_id": row["batch_id"],
                "sku_id": row["sku_id"],
                "warehouse_id": row.get("warehouse_id") or warehouse_id,
                "qty": int(row["qty"]),
                "eta_date": row["eta_date"].isoformat() if hasattr(row["eta_date"], "isoformat") else str(row["eta_date"]),
                "transport_mode": row.get("transport_mode"),
                "source_ref": row.get("source_ref"),
                "status": row.get("status") or "IN_TRANSIT",
            }
            for row in batch_rows
        ]
        summary = summarize_procurement(
            evaluations,
            scorecards,
            unlinked_receipts=unlinked,
            batches=batches,
        )
        return {
            "warehouse_id": warehouse_id,
            "warehouse_name": snap["warehouse"].get("name") if snap.get("warehouse") else None,
            "as_of": eval_date.isoformat(),
            "snapshot_as_of": snap["as_of"],
            "snapshot_version": version,
            "snapshot_schema": snap.get("snapshot_schema", 1),
            "snapshot_hash": snap["snapshot_hash"],
            "eval_date": eval_date,
            "records": records,
            "supplier_names": supplier_names,
            "receipts_by_po": linked,
            "evaluations": evaluations,
            "scorecards": scorecards,
            "unlinked": unlinked,
            "batches": batches,
            "summary": summary,
        }

    @staticmethod
    def _overview_order(evaluation: dict[str, Any], supplier_name: str) -> dict[str, Any]:
        return {
            "po_no": evaluation["po_no"],
            "supplier_id": evaluation["supplier_id"],
            "supplier_name": supplier_name,
            "warehouse_id": evaluation["warehouse_id"],
            "status": evaluation["status"],
            "currency": evaluation["currency"],
            "total_amount_cents": evaluation["total_amount_cents"],
            "expected_arrival_date": evaluation["expected_arrival_date"],
            "created_at": evaluation["created_at"],
            "ordered_qty": evaluation["ordered_qty"],
            "received_qty": evaluation["received_qty"],
            "qualified_qty": evaluation["qualified_qty"],
            "remaining_qty": evaluation["remaining_qty"],
            "progress_pct": evaluation["progress_pct"],
            "arrival_status": evaluation["arrival_status"],
            "is_overdue": evaluation["is_overdue"],
            "overdue_days": evaluation["overdue_days"],
            "qc_exception": evaluation["qc_exception"],
            "qc_exception_reasons": evaluation["qc_exception_reasons"],
            "has_qty_discrepancy": evaluation["has_qty_discrepancy"],
            "qty_discrepancy_reasons": evaluation["qty_discrepancy_reasons"],
            "receipt_count": evaluation["receipt_count"],
            "line_count": len(evaluation["line_fulfillment"]),
            "latest_receipt_at": evaluation["latest_receipt_at"],
        }

    def overview(self, warehouse_id: str, *, as_of: str | datetime | None = None) -> dict[str, Any]:
        data = self._load(warehouse_id, as_of=as_of)
        orders = [
            self._overview_order(ev, data["supplier_names"].get(ev["supplier_id"], ev["supplier_id"]))
            for ev in data["evaluations"]
        ]
        citations = [
            f"snapshot:{data['snapshot_version']}:inventory_receipt_facts",
            f"snapshot:{data['snapshot_version']}:inventory_inbound_batches",
            f"purchase_orders:{data['warehouse_id']}:{len(orders)}",
        ]
        citations += [f"purchase_order:{o['po_no']}" for o in orders]
        citations += [f"inventory_receipt_facts:{data['snapshot_version']}:{u['warehouse_id']}:{u['receipt_id']}"
                      for u in data["unlinked"]]
        return {
            "warehouse_id": data["warehouse_id"],
            "warehouse_name": data["warehouse_name"],
            "as_of": data["as_of"],
            "snapshot_as_of": data["snapshot_as_of"],
            "snapshot_version": data["snapshot_version"],
            "snapshot_schema": data["snapshot_schema"],
            "snapshot_hash": data["snapshot_hash"],
            "scorecard_window_days": SCORECARD_WINDOW_DAYS,
            "scorecard_min_sample": SCORECARD_MIN_SAMPLE,
            "summary": data["summary"],
            "orders": orders,
            "suppliers": data["scorecards"],
            "unlinked_receipts": data["unlinked"],
            "in_transit_batches": data["batches"],
            "assumptions": list(PROCUREMENT_ASSUMPTIONS),
            "citations": citations,
        }

    def order_warehouse(self, po_no: str) -> str | None:
        po_no = self._validate_po_no(po_no)
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT warehouse_id FROM purchase_orders WHERE po_no=%s", (po_no,))
                row = cur.fetchone()
                return str(row["warehouse_id"]) if row else None
        finally:
            conn.close()

    def order_detail(
        self,
        po_no: str,
        *,
        warehouse_id: str | None = None,
        as_of: str | datetime | None = None,
    ) -> dict[str, Any]:
        po_no = self._validate_po_no(po_no)
        if warehouse_id is not None and not str(warehouse_id).strip():
            raise AppError(ErrorCode.INVALID_ARGUMENT, "warehouse_id must not be empty")
        resolved_wh = warehouse_id
        if resolved_wh is None:
            resolved_wh = self.order_warehouse(po_no)
            if resolved_wh is None:
                raise AppError(ErrorCode.OBJECT_NOT_FOUND, f"purchase order {po_no} not found")
        data = self._load(str(resolved_wh).strip(), as_of=as_of)
        record = data["records"].get(po_no)
        if record is None:
            raise AppError(ErrorCode.OBJECT_NOT_FOUND, f"purchase order {po_no} not found")
        linked = data["receipts_by_po"].get(po_no, [])
        evaluation = evaluate_purchase_order(record, linked, data["eval_date"])
        order_skus = {line.sku_id for line in record.lines}
        batches = [
            {**b, "link_basis": "SKU"}
            for b in data["batches"] if b["sku_id"] in order_skus
        ]
        timeline = build_order_timeline(record, linked, data["eval_date"])
        supplier_card = next(
            (c for c in data["scorecards"] if c["supplier_id"] == record.supplier_id), None
        )
        order_payload = {
            **evaluation,
            "supplier_name": data["supplier_names"].get(record.supplier_id, record.supplier_id),
            "in_transit_batches": batches,
            "timeline": timeline,
        }
        return {
            "warehouse_id": data["warehouse_id"],
            "warehouse_name": data["warehouse_name"],
            "as_of": data["as_of"],
            "snapshot_as_of": data["snapshot_as_of"],
            "snapshot_version": data["snapshot_version"],
            "snapshot_schema": data["snapshot_schema"],
            "snapshot_hash": data["snapshot_hash"],
            "order": order_payload,
            "supplier": supplier_card,
            "assumptions": list(PROCUREMENT_ASSUMPTIONS),
            "citations": [
                f"snapshot:{data['snapshot_version']}:inventory_receipt_facts",
                f"snapshot:{data['snapshot_version']}:inventory_inbound_batches",
                f"purchase_order:{po_no}",
                *[f"inventory_receipt_facts:{data['snapshot_version']}:{data['warehouse_id']}:{r['receipt_id']}"
                  for r in evaluation["receipt_facts"]],
            ],
        }
