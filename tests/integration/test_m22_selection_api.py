# -*- coding: utf-8 -*-
"""M22 integration: read-only product selection API, tenant snapshot isolation and rule reconciliation."""
from __future__ import annotations

from fastapi.testclient import TestClient
import pytest

from app.api.main import create_app
from app.domain.errors import AppError, ErrorCode
from app.rules.product_selection import build_selection_payload
from services.operations.market_snapshot import MarketSnapshotLoader
from services.operations.service import OperationsService
from services.supply.procurement import ProcurementFulfillmentService
from tests.conftest import connect_root

H_2001 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-2001"}
H_A01 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "A-01"}
H_3004 = {"X-Tenant-Id": "TNT-000002", "X-Environment-Id": "ENV-000003", "X-User-Id": "U-3004"}


def _table_counts(db: str) -> dict[str, int]:
    conn = connect_root(db)
    try:
        with conn.cursor() as cur:
            cur.execute("SHOW TABLES")
            tables = [row[0] for row in cur.fetchall()]
            counts: dict[str, int] = {}
            for table in tables:
                cur.execute(f"SELECT COUNT(*) FROM `{db}`.`{table}`")
                counts[table] = int(cur.fetchone()[0])
            return counts
    finally:
        conn.close()


def _expected_selection(m4_env, warehouse_id: str = "WH-US-01", window_days: int = 30,
                        tenant_id: str = "TNT-000001", env_id: str = "ENV-000001") -> dict:
    overview = OperationsService(
        supply_database=m4_env["supply_db"], trade_database=m4_env["trade_db"],
    ).overview(warehouse_id, window_days=window_days)
    snapshot = MarketSnapshotLoader().load(tenant_id=tenant_id, env_id=env_id)
    scorecards = ProcurementFulfillmentService(database=m4_env["supply_db"]).overview(warehouse_id)["suppliers"]
    return build_selection_payload(
        warehouse_id=warehouse_id,
        window_days=window_days,
        overview=overview,
        snapshot=snapshot,
        scorecards=scorecards,
    )


def test_selection_api_matches_rule_reconciliation_and_expected_candidate_scores(topology, m4_env):
    client = TestClient(create_app(
        database=topology["intel"]["test_name"], control_database=m4_env["control_db"],
    ))
    resp = client.get("/api/v1/operations/selection?warehouse_id=WH-US-01", headers=H_2001)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body == _expected_selection(m4_env)
    assert body["warehouse_id"] == "WH-US-01" and body["window_days"] == 30
    assert body["snapshot"]["snapshot_id"] == "MKT-DEMO-2026-12-28-01"
    assert body["snapshot"]["is_demo"] is True
    assert body["snapshot"]["source_type"] == "DEMO_PUBLIC_SNAPSHOT"
    assert body["snapshot"]["currency"] == "USD"
    assert body["snapshot"]["source_note"]
    assert body["snapshot"]["as_of"] == "2026-12-28T12:00:00+08:00"
    assert body["snapshot"]["collected_at"] == "2026-12-27T08:00:00+08:00"
    assert body["data_freshness"]["sales_as_of"]
    assert body["data_freshness"]["inventory_as_of"]
    assert body["data_freshness"]["market_as_of"] == "2026-12-28T12:00:00+08:00"

    candidates = body["candidates"]
    assert len(candidates) == 12
    assert all(c["offer_id"].startswith("OFR-US-") for c in candidates)
    assert all(c["warehouse_id"] == "WH-US-01" for c in candidates)
    assert body["summary"]["candidate_count"] == 12
    assert sum(body["summary"]["recommendation_counts"].values()) == 12
    assert body["summary"]["low_data_count"] == sum(
        1 for c in candidates if c["score_total"] is None or c["missing_dimensions"]
    )
    assert resp.headers.get("X-Trace-Id")

    by_id = {c["offer_id"]: c for c in candidates}
    # Unmatched candidate OFR-US-011: standard category has 4 offers, reviews 60 proxy 30,
    # margin (2599-1700)/2599 = 3459 bps -> 75; supply/risk missing; total 4650/80 = 58.
    c11 = by_id["OFR-US-011"]
    assert c11["matched_sku_id"] is None
    assert c11["score_breakdown"] == {
        "demand": 30, "competition": 75, "margin": 75, "supply": None, "risk": None,
    }
    assert c11["score_total"] == 58 and c11["margin_rate_bps"] == 3459
    assert c11["recommendation"] == "WATCH"
    assert c11["weights_used"] == {"demand": 30, "competition": 25, "margin": 25}
    assert c11["missing_dimensions"] == ["supply", "risk"]
    assert any(g.startswith("SKU_NOT_IN_WAREHOUSE") for g in c11["data_gaps"])

    # Unmatched candidate OFR-US-012: margin 399/1999 = 1996 bps (< 20%) -> AVOID.
    c12 = by_id["OFR-US-012"]
    assert c12["score_breakdown"] == {
        "demand": 30, "competition": 75, "margin": 45, "supply": None, "risk": None,
    }
    assert c12["score_total"] == 49 and c12["margin_rate_bps"] == 1996
    assert c12["recommendation"] == "AVOID"
    assert any(g.startswith("SKU_NOT_IN_WAREHOUSE") for g in c12["data_gaps"])

    # Matched candidate OFR-US-001 uses own sales average and SKU unit cost; supply scorecard is
    # missing/insufficient in the canonical seed and must stay null instead of fabricated.
    c01 = by_id["OFR-US-001"]
    assert c01["matched_sku_id"] == "SKU-1001"
    assert c01["basis"]["is_matched"] is True
    assert c01["basis"]["cost_basis"] == "SUPPLY_SKU_UNIT_COST"
    assert c01["basis"]["cost_cents"] == 1200
    assert c01["basis"]["own_sales_units"] > 0
    assert c01["basis"]["price_basis"] == "OWN_WINDOW_NET_AVG"
    assert c01["basis"]["reference_price_cents"] > 0
    assert c01["score_breakdown"]["supply"] is None
    assert c01["score_breakdown"]["risk"] is not None
    assert any(g.startswith("SUPPLY_SCORECARD") for g in c01["data_gaps"])

    for c in candidates:
        assert c["currency"] == "USD"
        assert c["data_origin"] == "DEMO_SYNTHETIC"
        assert c["source_ref"].startswith("demo://")
        assert c["citations"]
        assert set(c["citations"]) <= set(body["citations"])


