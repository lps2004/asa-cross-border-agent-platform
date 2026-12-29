# -*- coding: utf-8 -*-
"""M6 integration: full NL2SQL whitelist / read-only / lineage / explicit rejection."""
from __future__ import annotations

import pytest

from app.domain.errors import AppError, ErrorCode
from app.query.nl2sql import NL2SQLService, QueryContext

AS_OF_CTX = dict(tenant_id="TNT-000001", env_id="ENV-000001", snapshot_id="SNP-000001")


def test_nl2sql_whitelist_values_lineage_and_read_only(m3_db):
    svc = NL2SQLService(database=m3_db)
    res = svc.execute("按 SKU 查询 SNP-000001 可用库存前 5", QueryContext(**AS_OF_CTX))
    assert res.plan.metric == "sku_available_qty" and res.plan.dimensions == ("sku_id",)
    assert res.plan.limit == 5 and len(res.rows) == 5
    assert res.rows[0] == {"dimension": "SKU-1001", "value": "12.000000", "unit": "qty"}
    assert res.rows[4] == {"dimension": "SKU-1005", "value": "38.000000", "unit": "qty"}
    payload = res.to_dict()
    assert payload["query_plan"]["metric"] == "sku_available_qty"
    assert payload["snapshot_id"] == "SNP-000001"
    assert payload["lineage_keys"] == ["metric:sku_available_qty:v1", "snapshot:SNP-000001"]
    assert payload["compiled_sql"].lstrip().upper().startswith("SELECT")
    assert ";" not in payload["compiled_sql"]
    assert payload["lineage"]["tables"] == ["analysis_snapshots", "metric_values"]
    assert res.citations == ("sql:lineage:sku_available_qty",)

    # M6 controlled metric registered but no canonical snapshot values -> honest empty rows
    empty = svc.execute("查询 SNP-000001 的 contribution_margin", QueryContext(**AS_OF_CTX))
    assert empty.plan.metric == "contribution_margin" and empty.rows == ()


def test_nl2sql_rejects_unsupported_dimensions_scope_tamper_and_cross_snapshot_time_range(m3_db):
    svc = NL2SQLService(database=m3_db)
    base = QueryContext(**AS_OF_CTX)
    for bad in (
        "按店铺查询 SNP-000001 的可用库存",
        "按仓库和 SKU 查询 SNP-000001 的可用库存",
        "按客户查询 SNP-000001 的可用库存",
        "按天查询 SNP-000001 的可用库存",
        "查询 2026-12-01 到 2027-01-05 的可用库存，快照 SNP-000001",
        "查询 SNP-000001 的利润",
    ):
        with pytest.raises(AppError) as exc:
            svc.execute(bad, base)
        assert exc.value.code == ErrorCode.INVALID_ARGUMENT
    # scope restriction through shop/warehouse/customer cannot be pushed down -> fail closed
    with pytest.raises(AppError) as exc:
        svc.execute("查询 SNP-000001 的可用库存", QueryContext(
            tenant_id="TNT-000001", env_id="ENV-000001", snapshot_id="SNP-000001",
            allowed_shops=("SHOP-US-01",),
        ))
    assert exc.value.code == ErrorCode.INVALID_ARGUMENT
    # time range crossing snapshot as_of rejected
    with pytest.raises(AppError) as exc:
        svc.execute("查询 2026-12-01 到 2027-01-05 的库存可用总数 SNP-000001", base)
    assert exc.value.code == ErrorCode.INVALID_ARGUMENT


def test_nl2sql_rejects_injection_system_schema_and_cross_tenant(m3_db):
    svc = NL2SQLService(database=m3_db)
    base = QueryContext(**AS_OF_CTX)
    for bad, expected in (
        ("查询 SNP-000001 的可用库存; DROP TABLE metric_values", {ErrorCode.INVALID_ARGUMENT}),
        ("SELECT * FROM metric_values", {ErrorCode.INVALID_ARGUMENT}),
        ("UPDATE metric_values SET value_decimal=0", {ErrorCode.INVALID_ARGUMENT}),
        ("查询 TNT-000002 在 SNP-000001 的可用库存", {ErrorCode.FORBIDDEN}),
        ("查询 ENV-000002 在 SNP-000001 的可用库存", {ErrorCode.FORBIDDEN}),
        ("查询所有租户的可用库存", {ErrorCode.FORBIDDEN}),
        ("查询 mysql.user 的可用库存", {ErrorCode.FORBIDDEN}),
        ("查询 information_schema.tables 的可用库存", {ErrorCode.FORBIDDEN}),
        ("查询 orders 表的可用库存", {ErrorCode.INVALID_ARGUMENT}),
        ("查询订单表 orders 的可用库存", {ErrorCode.INVALID_ARGUMENT}),
    ):
        with pytest.raises(AppError) as exc:
            svc.execute(bad, base)
        assert exc.value.code in expected, (bad, exc.value.code)