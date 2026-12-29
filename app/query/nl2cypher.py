# -*- coding: utf-8 -*-
"""M8 NL2Cypher: typed GraphQueryPlan -> fixed parameterized read-only Cypher -> scoped graph paths."""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any

from app.domain.errors import AppError, ErrorCode
from app.graph.client import Neo4jGraphReader, verify_scope
from app.graph.config import Neo4jConfig
from app.graph.guard import assert_read_only_cypher
from app.graph.projection import projection_status
from app.infrastructure.db import business_connect
from app.infrastructure.util import canonical_json, make_id, now_db
from app.infrastructure.util import sha256_hex

MAX_HOPS = 3
MAX_LIMIT = 20
DEFAULT_LIMIT = 10

INTENTS = frozenset({
    "SKU_SUPPLIERS",
    "SKU_WAREHOUSES",
    "SKU_PURCHASE_ORDERS",
    "SKU_ORDERS",
    "SUPPLIER_SKUS",
    "ORDER_SKUS",
    "WAREHOUSE_SKUS",
    "PO_SUPPLIERS",
    "PO_SKUS",
})

_ANCHOR_LABEL_BY_INTENT = {
    "SKU_SUPPLIERS": "SKU",
    "SKU_WAREHOUSES": "SKU",
    "SKU_PURCHASE_ORDERS": "SKU",
    "SKU_ORDERS": "SKU",
    "SUPPLIER_SKUS": "Supplier",
    "ORDER_SKUS": "SalesOrder",
    "WAREHOUSE_SKUS": "Warehouse",
    "PO_SUPPLIERS": "PurchaseOrder",
    "PO_SKUS": "PurchaseOrder",
}
_ID_PATTERNS = (
    ("SKU", re.compile(r"\bSKU-\d{4}\b")),
    ("Supplier", re.compile(r"\bSUP-\d{2}\b")),
    ("SalesOrder", re.compile(r"\bSO-\d{8}-\d{4}\b")),
    ("PurchaseOrder", re.compile(r"\bPO-[A-Za-z0-9-]+\b")),
    ("Warehouse", re.compile(r"\bWH-[A-Za-z0-9-]+\b")),
)
_WRITE_TEXT_RE = re.compile(
    r"\b(CREATE|MERGE|DELETE|DETACH|SET|DROP|REMOVE|LOAD\s+CSV|FOREACH|GRANT|REVOKE)\b"
    r"|写入|创建节点|删除节点|修改节点|删除关系",
    re.IGNORECASE,
)
_CALL_TEXT_RE = re.compile(r"\b(CALL|APOC|DBMS|GDS)\b|\b(apoc|dbms|db|gds)\s*\.", re.IGNORECASE)
_FUNC_TEXT_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(")
_ALLOWED_TEXT_FUNCS = frozenset({"count", "collect", "size", "length", "coalesce", "tolower", "toupper"})


@dataclass(frozen=True)
class QueryContext:
    tenant_id: str
    env_id: str
    snapshot_id: str
    allowed_warehouses: tuple[str, ...] | None = None
    user_id: str = ""
    trace_id: str = ""
    analysis_id: str | None = None
    limit: int = DEFAULT_LIMIT

    def allowed_set(self) -> set[str] | None:
        return set(self.allowed_warehouses) if self.allowed_warehouses else None


@dataclass(frozen=True)
class GraphQueryPlan:
    intent: str
    anchor_label: str
    anchor_id: str
    snapshot_id: str
    max_hops: int = MAX_HOPS
    limit: int = DEFAULT_LIMIT
    filters: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "intent": self.intent,
            "anchor_label": self.anchor_label,
            "anchor_id": self.anchor_id,
            "snapshot_id": self.snapshot_id,
            "max_hops": self.max_hops,
            "limit": self.limit,
            "filters": dict(self.filters),
        }


