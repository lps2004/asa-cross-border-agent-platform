# -*- coding: utf-8 -*-
"""Derived snapshot graph projection: MySQL authoritative rows -> Neo4j, tracked in graph_projections."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from decimal import Decimal
from typing import Any

from neo4j import GraphDatabase

from app.domain.errors import AppError, ErrorCode
from app.graph.config import Neo4jConfig
from app.graph.schema import (
    ALLOWED_LABELS,
    ALLOWED_RELATIONSHIPS,
    assert_label,
    assert_relationship,
)
from app.infrastructure.db import business_connect
from app.infrastructure.util import canonical_json, make_id, now_db
from scripts._env import schema_topology


def _hash(payload: Any) -> str:
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def _scalar(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def _props(data: dict[str, Any]) -> dict[str, Any]:
    return {k: _scalar(v) for k, v in data.items() if v is not None}


def _node(label: str, entity_id: str, tenant_id: str, env_id: str, snapshot_id: str,
          source_table: str, source_pk: str, row: dict[str, Any]) -> dict[str, Any]:
    assert_label(label)
    key = f"{label}:{entity_id}"
    props = _props(dict(row))
    props.update({
        "key": key,
        "entity_id": entity_id,
        "tenant_id": tenant_id,
        "env_id": env_id,
        "snapshot_id": snapshot_id,
        "source_table": source_table,
        "source_pk": source_pk,
        "source_version": "v1",
        "row_hash": _hash({"label": label, "pk": source_pk, "row": _props(row)}),
    })
    return {"label": label, "key": key, "entity_id": entity_id, "props": props}


def _edge(rel_type: str, start_label: str, end_label: str, start_key: str, end_key: str,
          edge_key: str, tenant_id: str, env_id: str, snapshot_id: str,
          source_table: str, source_pk: str, row: dict[str, Any]) -> dict[str, Any]:
    assert_relationship(rel_type, start_label, end_label)
    props = _props(dict(row))
    props.update({
        "key": edge_key,
        "tenant_id": tenant_id,
        "env_id": env_id,
        "snapshot_id": snapshot_id,
        "source_table": source_table,
        "source_pk": source_pk,
        "source_version": "v1",
        "row_hash": _hash({"type": rel_type, "pk": source_pk, "row": _props(row)}),
    })
    return {
        "type": rel_type, "start_label": start_label, "end_label": end_label,
        "start_key": start_key, "end_key": end_key, "key": edge_key, "props": props,
    }


def collect_graph(
    snapshot: dict[str, Any], supply_rows: dict[str, list[dict[str, Any]]],
    trade_rows: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    """Pure deterministic mapping from canonical rows to whitelisted nodes/edges.

    No synthetic entities are created: absent tables/rows (e.g. zero purchase orders in
    canonical seed) simply yield zero PurchaseOrder nodes/edges.
    """
    tenant_id = str(snapshot["tenant_id"])
    env_id = str(snapshot["env_id"])
    snapshot_id = str(snapshot["snapshot_id"])
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []

    def add_node(label: str, eid: str, table: str, row: dict[str, Any], pk: str | None = None):
        nodes.append(_node(label, eid, tenant_id, env_id, snapshot_id, table, pk or str(eid), row))

    def add_edge(rel: str, sl: str, sk: str, el: str, ek: str, table: str, pk: str, row: dict[str, Any]):
        edge_key = f"{rel}:{sk}->{ek}:{pk}"
        edges.append(_edge(rel, sl, el, sk, ek, edge_key, tenant_id, env_id, snapshot_id, table, pk, row))

    add_node("Tenant", tenant_id, "tenants", {"name": tenant_id})
    add_node("Environment", env_id, "environments", {"tenant_id": tenant_id})
    add_edge("HAS_ENV", "Tenant", f"Tenant:{tenant_id}", "Environment", f"Environment:{env_id}",
             "environments", env_id, {})

    warehouses = supply_rows.get("warehouses") or []
    suppliers = supply_rows.get("suppliers") or []
    skus = supply_rows.get("skus") or []
    inventory = supply_rows.get("inventory") or []
    purchase_orders = supply_rows.get("purchase_orders") or []
    po_lines = supply_rows.get("purchase_order_lines") or []
    orders = trade_rows.get("orders") or []
    order_items = trade_rows.get("order_items") or []

    wh_ids = set()
    for row in warehouses:
        wid = str(row["warehouse_id"])
        wh_ids.add(wid)
        add_node("Warehouse", wid, "warehouses", {
            "warehouse_id": wid, "name": row.get("name"), "country": row.get("country"),
        })
    sup_ids = set()
    for row in suppliers:
        sid = str(row["supplier_id"])
        sup_ids.add(sid)
        add_node("Supplier", sid, "suppliers", {
            "supplier_id": sid, "name": row.get("name"),
            "country": row.get("country"), "currency": row.get("currency"),
        })
    sku_ids = set()
    for row in skus:
        sku = str(row["sku_id"])
        sku_ids.add(sku)
        add_node("SKU", sku, "skus", {
            "sku_id": sku, "title": row.get("title"), "category": row.get("category"),
            "warehouse_id": row.get("warehouse_id"), "supplier_id": row.get("supplier_id"),
            "unit_cost_cents": row.get("unit_cost_cents"), "moq": row.get("moq"),
            "pack_size": row.get("pack_size"), "active": row.get("active"),
        })
        if row.get("warehouse_id") in wh_ids:
            # STORES edge is sourced from the real inventory snapshot when available.
            pass
        if row.get("supplier_id") in sup_ids:
            add_edge("SUPPLIED_BY", "SKU", f"SKU:{sku}", "Supplier", f"Supplier:{row['supplier_id']}",
                     "skus", sku, {})
    # STORES edges with inventory lineage (only real inventory rows; no invented quantities).
    for row in inventory:
        sku = str(row["sku_id"])
        sku_row = next((s for s in skus if str(s["sku_id"]) == sku), None)
        if sku_row is None or sku_row.get("warehouse_id") not in wh_ids:
            continue
        pk = f"{row.get('snapshot_version')}:{sku}"
        add_edge(
            "STORES", "Warehouse", f"Warehouse:{sku_row['warehouse_id']}", "SKU", f"SKU:{sku}",
            "inventory_items", pk, {
                "on_hand_qty": row.get("on_hand_qty"),
                "in_transit_qty": row.get("in_transit_qty"),
                "reserved_qty": row.get("reserved_qty"),
                "inventory_snapshot_version": row.get("snapshot_version"),
            },
        )
    for row in purchase_orders:
        po = str(row["po_no"])
        add_node("PurchaseOrder", po, "purchase_orders", {
            "po_no": po, "supplier_id": row.get("supplier_id"),
            "warehouse_id": row.get("warehouse_id"), "currency": row.get("currency"),
            "total_amount_cents": row.get("total_amount_cents"), "status": row.get("status"),
            "expected_arrival_date": row.get("expected_arrival_date"),
        }, pk=f"purchase_orders:{po}")
        if row.get("supplier_id") in sup_ids:
            add_edge("PLACED_WITH", "PurchaseOrder", f"PurchaseOrder:{po}", "Supplier",
                     f"Supplier:{row['supplier_id']}", "purchase_orders", po, {})
    for row in po_lines:
        po = str(row["po_no"])
        sku = str(row["sku_id"])
        if po and sku in sku_ids:
            pk = f"{po}:{row.get('line_no')}"
            add_edge("CONTAINS_PO", "PurchaseOrder", f"PurchaseOrder:{po}", "SKU", f"SKU:{sku}",
                     "purchase_order_lines", pk, {
                         "qty": row.get("qty"), "unit_cost_cents": row.get("unit_cost_cents"),
                         "line_amount_cents": row.get("line_amount_cents"),
                     })
    for row in orders:
        order_no = str(row["order_no"])
        add_node("SalesOrder", order_no, "orders", {
            "order_no": order_no, "status": row.get("status"),
            "paid_amount_cents": row.get("paid_amount_cents"),
            "paid_at": row.get("paid_at"),
        }, pk=f"orders:{order_no}")
    for row in order_items:
        order_no = str(row["order_no"])
        sku = str(row["sku"])
        if sku in sku_ids:
            pk = f"{order_no}:{row.get('line_no')}"
            add_edge("CONTAINS_ORDER", "SalesOrder", f"SalesOrder:{order_no}", "SKU", f"SKU:{sku}",
                     "order_items", pk, {
                         "line_no": row.get("line_no"), "qty": row.get("qty"),
                         "unit_price_cents": row.get("unit_price_cents"),
                         "category": row.get("category"),
                     })

    nodes.sort(key=lambda n: (n["label"], n["key"]))
    edges.sort(key=lambda e: (e["type"], e["key"]))
    projection_hash = _hash({
        "snapshot_id": snapshot_id,
        "tenant_id": tenant_id,
        "env_id": env_id,
        "nodes": [{"label": n["label"], "key": n["key"], "props": n["props"]} for n in nodes],
        "edges": [{"type": e["type"], "key": e["key"], "start": e["start_key"],
                   "end": e["end_key"], "props": e["props"]} for e in edges],
    })
    counts: dict[str, int] = {label: 0 for label in ALLOWED_LABELS}
    for node in nodes:
        counts[node["label"]] = counts.get(node["label"], 0) + 1
    return {
        "snapshot_id": snapshot_id, "tenant_id": tenant_id, "env_id": env_id,
        "nodes": nodes, "edges": edges, "node_count": len(nodes), "edge_count": len(edges),
        "label_counts": dict(sorted(counts.items())), "hash": projection_hash,
    }


def _resolve_domain_databases(database: str | None) -> tuple[str | None, str | None]:
    if not database or not str(database).endswith("_test"):
        return None, None
    topo = schema_topology()
    return topo["supply"]["test_name"], topo["trade"]["test_name"]


def _connect(schema_key: str, database: str | None, *, dict_cursor: bool = True):
    return business_connect(schema_key, database, autocommit=True, dict_cursor=dict_cursor)


def _fetch_snapshot(intel_db: str | None, snapshot_id: str) -> dict[str, Any]:
    conn = _connect("intel", intel_db)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM analysis_snapshots WHERE snapshot_id=%s", (snapshot_id,))
            row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        raise AppError(ErrorCode.OBJECT_NOT_FOUND, "snapshot not found")
    if row["status"] != "READY":
        raise AppError(ErrorCode.GRAPH_NOT_READY, f"snapshot {snapshot_id} is not READY")
    return dict(row)


def _fetch_domain_rows(supply_db: str | None, trade_db: str | None, as_of: datetime) -> tuple[dict, dict]:
    sconn = _connect("supply", supply_db)
    try:
        with sconn.cursor() as cur:
            cur.execute("SELECT * FROM warehouses ORDER BY warehouse_id")
            warehouses = list(cur.fetchall())
            cur.execute("SELECT * FROM suppliers ORDER BY supplier_id")
            suppliers = list(cur.fetchall())
            cur.execute("SELECT * FROM skus ORDER BY sku_id")
            skus = list(cur.fetchall())
            cur.execute("SELECT MAX(snapshot_version) AS v FROM inventory_snapshots")
            max_inv = cur.fetchone()["v"]
            inventory = []
            if max_inv is not None:
                cur.execute("SELECT * FROM inventory_items WHERE snapshot_version=%s ORDER BY sku_id", (max_inv,))
                inventory = list(cur.fetchall())
            cur.execute(
                "SELECT * FROM purchase_orders WHERE created_at <= %s ORDER BY po_no, id",
                (as_of,),
            )
            purchase_orders = list(cur.fetchall())
            po_lines: list[dict] = []
            if purchase_orders:
                cur.execute(
                    "SELECT l.*, po.po_no FROM purchase_order_lines l "
                    "JOIN purchase_orders po ON po.id=l.purchase_order_id "
                    "WHERE po.created_at <= %s ORDER BY po.po_no, l.line_no",
                    (as_of,),
                )
                po_lines = list(cur.fetchall())
    finally:
        sconn.close()
    tconn = _connect("trade", trade_db)
    try:
        with tconn.cursor() as cur:
            cur.execute("SELECT * FROM orders WHERE paid_at <= %s ORDER BY order_no", (as_of,))
            orders = list(cur.fetchall())
            cur.execute(
                "SELECT oi.*, o.order_no FROM order_items oi JOIN orders o ON o.id=oi.order_id "
                "WHERE o.paid_at <= %s ORDER BY o.order_no, oi.line_no",
                (as_of,),
            )
            order_items = list(cur.fetchall())
    finally:
        tconn.close()
    return (
        {"warehouses": warehouses, "suppliers": suppliers, "skus": skus, "inventory": inventory,
         "purchase_orders": purchase_orders, "purchase_order_lines": po_lines},
        {"orders": orders, "order_items": order_items},
    )


def _upsert_projection_row(database: str | None, snapshot_id: str, *, status: str,
                           hash_value: str, node_count: int, edge_count: int) -> None:
    projection_id = make_id("GP-", snapshot_id)
    conn = _connect("intel", database)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO graph_projections (graph_projection_id, snapshot_id, status, hash, node_count, edge_count, built_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s) "
                "ON DUPLICATE KEY UPDATE status=VALUES(status), hash=VALUES(hash), "
                " node_count=VALUES(node_count), edge_count=VALUES(edge_count), built_at=VALUES(built_at)",
                (projection_id, snapshot_id, status, hash_value, node_count, edge_count,
                 now_db() if status == "READY" else None),
            )
    finally:
        conn.close()


def _delete_snapshot_graph(driver, database: str, snapshot_id: str) -> None:
    with driver.session(database=database) as session:
        session.run("MATCH (n {snapshot_id: $sid}) DETACH DELETE n", sid=snapshot_id).consume()


def _write_graph(driver, database: str, graph: dict[str, Any]) -> None:
    def work(tx):
        tx.run(
            "MATCH (n {tenant_id: $tenant_id, env_id: $env_id, snapshot_id: $snapshot_id}) DETACH DELETE n",
            tenant_id=graph["tenant_id"], env_id=graph["env_id"], snapshot_id=graph["snapshot_id"],
        ).consume()
        by_label: dict[str, list[dict[str, Any]]] = {}
        for node in graph["nodes"]:
            assert_label(node["label"])
            by_label.setdefault(node["label"], []).append({"key": node["key"], "props": node["props"]})
        for label, rows in by_label.items():
            query = (
                f"UNWIND $rows AS row "
                f"MERGE (n:`{label}` {{tenant_id: $tenant_id, env_id: $env_id, snapshot_id: $snapshot_id, key: row.key}}) "
                f"SET n += row.props"
            )
            tx.run(query, rows=rows, tenant_id=graph["tenant_id"], env_id=graph["env_id"],
                   snapshot_id=graph["snapshot_id"]).consume()
        by_rel: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
        for edge in graph["edges"]:
            assert_relationship(edge["type"], edge["start_label"], edge["end_label"])
            by_rel.setdefault((edge["type"], edge["start_label"], edge["end_label"]), []).append({
                "start_key": edge["start_key"], "end_key": edge["end_key"],
                "key": edge["key"], "props": edge["props"],
            })
        for (rel, sl, el), rows in by_rel.items():
            query = (
                f"UNWIND $rows AS row "
                f"MATCH (a:`{sl}` {{tenant_id: $tenant_id, env_id: $env_id, snapshot_id: $snapshot_id, key: row.start_key}}) "
                f"MATCH (b:`{el}` {{tenant_id: $tenant_id, env_id: $env_id, snapshot_id: $snapshot_id, key: row.end_key}}) "
                f"MERGE (a)-[r:`{rel}` {{key: row.key}}]->(b) SET r += row.props"
            )
            tx.run(query, rows=rows, tenant_id=graph["tenant_id"], env_id=graph["env_id"],
                   snapshot_id=graph["snapshot_id"]).consume()

    with driver.session(database=database) as session:
        session.execute_write(work)


def _writer_driver(cfg: Neo4jConfig):
    cfg.validate_writer()
    return GraphDatabase.driver(cfg.uri, auth=(cfg.write_user, cfg.write_password))


def build_projection(
    snapshot_id: str, *, database: str | None = None, config: Neo4jConfig | None = None,
    supply_database: str | None = None, trade_database: str | None = None, driver=None,
) -> dict[str, Any]:
    cfg = config or Neo4jConfig.from_env()
    snapshot = _fetch_snapshot(database, snapshot_id)
    default_supply, default_trade = _resolve_domain_databases(database)
    supply_db = supply_database or default_supply
    trade_db = trade_database or default_trade
    projection_id = make_id("GP-", snapshot_id)
    _upsert_projection_row(database, snapshot_id, status="BUILDING", hash_value="0" * 64,
                           node_count=0, edge_count=0)
    own_driver = driver is None
    drv = driver or _writer_driver(cfg)
    try:
        supply_rows, trade_rows = _fetch_domain_rows(supply_db, trade_db, snapshot["as_of"])
        graph = collect_graph(snapshot, supply_rows, trade_rows)
        _write_graph(drv, cfg.database, graph)
        _upsert_projection_row(database, snapshot_id, status="READY", hash_value=graph["hash"],
                               node_count=graph["node_count"], edge_count=graph["edge_count"])
        return {
            "graph_projection_id": projection_id, "snapshot_id": snapshot_id, "status": "READY",
            "hash": graph["hash"], "node_count": graph["node_count"], "edge_count": graph["edge_count"],
            "label_counts": graph["label_counts"],
        }
    except Exception as exc:  # noqa: BLE001
        try:
            _delete_snapshot_graph(drv, cfg.database, snapshot_id)
        except Exception:  # noqa: BLE001
            pass
        _upsert_projection_row(database, snapshot_id, status="FAILED", hash_value="0" * 64,
                               node_count=0, edge_count=0)
        if isinstance(exc, AppError):
            raise
        raise AppError(ErrorCode.GRAPH_BUILD_FAILED, f"graph projection failed: {type(exc).__name__}") from None
    finally:
        if own_driver:
            drv.close()


def projection_status(snapshot_id: str, *, database: str | None = None) -> dict[str, Any] | None:
    conn = _connect("intel", database)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM graph_projections WHERE snapshot_id=%s", (snapshot_id,))
            row = cur.fetchone()
            return dict(row) if row else None
    finally:
        conn.close()


def current_snapshot(tenant_id: str, env_id: str, *, database: str | None = None) -> dict[str, Any] | None:
    conn = _connect("intel", database)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM analysis_snapshots WHERE tenant_id=%s AND env_id=%s AND status='READY' "
                "ORDER BY version DESC, created_at DESC LIMIT 1",
                (tenant_id, env_id),
            )
            row = cur.fetchone()
            return dict(row) if row else None
    finally:
        conn.close()


def ensure_indexes(*, config: Neo4jConfig | None = None, driver=None) -> None:
    """Create lookup indexes for the whitelisted projection labels (idempotent)."""
    cfg = config or Neo4jConfig.from_env()
    own = driver is None
    drv = driver or _writer_driver(cfg)
    try:
        with drv.session(database=cfg.database) as session:
            for label in ALLOWED_LABELS:
                session.run(
                    f"CREATE INDEX {label.lower()}_scope_key IF NOT EXISTS "
                    f"FOR (n:`{label}`) ON (n.tenant_id, n.env_id, n.snapshot_id, n.key)"
                ).consume()
    finally:
        if own:
            drv.close()