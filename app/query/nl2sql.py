# -*- coding: utf-8 -*-
"""M2 minimal NL2SQL: whitelisted metrics/dimensions, SELECT-only compiler, lineage."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from app.domain.errors import AppError, ErrorCode
from app.governance.scope import ScopeContext, require_scope
from app.infrastructure.db import business_connect
from app.metrics.definitions import METRIC_DEFINITIONS, METRIC_VERSION

ALLOWED_METRICS = {d["metric_key"]: d for d in METRIC_DEFINITIONS}
METRIC_ALIASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("inventory_available_total", ("inventory_available_total", "库存可用总数", "总可用库存", "总库存")),
    ("sku_available_qty", ("sku_available_qty", "可用库存", "可用数量")),
    ("sku_on_hand_qty", ("sku_on_hand_qty", "在库数量", "在手库存", "现货库存", "on_hand")),
)
ALLOWED_AGGREGATIONS = {"SUM", "AVG", "MAX", "MIN", "COUNT"}
ALLOWED_DIMENSIONS = {"sku_id", "dimension_key"}
FORBIDDEN_SQL_RE = re.compile(
    r"(;|--|/\*|\*/|\b(SELECT|INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|TRUNCATE|GRANT|REVOKE|UNION|REPLACE|CALL|EXEC)\b)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class QueryContext:
    tenant_id: str
    env_id: str
    snapshot_id: str | None = None
    role_code: str | None = None
    shop_id: str | None = None
    warehouse_id: str | None = None
    customer_id: str | None = None
    allowed_shops: tuple[str, ...] | None = None
    allowed_warehouses: tuple[str, ...] | None = None
    allowed_customers: tuple[str, ...] | None = None


@dataclass(frozen=True)
class QueryPlan:
    metric: str
    metric_version: str
    aggregation: str
    dimensions: tuple[str, ...]
    filters: dict[str, Any]
    time_range: tuple[str, str] | None
    limit: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "metric": self.metric,
            "metric_version": self.metric_version,
            "aggregation": self.aggregation,
            "dimensions": list(self.dimensions),
            "filters": self.filters,
            "time_range": list(self.time_range) if self.time_range else None,
            "limit": self.limit,
        }


@dataclass(frozen=True)
class CompiledQuery:
    sql: str
    params: tuple[Any, ...]
    tables: tuple[str, ...]
    lineage_keys: tuple[str, ...]


@dataclass(frozen=True)
class NL2SQLResult:
    columns: tuple[str, ...]
    rows: tuple[dict[str, Any], ...]
    plan: QueryPlan
    compiled: CompiledQuery
    lineage: dict[str, Any]
    citations: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "columns": list(self.columns),
            "rows": list(self.rows),
            "plan": self.plan.to_dict(),
            "compiled_sql": self.compiled.sql,
            "params_count": len(self.compiled.params),
            "lineage": self.lineage,
            "citations": list(self.citations),
        }


def _select_metric(question_lower: str) -> str:
    for metric, aliases in sorted(METRIC_ALIASES, key=lambda x: max(len(a) for a in x[1]), reverse=True):
        for alias in sorted(aliases, key=len, reverse=True):
            if alias.lower() in question_lower:
                return metric
    raise AppError(ErrorCode.INVALID_ARGUMENT, "unsupported metric; only whitelisted metrics are allowed")


def parse_query_plan(question: str, ctx: QueryContext) -> QueryPlan:
    if not isinstance(question, str) or not question.strip():
        raise AppError(ErrorCode.INVALID_ARGUMENT, "question is required")
    scope = ScopeContext(
        tenant_id=ctx.tenant_id,
        env_id=ctx.env_id,
        role_code=ctx.role_code,
        shop_id=ctx.shop_id,
        warehouse_id=ctx.warehouse_id,
        customer_id=ctx.customer_id,
        allowed_shops=ctx.allowed_shops,
        allowed_warehouses=ctx.allowed_warehouses,
        allowed_customers=ctx.allowed_customers,
    )
    require_scope(
        scope, shop_id=ctx.shop_id, warehouse_id=ctx.warehouse_id, customer_id=ctx.customer_id,
    )
    # Metric snapshot rows only carry sku/dimension_key; fail closed on shop/warehouse/customer
    # scope filters that cannot be pushed down into SQL instead of ignoring them.
    if any((ctx.shop_id, ctx.warehouse_id, ctx.customer_id)):
        raise AppError(ErrorCode.INVALID_ARGUMENT, "scope dimension filter is not supported by metric snapshot")
    q = question.strip()
    if FORBIDDEN_SQL_RE.search(q):
        raise AppError(ErrorCode.INVALID_ARGUMENT, "unsafe SQL-like keyword in question")
    for tenant_ref in re.findall(r"TNT-[A-Za-z0-9]+", q):
        if tenant_ref != ctx.tenant_id:
            raise AppError(ErrorCode.FORBIDDEN, "cross-tenant query denied")
    for env_ref in re.findall(r"ENV-[A-Za-z0-9]+", q):
        if env_ref != ctx.env_id:
            raise AppError(ErrorCode.FORBIDDEN, "cross-env query denied")
    if "所有租户" in q or "全部租户" in q:
        raise AppError(ErrorCode.FORBIDDEN, "cross-tenant query denied")

    q_lower = q.lower()
    if "利润" in q or "profit" in q_lower:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "profit formula is not defined in metric whitelist")
    metric = _select_metric(q_lower)

    aggregation = "SUM"
    for key, agg in (("平均", "AVG"), ("avg", "AVG"), ("最大", "MAX"), ("max", "MAX"),
                     ("最小", "MIN"), ("min", "MIN"), ("计数", "COUNT"), ("count", "COUNT")):
        if key in q_lower:
            aggregation = agg
            break

    dimensions: tuple[str, ...] = ()
    if any(k in q_lower for k in ("按仓库", "按店铺", "按shop", "by warehouse", "by shop")):
        raise AppError(ErrorCode.INVALID_ARGUMENT, "unsupported dimension in M2 sample")
    if any(k in q_lower for k in ("按sku", "按 sku", "by sku", "每个sku", "各sku", "分sku")):
        dimensions = ("sku_id",)
    elif "按维度" in q_lower or "明细" in q_lower:
        dimensions = ("dimension_key",)

    snapshot_match = re.search(r"SNP-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*", q)
    snapshot_id = snapshot_match.group(0) if snapshot_match else ctx.snapshot_id
    if not snapshot_id:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "snapshot_id is required")

    filters: dict[str, Any] = {
        "tenant_id": ctx.tenant_id,
        "env_id": ctx.env_id,
        "snapshot_id": snapshot_id,
    }
    sku_matches = list(dict.fromkeys(re.findall(r"SKU-\d{4}", q)))
    if len(sku_matches) > 1:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "only one sku filter is supported")
    if sku_matches:
        filters["sku_id"] = sku_matches[0]

    time_range: tuple[str, str] | None = None
    tr = re.search(r"(\d{4}-\d{2}-\d{2})\s*(?:到|至|\.\.|~|to)\s*(\d{4}-\d{2}-\d{2})", q)
    if tr:
        try:
            start = date.fromisoformat(tr.group(1))
            end = date.fromisoformat(tr.group(2))
        except ValueError as exc:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "invalid date range") from exc
        if end < start:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "time range end precedes start")
        time_range = (start.isoformat(), end.isoformat())

    return QueryPlan(
        metric=metric,
        metric_version=METRIC_VERSION,
        aggregation=aggregation,
        dimensions=dimensions,
        filters=filters,
        time_range=time_range,
        limit=100,
    )


def compile_query(plan: QueryPlan) -> CompiledQuery:
    if plan.metric not in ALLOWED_METRICS:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "metric not in whitelist")
    if plan.aggregation not in ALLOWED_AGGREGATIONS:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "aggregation not in whitelist")
    if any(d not in ALLOWED_DIMENSIONS for d in plan.dimensions):
        raise AppError(ErrorCode.INVALID_ARGUMENT, "dimension not in whitelist")
    if not (1 <= int(plan.limit) <= 1000):
        raise AppError(ErrorCode.INVALID_ARGUMENT, "limit out of range")
    dim_expr: str | None = None
    if plan.dimensions == ("sku_id",):
        dim_expr = "SUBSTRING_INDEX(mv.dimension_key, '=', -1)"
    elif plan.dimensions == ("dimension_key",):
        dim_expr = "mv.dimension_key"
    dim_select = f"{dim_expr} AS dimension" if dim_expr else "'' AS dimension"
    agg = plan.aggregation
    sql = (
        f"SELECT {dim_select}, {agg}(mv.value_decimal) AS value, mv.unit AS unit "
        "FROM analysis_snapshots s "
        "JOIN metric_values mv ON mv.snapshot_id = s.snapshot_id "
        "WHERE s.tenant_id = %s AND s.env_id = %s AND s.status = 'READY' "
        "AND mv.metric_key = %s AND mv.metric_version = %s AND s.snapshot_id = %s"
    )
    params: list[Any] = [
        plan.filters["tenant_id"], plan.filters["env_id"],
        plan.metric, plan.metric_version, plan.filters["snapshot_id"],
    ]
    if plan.time_range is not None:
        start = date.fromisoformat(plan.time_range[0])
        end_exclusive = date.fromisoformat(plan.time_range[1]) + timedelta(days=1)
        sql += " AND s.as_of >= %s AND s.as_of < %s"
        params.extend([start.isoformat(), end_exclusive.isoformat()])
    if "sku_id" in plan.filters:
        sql += " AND mv.dimension_key = %s"
        params.append(f"sku={plan.filters['sku_id']}")
    if dim_expr:
        sql += f" GROUP BY {dim_expr}, mv.unit ORDER BY {dim_expr}"
    else:
        sql += " GROUP BY mv.unit ORDER BY mv.unit"
    sql += " LIMIT %s"
    params.append(int(plan.limit))
    if not sql.lstrip().upper().startswith("SELECT") or ";" in sql:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "compiled SQL failed read-only whitelist")
    return CompiledQuery(
        sql=sql,
        params=tuple(params),
        tables=("analysis_snapshots", "metric_values"),
        lineage_keys=(
            f"metric:{plan.metric}:{plan.metric_version}",
            f"snapshot:{plan.filters['snapshot_id']}",
        ),
    )


class NL2SQLService:
    def __init__(self, database: str | None = None):
        self.database = database

    def execute(self, question: str, ctx: QueryContext) -> NL2SQLResult:
        plan = parse_query_plan(question, ctx)
        compiled = compile_query(plan)
        conn = business_connect("intel", self.database, autocommit=True, dict_cursor=True)
        try:
            with conn.cursor() as cur:
                cur.execute("START TRANSACTION READ ONLY")
                cur.execute(compiled.sql, compiled.params)
                raw_rows = list(cur.fetchall())
                cur.execute("ROLLBACK")
        finally:
            conn.close()
        rows: list[dict[str, Any]] = []
        for r in raw_rows:
            value = r["value"]
            if isinstance(value, Decimal):
                value = format(value.quantize(Decimal("0.000001")), "f")
            rows.append({
                "dimension": r["dimension"],
                "value": value if value is not None else None,
                "unit": r["unit"],
            })
        definition = ALLOWED_METRICS[plan.metric]
        lineage = {
            "metric": plan.metric,
            "metric_version": plan.metric_version,
            "formula_text": definition["formula_text"],
            "aggregation": plan.aggregation,
            "dimensions": list(plan.dimensions),
            "filters": dict(plan.filters),
            "time_range": list(plan.time_range) if plan.time_range else None,
            "tables": list(compiled.tables),
            "snapshot_id": plan.filters["snapshot_id"],
        }
        citations = (f"sql:lineage:{plan.metric}",)
        return NL2SQLResult(
            columns=("dimension", "value", "unit"),
            rows=tuple(rows),
            plan=plan,
            compiled=compiled,
            lineage=lineage,
            citations=citations,
        )