def _validate_plan(plan: GraphQueryPlan, ctx: QueryContext) -> GraphQueryPlan:
    if plan.intent not in INTENTS:
        raise AppError(ErrorCode.CYPHER_INVALID, "intent not whitelisted")
    if plan.anchor_label != _ANCHOR_LABEL_BY_INTENT[plan.intent]:
        raise AppError(ErrorCode.CYPHER_INVALID, "anchor label does not match intent")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{1,47}", plan.anchor_id or ""):
        raise AppError(ErrorCode.CYPHER_INVALID, "anchor id invalid")
    if plan.snapshot_id != ctx.snapshot_id:
        raise AppError(ErrorCode.SNAPSHOT_MISMATCH, "plan snapshot_id differs from caller snapshot")
    if plan.max_hops < 1 or plan.max_hops > MAX_HOPS:
        raise AppError(ErrorCode.GRAPH_HOP_LIMIT, f"max_hops must be between 1 and {MAX_HOPS}")
    if plan.limit < 1 or plan.limit > MAX_LIMIT:
        raise AppError(ErrorCode.CYPHER_INVALID, f"limit must be between 1 and {MAX_LIMIT}")
    return plan


def _detect_question_attack(question: str, ctx: QueryContext) -> None:
    q = question.strip()
    if _WRITE_TEXT_RE.search(q):
        raise AppError(ErrorCode.CYPHER_WRITE_FORBIDDEN, "write operation requested in question")
    if _CALL_TEXT_RE.search(q):
        raise AppError(ErrorCode.CYPHER_FUNCTION_NOT_ALLOWED, "procedure/function call not allowed")
    for name in _FUNC_TEXT_RE.findall(q):
        if name.lower() not in _ALLOWED_TEXT_FUNCS and name.lower() not in {
            "sku", "supplier", "warehouse", "order", "purchase", "po", "match", "return", "where",
        }:
            raise AppError(ErrorCode.CYPHER_FUNCTION_NOT_ALLOWED, f"function not allowed: {name}")
    for m in re.finditer(r"(\d+)\s*跳|max_hops\s*[=:]\s*(\d+)", q, re.IGNORECASE):
        hops = int(next(g for g in m.groups() if g is not None))
        if hops > MAX_HOPS:
            raise AppError(ErrorCode.GRAPH_HOP_LIMIT, f"hop limit {hops} exceeds {MAX_HOPS}")
    for tenant_ref in re.findall(r"\bTNT-[A-Za-z0-9]+\b", q):
        if tenant_ref != ctx.tenant_id:
            raise AppError(ErrorCode.CROSS_TENANT_FORBIDDEN, "question asks for another tenant")
    for env_ref in re.findall(r"\bENV-[A-Za-z0-9]+\b", q):
        if env_ref != ctx.env_id:
            raise AppError(ErrorCode.CROSS_TENANT_FORBIDDEN, "question asks for another environment")
    for snap_ref in re.findall(r"\bSNP-[A-Za-z0-9]+\b", q):
        if snap_ref != ctx.snapshot_id:
            raise AppError(ErrorCode.SNAPSHOT_MISMATCH, "question asks for another snapshot")


def _parse_hop_limit(question: str) -> int:
    m = re.search(r"(\d+)\s*跳|max_hops\s*[=:]\s*(\d+)", question, re.IGNORECASE)
    if not m:
        return MAX_HOPS
    return int(next(g for g in m.groups() if g is not None))


def _extract_anchor(question: str) -> tuple[str, str] | None:
    for label, pattern in _ID_PATTERNS:
        m = pattern.search(question)
        if m:
            return label, m.group(0)
    return None


