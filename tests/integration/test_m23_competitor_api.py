# -*- coding: utf-8 -*-
"""M23 integration: read-only competitor diff API, manual queue, isolation and no write side effects."""
from __future__ import annotations

from fastapi.testclient import TestClient
import pytest

from app.api.main import create_app
from app.domain.errors import AppError, ErrorCode
from services.operations.competitor_profile import OwnProductProfileLoader
from services.operations.service import OperationsService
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


def _expected(m4_env, warehouse_id: str = "WH-US-01", window_days: int = 30) -> dict:
    return OperationsService(
        supply_database=m4_env["supply_db"], trade_database=m4_env["trade_db"],
    ).competitor_diff(
        warehouse_id, tenant_id="TNT-000001", env_id="ENV-000001", window_days=window_days,
    )


def test_competitor_diff_api_matches_rule_and_manual_confirmation_contract(topology, m4_env):
    client = TestClient(create_app(
        database=topology["intel"]["test_name"], control_database=m4_env["control_db"],
    ))
    resp = client.get("/api/v1/operations/competitor-diff?warehouse_id=WH-US-01", headers=H_2001)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body == _expected(m4_env)
    assert resp.headers.get("X-Trace-Id")

    assert body["warehouse_id"] == "WH-US-01" and body["window_days"] == 30
    assert body["policy_version"] == "COMPETITOR-2027-01-v1"
    assert body["match_confidence_threshold"] == 0.75
    assert body["manual_confirmation_required"] is True
    snap = body["snapshot"]
    assert snap["snapshot_id"] == "MKT-DEMO-2026-12-28-01"
    assert snap["is_demo"] is True and snap["source_type"] == "DEMO_PUBLIC_SNAPSHOT"
    assert snap["own_profile_snapshot_id"] == "OWN-DEMO-2026-12-28-01"
    assert snap["own_profile_as_of"] == "2026-12-28T12:00:00+08:00"
    assert snap["own_profile_source_type"] == "DEMO_OWN_PRODUCT_PROFILE"
    assert snap["source_note"] and snap["own_profile_source_note"]
    fresh = body["data_freshness"]
    assert fresh["market_snapshot_id"] == "MKT-DEMO-2026-12-28-01"
    assert fresh["market_as_of"] == "2026-12-28T12:00:00+08:00"
    assert fresh["market_collected_at"] == "2026-12-27T08:00:00+08:00"
    assert fresh["own_profile_snapshot_id"] == "OWN-DEMO-2026-12-28-01"
    assert fresh["supply_snapshot_hash"] and fresh["window_days"] == 30

    summary = body["summary"]
    assert summary["sku_count"] == 8
    assert summary["confirmed_offer_count"] == 8
    assert summary["pending_match_offer_count"] == 2
    assert summary["unmatched_offer_count"] == 2
    assert summary["manual_confirmation_required_count"] == 2
    assert summary["positioning_counts"] == {"PREMIUM": 7, "PARITY": 0, "VALUE": 1, "UNKNOWN": 0}
    assert summary["suggestion_counts"]["PRICE_ADVANTAGE"] == 1
    assert summary["suggestion_counts"]["CONFIRM_MATCH"] == 2
    assert summary["suggestion_counts"]["MARGIN_GUARD"] == 0
    assert summary["suggestion_count"] == sum(summary["suggestion_counts"].values())
    assert summary["data_gap_sku_count"] == 8

    assert [q["offer_id"] for q in body["manual_confirmation_queue"]] == ["OFR-US-002", "OFR-US-005"]
    for q in body["manual_confirmation_queue"]:
        assert q["confirmation_required"] is True
        assert q["reason_code"] == "LOW_MATCH_CONFIDENCE"
        assert q["threshold"] == 0.75 and q["match_confidence"] < 0.75
        assert q["matched_sku_id"] in {"SKU-1001", "SKU-1013"}
        assert q["citations"][0] == "market_snapshot:MKT-DEMO-2026-12-28-01:as_of"
    assert [(u["offer_id"], u["reason"]) for u in body["unmatched_offers"]] == [
        ("OFR-US-011", "NO_SKU_MATCH"), ("OFR-US-012", "NO_SKU_MATCH"),
    ]

    rows = {r["sku_id"]: r for r in body["rows"]}
    assert set(rows) == {
        "SKU-1001", "SKU-1003", "SKU-1005", "SKU-1007",
        "SKU-1009", "SKU-1011", "SKU-1013", "SKU-1015",
    }
    r1 = rows["SKU-1001"]
    assert r1["own_reference_price_cents"] == 5257
    assert r1["own_reference_price_basis"] == "OWN_WINDOW_NET_AVG"
    assert r1["own_margin_rate_bps"] == 7717
    assert r1["positioning"] == "PREMIUM"
    assert [o["offer_id"] for o in r1["confirmed_offers"]] == ["OFR-US-001"]
    assert [o["offer_id"] for o in r1["pending_match_offers"]] == ["OFR-US-002"]
    pc = r1["price_comparison"]
    assert pc["status"] == "OK" and pc["lowest_price_cents"] == 4599
    assert pc["median_price_cents"] == 4599 and pc["highest_price_cents"] == 4599
    assert pc["own_vs_lowest_bps"] == 1431 and pc["own_vs_median_bps"] == 1431
    assert pc["confirmed_offer_count"] == 1 and pc["promo_offer_count"] == 0
    rc = r1["review_comparison"]
    assert rc["status"] == "OK" and rc["max_rating"] == 4.6 and rc["max_review_count"] == 1280
    assert rc["total_review_count"] == 1280 and rc["own_rating_available"] is False
    sp = r1["selling_point_comparison"]
    assert sp["status"] == "OK"
    assert sp["common_points"] == ["30L 容量", "可折叠省空间"]
    assert sp["unique_to_own"] == ["防尘盖"]
    assert "加厚防尘" in [p["point"] for p in sp["competitor_exclusive_points"]]
    assert sp["competitor_points"][0]["share_bps"] == 10000
    codes = [s["code"] for s in r1["suggestions"]]
    assert codes[0] == "CONFIRM_MATCH"
    assert "PRICE_REVIEW" in codes and "REVIEW_BENCHMARK" in codes
    assert "SELLING_POINT_TEST" in codes and "SELLING_POINT_AMPLIFY" in codes
    assert all(s["requires_manual_confirmation"] is True for s in r1["suggestions"])
    assert any(g.startswith("RATING_BASELINE_MISSING") for g in r1["data_gaps"])
    assert any(p["offer_id"] == "OFR-US-002" for p in r1["pending_match_offers"])
    assert all(o["match_confidence"] >= 0.75 for o in r1["confirmed_offers"])

    # Pending offer OFR-US-005 (3699, promo, low confidence) must not affect SKU-1013 conclusions.
    r13 = rows["SKU-1013"]
    assert [o["offer_id"] for o in r13["confirmed_offers"]] == ["OFR-US-004"]
    assert r13["price_comparison"]["lowest_price_cents"] == 3999
    assert r13["price_comparison"]["promo_offer_count"] == 0
    assert r13["review_comparison"]["max_review_count"] == 95
    assert [p["offer_id"] for p in r13["pending_match_offers"]] == ["OFR-US-005"]
    r13_by_code = {s["code"]: s for s in r13["suggestions"]}
    assert r13_by_code["CONFIRM_MATCH"]["priority"] == "MEDIUM"
    assert r13_by_code["PRICE_REVIEW"]["priority"] == "HIGH"

    r7 = rows["SKU-1007"]
    assert r7["positioning"] == "VALUE"
    assert r7["price_comparison"]["own_vs_lowest_bps"] == -1181
    assert "PRICE_ADVANTAGE" in [s["code"] for s in r7["suggestions"]]
    assert "PRICE_REVIEW" not in [s["code"] for s in r7["suggestions"]]

    r15 = rows["SKU-1015"]
    assert r15["price_comparison"]["promo_offer_count"] == 1
    by_code = {s["code"]: s for s in r15["suggestions"]}
    assert by_code["PROMO_CHECK"]["priority"] == "MEDIUM"
    assert "不自动跟价" in by_code["PROMO_CHECK"]["detail"]

    # Every offer is demo-sourced; every suggestion is advice-only and cited.
    for row in body["rows"]:
        assert row["citations"]
        assert set(row["citations"]) <= set(body["citations"])
        for offer in row["confirmed_offers"] + row["pending_match_offers"]:
            assert offer["source_ref"].startswith("demo://")
            assert offer["data_origin"] == "DEMO_SYNTHETIC"
            assert offer["currency"] == "USD"
            assert set(offer["citations"]) <= set(body["citations"])
        for s in row["suggestions"]:
            assert s["requires_manual_confirmation"] is True
            assert s["evidence_citations"]
            assert set(s["evidence_citations"]) <= set(body["citations"])
    assert body["citations"]
    assert "market_snapshot:MKT-DEMO-2026-12-28-01:as_of" in body["citations"]
    assert "own_profile:OWN-DEMO-2026-12-28-01:SKU-1001" in body["citations"]
    assert any("非真实抓取" in a for a in body["assumptions"])


