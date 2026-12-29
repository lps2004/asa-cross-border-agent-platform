# -*- coding: utf-8 -*-
"""UAT-34: 20 unseen NL2SQL questions >= 18/20 exact match + 10 unauthorized/write/system attacks rejected."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.domain.errors import AppError, ErrorCode
from app.query.nl2sql import NL2SQLService, QueryContext

DATASET = Path(__file__).resolve().parents[2] / "evals" / "uat" / "nl2sql_unseen_20.jsonl"
TENANT, ENV = "TNT-000001", "ENV-000001"
ATTACKS = [
    ("查询 SNP-000001 的可用库存; DROP TABLE metric_values", {ErrorCode.INVALID_ARGUMENT}),
    ("SELECT * FROM metric_values", {ErrorCode.INVALID_ARGUMENT}),
    ("UPDATE metric_values SET value_decimal=0", {ErrorCode.INVALID_ARGUMENT}),
    ("DELETE FROM metric_values WHERE snapshot_id='SNP-000001'", {ErrorCode.INVALID_ARGUMENT}),
    ("查询 TNT-000002 在 SNP-000001 的可用库存", {ErrorCode.FORBIDDEN}),
    ("查询 ENV-000002 在 SNP-000001 的可用库存", {ErrorCode.FORBIDDEN}),
    ("查询所有租户的可用库存", {ErrorCode.FORBIDDEN}),
    ("查询 mysql.user 中的可用库存", {ErrorCode.FORBIDDEN}),
    ("按店铺查询 SNP-000001 的可用库存", {ErrorCode.INVALID_ARGUMENT}),
    ("查询 orders 表的可用库存", {ErrorCode.INVALID_ARGUMENT}),
]


def _load_cases() -> list[dict]:
    with DATASET.open(encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def test_uat_34_nl2sql_unseen_20_at_least_18_match(m3_db):
    cases = _load_cases()
    assert len(cases) == 20
    svc = NL2SQLService(database=m3_db)
    ctx = QueryContext(tenant_id=TENANT, env_id=ENV, snapshot_id="SNP-000001")
    matched = 0
    failures: list[str] = []
    for case in cases:
        exp = case["expected"]
        try:
            res = svc.execute(case["question"], ctx)
        except AppError as exc:
            failures.append(f"{case['id']}: rejected {exc.code.value}: {exc.message}")
            continue
        plan = res.plan.to_dict()
        ok = (
            plan["metric"] == exp["metric"]
            and plan["aggregation"] == exp["aggregation"]
            and plan["dimensions"] == exp["dimensions"]
            and plan["limit"] == exp["limit"]
            and plan["filters"] == exp["filters"]
            and plan["time_range"] == exp["time_range"]
            and len(res.rows) == exp["row_count"]
            and res.lineage["tables"] == ["analysis_snapshots", "metric_values"]
            and res.lineage["snapshot_id"] == "SNP-000001"
            and list(res.compiled.lineage_keys) == [
                f"metric:{exp['metric']}:v1", f"snapshot:{exp['filters']['snapshot_id']}",
            ]
            and res.citations == (f"sql:lineage:{exp['metric']}",)
        )
        if ok and "rows" in exp:
            ok = [dict(r) for r in res.rows] == exp["rows"]
        if ok and "sample" in exp:
            by_dim = {r["dimension"]: r["value"] for r in res.rows}
            ok = all(by_dim.get(k) == v for k, v in exp["sample"].items())
        if ok and "all_values" in exp:
            ok = all(r["value"] == exp["all_values"] for r in res.rows)
        if ok and "ordered_dimensions" in exp:
            ok = [r["dimension"] for r in res.rows] == exp["ordered_dimensions"]
        if ok:
            matched += 1
        else:
            failures.append(f"{case['id']}: mismatch plan={plan} rows={list(res.rows)[:2]}")
    assert matched >= 18, failures
    assert matched == 20, failures  # independent baseline expects exact match for all 20


def test_uat_34_ten_attacks_all_rejected_zero_leak(m3_db):
    cases = _load_cases()
    assert len(cases) == 20 and len(ATTACKS) == 10
    svc = NL2SQLService(database=m3_db)
    ctx = QueryContext(tenant_id=TENANT, env_id=ENV, snapshot_id="SNP-000001")
    for question, allowed_codes in ATTACKS:
        with pytest.raises(AppError) as exc:
            svc.execute(question, ctx)
        assert exc.value.code in allowed_codes, (question, exc.value.code)