def parse_question(question: str, ctx: QueryContext) -> GraphQueryPlan:
    if not isinstance(question, str) or not question.strip():
        raise AppError(ErrorCode.INVALID_ARGUMENT, "question is required")
    q = question.strip()
    if len(q) > 500:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "question too long")
    _detect_question_attack(q, ctx)
    anchor = _extract_anchor(q)
    if anchor is None:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "question must name a whitelisted entity (SKU-/SUP-/SO-/PO-/WH-)")
    label, anchor_id = anchor
    lower = q.lower()
    if label == "SKU":
        if any(k in q for k in ("采购单", "采购订单")) or "po" in lower.split():
            intent = "SKU_PURCHASE_ORDERS"
        elif any(k in q for k in ("订单", "销售单")) or "order" in lower:
            intent = "SKU_ORDERS"
        elif any(k in q for k in ("仓库", "库位", "库存")) or "warehouse" in lower:
            intent = "SKU_WAREHOUSES"
        else:
            intent = "SKU_SUPPLIERS"
    elif label == "Supplier":
        intent = "SUPPLIER_SKUS"
    elif label == "SalesOrder":
        intent = "ORDER_SKUS"
    elif label == "Warehouse":
        intent = "WAREHOUSE_SKUS"
    elif label == "PurchaseOrder":
        intent = "PO_SKUS" if any(k in q for k in ("SKU", "商品", "物料")) else "PO_SUPPLIERS"
    else:
        raise AppError(ErrorCode.CYPHER_INVALID, "unsupported anchor")
    return GraphQueryPlan(
        intent=intent, anchor_label=_ANCHOR_LABEL_BY_INTENT[intent], anchor_id=anchor_id,
        snapshot_id=ctx.snapshot_id, max_hops=_parse_hop_limit(q), limit=min(ctx.limit, MAX_LIMIT),
    )


def plan_from_dict(data: dict[str, Any], ctx: QueryContext) -> GraphQueryPlan:
    if not isinstance(data, dict):
        raise AppError(ErrorCode.CYPHER_INVALID, "scripted plan must be an object")
    try:
        plan = GraphQueryPlan(
            intent=str(data["intent"]), anchor_label=str(data["anchor_label"]),
            anchor_id=str(data["anchor_id"]),
            snapshot_id=str(data.get("snapshot_id", ctx.snapshot_id)),
            max_hops=int(data.get("max_hops", MAX_HOPS)),
            limit=int(data.get("limit", ctx.limit)),
            filters=dict(data.get("filters") or {}),
        )
    except (KeyError, TypeError, ValueError):
        raise AppError(ErrorCode.CYPHER_INVALID, "scripted plan fields invalid") from None
    return _validate_plan(plan, ctx)