def test_selection_api_de_warehouse_scope_and_tenant_isolation(topology, m4_env):
    client = TestClient(create_app(
        database=topology["intel"]["test_name"], control_database=m4_env["control_db"],
    ))
    de = client.get("/api/v1/operations/selection?warehouse_id=WH-DE-01", headers=H_A01)
    assert de.status_code == 200, de.text
    de_body = de.json()
    assert de_body == _expected_selection(m4_env, warehouse_id="WH-DE-01")
    assert len(de_body["candidates"]) == 8
    assert all(c["offer_id"].startswith("OFR-DE-") for c in de_body["candidates"])
    de_by_id = {c["offer_id"]: c for c in de_body["candidates"]}
    assert de_by_id["OFR-DE-008"]["matched_sku_id"] == "SKU-9999"
    assert any(g.startswith("SKU_NOT_IN_WAREHOUSE") for g in de_by_id["OFR-DE-008"]["data_gaps"])

    # H_2001 has no WH-DE-01 scope.
    forbidden = client.get("/api/v1/operations/selection?warehouse_id=WH-DE-01", headers=H_2001)
    assert forbidden.status_code == 403 and forbidden.json()["error_code"] == "FORBIDDEN"
    # U-3004 has WH-DE-01 scope but tenant 2 has no demo snapshot -> generic 404, no snapshot leak.
    not_found = client.get("/api/v1/operations/selection?warehouse_id=WH-DE-01", headers=H_3004)
    assert not_found.status_code == 404, not_found.text
    assert not_found.json()["error_code"] == "OBJECT_NOT_FOUND"
    assert "MKT-DEMO" not in not_found.text and "source_note" not in not_found.text
    # Tenant 2 cannot ask for WH-US-01 either.
    cross = client.get("/api/v1/operations/selection?warehouse_id=WH-US-01", headers=H_3004)
    assert cross.status_code == 403
    assert client.get("/api/v1/operations/selection?warehouse_id=WH-DE-01").status_code == 401
    for bad in ("6", "91", "abc", "0", "-1"):
        resp = client.get(
            f"/api/v1/operations/selection?warehouse_id=WH-US-01&window_days={bad}", headers=H_2001,
        )
        assert resp.status_code == 400, (bad, resp.text)
        assert resp.json()["error_code"] == "INVALID_ARGUMENT"


def test_selection_window_days_and_snapshot_loader_failures(topology, m4_env, tmp_path):
    client = TestClient(create_app(
        database=topology["intel"]["test_name"], control_database=m4_env["control_db"],
    ))
    resp = client.get("/api/v1/operations/selection?warehouse_id=WH-US-01&window_days=7", headers=H_2001)
    assert resp.status_code == 200, resp.text
    assert resp.json() == _expected_selection(m4_env, window_days=7)
    assert resp.json()["window_days"] == 7

    svc = OperationsService(
        supply_database=m4_env["supply_db"],
        trade_database=m4_env["trade_db"],
        market_snapshot_path=tmp_path / "missing.json",
    )
    with pytest.raises(AppError) as exc:
        svc.selection("WH-US-01", tenant_id="TNT-000001", env_id="ENV-000001")
    assert exc.value.code == ErrorCode.DATA_INCOMPLETE

    bad = tmp_path / "bad.json"
    bad.write_text("{broken", encoding="utf-8")
    svc_bad = OperationsService(
        supply_database=m4_env["supply_db"],
        trade_database=m4_env["trade_db"],
        market_snapshot_path=bad,
    )
    with pytest.raises(AppError) as exc:
        svc_bad.selection("WH-US-01", tenant_id="TNT-000001", env_id="ENV-000001")
    assert exc.value.code == ErrorCode.DATA_INCOMPLETE

    svc_ok = OperationsService(
        supply_database=m4_env["supply_db"], trade_database=m4_env["trade_db"],
    )
    with pytest.raises(AppError) as exc:
        svc_ok.selection("WH-DE-01", tenant_id="TNT-000002", env_id="ENV-000003")
    assert exc.value.code == ErrorCode.OBJECT_NOT_FOUND


def test_selection_has_no_write_side_effects(topology, m4_env):
    import pytest  # noqa: F401  (kept local pattern consistent with other M22 tests)

    before = {
        db: _table_counts(db)
        for db in (m4_env["supply_db"], m4_env["trade_db"], m4_env["control_db"])
    }
    client = TestClient(create_app(
        database=topology["intel"]["test_name"], control_database=m4_env["control_db"],
    ))
    ok = client.get("/api/v1/operations/selection?warehouse_id=WH-US-01", headers=H_2001)
    assert ok.status_code == 200, ok.text
    assert client.get("/api/v1/operations/selection?warehouse_id=WH-DE-01", headers=H_3004).status_code == 404
    assert client.get("/api/v1/operations/selection?warehouse_id=WH-US-01&window_days=6", headers=H_2001).status_code == 400
    after = {
        db: _table_counts(db)
        for db in (m4_env["supply_db"], m4_env["trade_db"], m4_env["control_db"])
    }
    assert after == before