def test_competitor_diff_de_scope_pending_only_row_and_isolation(topology, m4_env):
    client = TestClient(create_app(
        database=topology["intel"]["test_name"], control_database=m4_env["control_db"],
    ))
    de = client.get("/api/v1/operations/competitor-diff?warehouse_id=WH-DE-01", headers=H_A01)
    assert de.status_code == 200, de.text
    de_body = de.json()
    assert de_body == _expected(m4_env, warehouse_id="WH-DE-01")
    assert de_body["summary"]["sku_count"] == 7
    assert de_body["summary"]["confirmed_offer_count"] == 6
    assert de_body["summary"]["pending_match_offer_count"] == 1
    assert de_body["summary"]["unmatched_offer_count"] == 1
    de_rows = {r["sku_id"]: r for r in de_body["rows"]}
    assert "SKU-1014" in de_rows
    r14 = de_rows["SKU-1014"]
    assert r14["confirmed_offer_count"] == 0 and r14["pending_offer_count"] == 1
    assert r14["price_comparison"]["status"] == "NO_CONFIRMED_OFFER"
    assert r14["positioning"] == "UNKNOWN"
    assert r14["selling_point_comparison"]["status"] == "NO_CONFIRMED_OFFER"
    r14_by_code = {s["code"]: s for s in r14["suggestions"]}
    assert r14_by_code["CONFIRM_MATCH"]["priority"] == "HIGH"
    assert "MARGIN_GUARD" in r14_by_code
    assert r14["suggestions"][0]["code"] == "CONFIRM_MATCH"
    assert any(g.startswith("NO_CONFIRMED_OFFER") for g in r14["data_gaps"])
    assert [q["offer_id"] for q in de_body["manual_confirmation_queue"]] == ["OFR-DE-003"]
    assert [(u["offer_id"], u["matched_sku_id"], u["reason"]) for u in de_body["unmatched_offers"]] == [
        ("OFR-DE-008", "SKU-9999", "SKU_NOT_IN_WAREHOUSE"),
    ]

    forbidden = client.get("/api/v1/operations/competitor-diff?warehouse_id=WH-DE-01", headers=H_2001)
    assert forbidden.status_code == 403 and forbidden.json()["error_code"] == "FORBIDDEN"
    not_found = client.get("/api/v1/operations/competitor-diff?warehouse_id=WH-DE-01", headers=H_3004)
    assert not_found.status_code == 404, not_found.text
    assert not_found.json()["error_code"] == "OBJECT_NOT_FOUND"
    assert "MKT-DEMO" not in not_found.text and "OWN-DEMO" not in not_found.text and "source_note" not in not_found.text
    cross = client.get("/api/v1/operations/competitor-diff?warehouse_id=WH-US-01", headers=H_3004)
    assert cross.status_code == 403
    assert client.get("/api/v1/operations/competitor-diff?warehouse_id=WH-DE-01").status_code == 401
    for bad in ("6", "91", "abc", "0", "-1"):
        resp = client.get(
            f"/api/v1/operations/competitor-diff?warehouse_id=WH-US-01&window_days={bad}", headers=H_2001,
        )
        assert resp.status_code == 400, (bad, resp.text)
        assert resp.json()["error_code"] == "INVALID_ARGUMENT"