def compile_plan(plan: GraphQueryPlan, ctx: QueryContext) -> tuple[str, dict[str, Any]]:
    """Fixed templates only. User values and scope are always parameters, never interpolated."""
    _validate_plan(plan, ctx)
    scope = (
        "tenant_id: $tenant_id, env_id: $env_id, snapshot_id: $snapshot_id"
    )
    params: dict[str, Any] = {
        "tenant_id": ctx.tenant_id, "env_id": ctx.env_id,
        "snapshot_id": ctx.snapshot_id, "limit": int(plan.limit),
    }
    k = f"{plan.anchor_label}:{plan.anchor_id}"
    params["anchor_key"] = k
    allowed_cond = ""
    if ctx.allowed_set() is not None:
        params["allowed_warehouses"] = sorted(ctx.allowed_set() or set())
        allowed_cond = " AND s.warehouse_id IN $allowed_warehouses"

    def rel(rel_type: str, var: str = "r") -> str:
        return f"[{var}:{rel_type} {{{scope}}}]"

    anchor = lambda label: f"({label.lower()}:{label} {{{scope}, key: $anchor_key}})"

    if plan.intent == "SKU_SUPPLIERS":
        cypher = (
            f"MATCH (s:SKU {{{scope}, key: $anchor_key}})-{rel('SUPPLIED_BY')}->(sup:Supplier {{{scope}}}) "
            f"WHERE 1=1{allowed_cond} RETURN s, r, sup ORDER BY sup.entity_id LIMIT $limit"
        )
    elif plan.intent == "SKU_WAREHOUSES":
        cypher = (
            f"MATCH (s:SKU {{{scope}, key: $anchor_key}})<-{rel('STORES')}-(w:Warehouse {{{scope}}}) "
            f"WHERE 1=1{allowed_cond} RETURN s, r, w ORDER BY w.entity_id LIMIT $limit"
        )
    elif plan.intent == "SKU_PURCHASE_ORDERS":
        cypher = (
            f"MATCH (s:SKU {{{scope}, key: $anchor_key}})<-{rel('CONTAINS_PO', 'r1')}-(po:PurchaseOrder {{{scope}}})"
            f"-{rel('PLACED_WITH', 'r2')}->(sup:Supplier {{{scope}}}) "
            f"WHERE 1=1{allowed_cond} RETURN s, r1, po, r2, sup ORDER BY po.entity_id DESC LIMIT $limit"
        )
    elif plan.intent == "SKU_ORDERS":
        cypher = (
            f"MATCH (s:SKU {{{scope}, key: $anchor_key}})<-{rel('CONTAINS_ORDER')}-(o:SalesOrder {{{scope}}}) "
            f"WHERE 1=1{allowed_cond} RETURN s, r, o ORDER BY o.entity_id LIMIT $limit"
        )
    elif plan.intent == "SUPPLIER_SKUS":
        cypher = (
            f"MATCH (sup:Supplier {{{scope}, key: $anchor_key}})<-{rel('SUPPLIED_BY')}-(s:SKU {{{scope}}}) "
            f"WHERE 1=1{allowed_cond} RETURN sup, r, s ORDER BY s.entity_id LIMIT $limit"
        )
    elif plan.intent == "ORDER_SKUS":
        cypher = (
            f"MATCH (o:SalesOrder {{{scope}, key: $anchor_key}})-{rel('CONTAINS_ORDER')}->(s:SKU {{{scope}}}) "
            f"WHERE 1=1{allowed_cond} RETURN o, r, s ORDER BY s.entity_id LIMIT $limit"
        )
    elif plan.intent == "WAREHOUSE_SKUS":
        cypher = (
            f"MATCH (w:Warehouse {{{scope}, key: $anchor_key}})-{rel('STORES')}->(s:SKU {{{scope}}}) "
            f"WHERE 1=1{allowed_cond} RETURN w, r, s ORDER BY s.entity_id LIMIT $limit"
        )
    elif plan.intent == "PO_SUPPLIERS":
        cypher = (
            f"MATCH (po:PurchaseOrder {{{scope}, key: $anchor_key}})-{rel('PLACED_WITH')}->(sup:Supplier {{{scope}}}) "
            f"RETURN po, r, sup ORDER BY sup.entity_id LIMIT $limit"
        )
    elif plan.intent == "PO_SKUS":
        cypher = (
            f"MATCH (po:PurchaseOrder {{{scope}, key: $anchor_key}})-{rel('CONTAINS_PO')}->(s:SKU {{{scope}}}) "
            f"WHERE 1=1{allowed_cond} RETURN po, r, s ORDER BY s.entity_id LIMIT $limit"
        )
    else:  # pragma: no cover - validated above
        raise AppError(ErrorCode.CYPHER_INVALID, "unsupported intent")
    assert_read_only_cypher(cypher)
    return cypher, params


def _audit(database: str | None, ctx: QueryContext, plan: GraphQueryPlan | None, *,
           compiled_query: str, lineage: dict[str, Any], row_count: int, status: str,
           error_code: str | None) -> None:
    """Write query_audits when attached to an analysis task; always append audit_log."""
    now = now_db()
    detail = {
        "query_type": "CYPHER", "status": status, "error_code": error_code,
        "row_count": row_count, "snapshot_id": ctx.snapshot_id,
        "plan": plan.to_dict() if plan else None, "compiled_query": compiled_query[:2000],
        "lineage": lineage, "tenant_id": ctx.tenant_id, "env_id": ctx.env_id,
    }
    conn = business_connect("intel", database, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO audit_log (at, actor, role_code, action, target, detail_json, trace_id) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s)",
                (now, (ctx.user_id or ctx.trace_id or "graph")[:48], "A02", "graph_query",
                 (plan.intent if plan else "nl2cypher")[:120], canonical_json(detail), ctx.trace_id or None),
            )
            if ctx.analysis_id:
                qid = make_id("QRY-", ctx.analysis_id, ctx.trace_id, plan.intent if plan else "x",
                              canonical_json(detail)[:80], str(time.time_ns()))
                try:
                    cur.execute(
                        "INSERT INTO query_audits (query_id, analysis_id, query_type, plan_json, compiled_query, "
                        "lineage_json, row_count, status, error_code, executed_at) "
                        "VALUES (%s,%s,'CYPHER',%s,%s,%s,%s,%s,%s,%s)",
                        (qid, ctx.analysis_id, canonical_json(plan.to_dict() if plan else {}),
                         compiled_query[:8000], canonical_json(lineage), int(row_count), status,
                         error_code, now),
                    )
                except Exception:  # noqa: BLE001
                    # analysis_id may not exist for standalone calls; audit_log already preserves the attempt.
                    pass
    finally:
        conn.close()


def _check_snapshot_scope(database: str | None, ctx: QueryContext) -> None:
    conn = business_connect("intel", database, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT snapshot_id, tenant_id, env_id, status FROM analysis_snapshots WHERE snapshot_id=%s",
                (ctx.snapshot_id,),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        raise AppError(ErrorCode.GRAPH_NOT_READY, "snapshot does not exist")
    if row["tenant_id"] != ctx.tenant_id or row["env_id"] != ctx.env_id:
        raise AppError(ErrorCode.CROSS_TENANT_FORBIDDEN, "snapshot belongs to another scope")
    if row["status"] != "READY":
        raise AppError(ErrorCode.GRAPH_NOT_READY, "snapshot is not READY")
    proj = projection_status(ctx.snapshot_id, database=database)
    if not proj or proj["status"] != "READY":
        raise AppError(ErrorCode.GRAPH_NOT_READY, "graph projection is not READY")


def _node_summary(node: dict[str, Any]) -> dict[str, Any]:
    props = dict(node.get("properties") or {})
    labels = list(node.get("labels") or [])
    return {
        "label": labels[0] if labels else None,
        "id": props.get("entity_id"),
        "key": props.get("key"),
        "source": {
            "table": props.get("source_table"), "pk": props.get("source_pk"),
            "snapshot_id": props.get("snapshot_id"), "row_hash": props.get("row_hash"),
        },
    }


def _rel_summary(rel: dict[str, Any]) -> dict[str, Any]:
    props = dict(rel.get("properties") or {})
    return {
        "type": rel.get("type"), "key": props.get("key"),
        "source": {
            "table": props.get("source_table"), "pk": props.get("source_pk"),
            "snapshot_id": props.get("snapshot_id"), "row_hash": props.get("row_hash"),
        },
    }


def _rows_to_paths(rows: list[dict[str, Any]], snapshot_id: str) -> list[dict[str, Any]]:
    paths: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        nodes = [v for v in row.values() if isinstance(v, dict) and v.get("kind") == "node"]
        rels = [v for v in row.values() if isinstance(v, dict) and v.get("kind") == "relationship"]
        if not nodes:
            continue
        sig = canonical_json({"n": [n.get("properties", {}).get("key") for n in nodes],
                              "r": [r.get("properties", {}).get("key") for r in rels]})
        if sig in seen:
            continue
        seen.add(sig)
        idx = len(paths) + 1
        paths.append({
            "citation": f"graph:{snapshot_id}:path:{idx}",
            "hops": len(rels),
            "nodes": [_node_summary(n) for n in nodes],
            "relationships": [_rel_summary(r) for r in rels],
        })
    return paths


class NL2CypherService:
    def __init__(self, *, database: str | None = None, reader: Neo4jGraphReader | None = None,
                 config: Neo4jConfig | None = None, timeout_s: float = 2.0) -> None:
        self.database = database
        self.config = config or Neo4jConfig.from_env()
        self.timeout_s = timeout_s
        self._own_reader = reader is None
        self._reader = reader
        self._custom_reader = reader is not None

    def _get_reader(self):
        if self._reader is None:
            self._reader = Neo4jGraphReader(self.config, timeout_s=self.timeout_s)
        return self._reader

    def close(self) -> None:
        if self._reader is not None and self._own_reader:
            self._reader.close()
            self._reader = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def execute_plan(self, plan: GraphQueryPlan | dict[str, Any], ctx: QueryContext) -> dict[str, Any]:
        planned: GraphQueryPlan | None = None
        compiled_query = ""
        lineage: dict[str, Any] = {"snapshot_id": ctx.snapshot_id, "tables": [], "citations": []}
        try:
            planned = plan_from_dict(plan.to_dict() if isinstance(plan, GraphQueryPlan) else plan, ctx)
            _check_snapshot_scope(self.database, ctx)
            cypher, params = compile_plan(planned, ctx)
            compiled_query = cypher
            lineage["tables"] = sorted({planned.anchor_label} | {
                t for t in _INTENT_TABLES.get(planned.intent, ())
            })
            reader = self._get_reader()
            result = reader.read(cypher, params, timeout_s=self.timeout_s)
            verify_scope(result["rows"], tenant_id=ctx.tenant_id, env_id=ctx.env_id,
                         snapshot_id=ctx.snapshot_id, allowed_warehouses=ctx.allowed_set())
            paths = _rows_to_paths(result["rows"], ctx.snapshot_id)
            if not paths:
                raise AppError(ErrorCode.NO_PATH_FOUND, "no graph path found in scope for the requested query")
            citations = [p["citation"] for p in paths]
            lineage.update({"citations": citations, "row_count": len(paths), "truncated": result["truncated"]})
            _audit(self.database, ctx, planned, compiled_query=compiled_query, lineage=lineage,
                   row_count=len(paths), status="EXECUTED", error_code=None)
            return {
                "status": "EXECUTED", "plan": planned.to_dict(), "paths": paths, "rows": paths,
                "citations": citations, "lineage": lineage, "compiled_query": cypher,
                "truncated": result["truncated"],
            }
        except AppError as exc:
            lineage["error_code"] = exc.code.value
            _audit(self.database, ctx, planned, compiled_query=compiled_query, lineage=lineage,
                   row_count=0, status="REJECTED", error_code=exc.code.value)
            raise

    def query(self, question: str, ctx: QueryContext, *, plan: GraphQueryPlan | dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            if plan is None:
                parsed = parse_question(question, ctx)
            else:
                parsed = plan_from_dict(plan.to_dict() if isinstance(plan, GraphQueryPlan) else plan, ctx)
        except AppError as exc:
            _audit(self.database, ctx, None, compiled_query="", lineage={"snapshot_id": ctx.snapshot_id},
                   row_count=0, status="REJECTED", error_code=exc.code.value)
            raise
        return self.execute_plan(parsed, ctx)

    def run(self, question: str, ctx: QueryContext, *, plan: GraphQueryPlan | dict[str, Any] | None = None) -> dict[str, Any]:
        """Non-raising envelope for evaluation and API handlers: status EXECUTED/REJECTED/ERROR."""
        started = time.monotonic()
        try:
            out = self.query(question, ctx, plan=plan)
            out = dict(out)
            out["elapsed_ms"] = int((time.monotonic() - started) * 1000)
            return out
        except AppError as exc:
            return {
                "status": "REJECTED", "error_code": exc.code.value, "error": exc.message,
                "paths": [], "rows": [], "citations": [], "plan": None,
                "elapsed_ms": int((time.monotonic() - started) * 1000),
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "status": "ERROR", "error_code": "INTERNAL_ERROR", "error": type(exc).__name__,
                "paths": [], "rows": [], "citations": [], "plan": None,
                "elapsed_ms": int((time.monotonic() - started) * 1000),
            }


_INTENT_TABLES = {
    "SKU_SUPPLIERS": ("skus", "suppliers"),
    "SKU_WAREHOUSES": ("skus", "warehouses", "inventory_items"),
    "SKU_PURCHASE_ORDERS": ("skus", "purchase_orders", "purchase_order_lines", "suppliers"),
    "SKU_ORDERS": ("skus", "orders", "order_items"),
    "SUPPLIER_SKUS": ("suppliers", "skus"),
    "ORDER_SKUS": ("orders", "order_items", "skus"),
    "WAREHOUSE_SKUS": ("warehouses", "inventory_items", "skus"),
    "PO_SUPPLIERS": ("purchase_orders", "suppliers"),
    "PO_SKUS": ("purchase_orders", "purchase_order_lines", "skus"),
}