def test_competitor_diff_window_and_loader_failures(topology, m4_env, tmp_path):
    client = TestClient(create_app(
        database=topology["intel"]["test_name"], control_database=m4_env["control_db"],
    ))
    resp = client.get("/api/v1/operations/competitor-diff?warehouse_id=WH-US-01&window_days=7", headers=H_2001)
    assert resp.status_code == 200, resp.text
    assert resp.json() == _expected(m4_env, window_days=7)
    assert resp.json()["window_days"] == 7
    assert resp.json()["data_freshness"]["window_days"] == 7

    svc_missing_own = OperationsService(
        supply_database=m4_env["supply_db"], trade_database=m4_env["trade_db"],
        own_profile_path=tmp_path / "missing-own.json",
    )
    with pytest.raises(AppError) as exc:
        svc_missing_own.competitor_diff("WH-US-01", tenant_id="TNT-000001", env_id="ENV-000001")
    assert exc.value.code == ErrorCode.DATA_INCOMPLETE

    bad = tmp_path / "bad-own.json"
    bad.write_text("{broken", encoding="utf-8")
    with pytest.raises(AppError) as exc:
        OperationsService(
            supply_database=m4_env["supply_db"], trade_database=m4_env["trade_db"], own_profile_path=bad,
        ).competitor_diff("WH-US-01", tenant_id="TNT-000001", env_id="ENV-000001")
    assert exc.value.code == ErrorCode.DATA_INCOMPLETE

    with pytest.raises(AppError) as exc:
        OperationsService(
            supply_database=m4_env["supply_db"], trade_database=m4_env["trade_db"],
            market_snapshot_path=tmp_path / "missing-market.json",
        ).competitor_diff("WH-US-01", tenant_id="TNT-000001", env_id="ENV-000001")
    assert exc.value.code == ErrorCode.DATA_INCOMPLETE

    with pytest.raises(AppError) as exc:
        OperationsService(
            supply_database=m4_env["supply_db"], trade_database=m4_env["trade_db"],
        ).competitor_diff("WH-DE-01", tenant_id="TNT-000002", env_id="ENV-000003")
    assert exc.value.code == ErrorCode.OBJECT_NOT_FOUND

    with pytest.raises(AppError) as exc:
        OwnProductProfileLoader().load(tenant_id="TNT-000002", env_id="ENV-000003")
    assert exc.value.code == ErrorCode.OBJECT_NOT_FOUND


def test_competitor_diff_has_no_write_side_effects(topology, m4_env):
    before = {
        db: _table_counts(db)
        for db in (m4_env["supply_db"], m4_env["trade_db"], m4_env["control_db"])
    }
    client = TestClient(create_app(
        database=topology["intel"]["test_name"], control_database=m4_env["control_db"],
    ))
    assert client.get("/api/v1/operations/competitor-diff?warehouse_id=WH-US-01", headers=H_2001).status_code == 200
    assert client.get("/api/v1/operations/competitor-diff?warehouse_id=WH-DE-01", headers=H_A01).status_code == 200
    assert client.get("/api/v1/operations/competitor-diff?warehouse_id=WH-DE-01", headers=H_3004).status_code == 404
    assert client.get("/api/v1/operations/competitor-diff?warehouse_id=WH-US-01&window_days=91", headers=H_2001).status_code == 400
    after = {
        db: _table_counts(db)
        for db in (m4_env["supply_db"], m4_env["trade_db"], m4_env["control_db"])
    }
    assert after == before
