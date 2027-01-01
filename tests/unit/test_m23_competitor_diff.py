# -*- coding: utf-8 -*-
"""M23 unit: competitor diff deterministic rules and synthetic profile loader."""
from __future__ import annotations

import copy
import json

import pytest

from app.domain.errors import AppError, ErrorCode
from app.rules.competitor_diff import (
    MATCH_CONFIDENCE_THRESHOLD,
    POLICY_VERSION,
    build_competitor_diff_payload,
)
from services.operations.competitor_profile import OwnProductProfileLoader
from services.operations.market_snapshot import MarketSnapshotLoader

MARKET_ID = "MKT-DEMO-2026-12-28-01"
OWN_ID = "OWN-DEMO-2026-12-28-01"


def _offer(offer_id: str, sku: str | None, price: int, *, confidence: float = 0.95,
           rating: float = 4.6, reviews: int = 100, promo: bool = False,
           points: list[str] | None = None, warehouse: str = "WH-US-01") -> dict:
    return {
        "offer_id": offer_id,
        "warehouse_id": warehouse,
        "platform_label": "DEMO-PLATFORM",
        "competitor_name": "合成竞品",
        "title": f"竞品 {offer_id}",
        "category": "standard",
        "matched_sku_id": sku,
        "price_cents": price,
        "estimated_landed_cost_cents": 1000,
        "rating": rating,
        "review_count": reviews,
        "promo_flag": promo,
        "source_ref": f"demo://offer/{offer_id}",
        "collected_at": "2026-12-27T08:00:00+08:00",
        "data_origin": "DEMO_SYNTHETIC",
        "selling_points": points if points is not None else ["卖点A", "卖点B"],
        "match_confidence": confidence,
    }


def _snapshot(offers: list[dict]) -> dict:
    return {
        "schema_version": "1.0",
        "snapshot_id": MARKET_ID,
        "tenant_id": "TNT-000001",
        "env_id": "ENV-000001",
        "as_of": "2026-12-28T12:00:00+08:00",
        "collected_at": "2026-12-27T08:00:00+08:00",
        "source_type": "DEMO_PUBLIC_SNAPSHOT",
        "is_demo": True,
        "currency": "USD",
        "source_note": "合成演示",
        "offers": offers,
    }


def _profiles(profiles: dict[str, list[str]] | None = None) -> dict:
    points_map = {"SKU-1001": ["卖点A", "卖点C"]} if profiles is None else profiles
    data = {
        sid: {"selling_points": points}
        for sid, points in points_map.items()
    }
    return {
        "schema_version": "1.0",
        "snapshot_id": OWN_ID,
        "tenant_id": "TNT-000001",
        "env_id": "ENV-000001",
        "as_of": "2026-12-28T12:00:00+08:00",
        "source_type": "DEMO_OWN_PRODUCT_PROFILE",
        "is_demo": True,
        "source_note": "合成自有卖点档案",
        "profiles": data,
    }


def _overview(products: list[dict]) -> dict:
    return {
        "warehouse_id": "WH-US-01",
        "window_days": 30,
        "snapshot_version": 1,
        "snapshot_hash": "a" * 64,
        "products": products,
    }


def _product(sku: str, price_units: int = 20, revenue: int = 10000, cost: int | None = 1000) -> dict:
    return {
        "sku_id": sku,
        "title": f"合成商品 {sku}",
        "category": "标准线",
        "unit_cost_cents": cost,
        "units_sold": price_units,
        "net_goods_revenue_cents": revenue,
        "citations": [f"operations:WH-US-01:{sku}:sales"],
    }


def _build(offers: list[dict], products: list[dict], profiles: dict[str, list[str]] | None = None,
           window_days: int = 30) -> dict:
    return build_competitor_diff_payload(
        warehouse_id="WH-US-01",
        window_days=window_days,
        overview=_overview(products),
        snapshot=_snapshot(offers),
        own_profiles=_profiles(profiles),
    )


def test_threshold_constant_and_low_confidence_routes_to_manual_queue_only():
    assert POLICY_VERSION == "COMPETITOR-2027-01-v1"
    assert MATCH_CONFIDENCE_THRESHOLD == 0.75
    offers = [
        _offer("OFR-US-001", "SKU-1001", 4599, confidence=0.75, rating=4.6, reviews=100,
               points=["卖点A", "卖点B"]),
        _offer("OFR-US-002", "SKU-1001", 3999, confidence=0.74, rating=4.9, reviews=999,
               points=["低价卖点"], promo=True),
        _offer("OFR-US-003", None, 2599),
        _offer("OFR-US-004", "SKU-9999", 1999),
        _offer("OFR-US-005", "SKU-1002", 3599, confidence=0.5, warehouse="WH-US-01"),
    ]
    data = _build(offers, [
        _product("SKU-1001", 2, 10000, cost=1000),
        _product("SKU-1002", 2, 6000, cost=1000),
    ], profiles={"SKU-1001": ["卖点A", "卖点C"], "SKU-1002": ["卖点X"]})

    assert data["policy_version"] == POLICY_VERSION
    assert data["match_confidence_threshold"] == 0.75
    rows = {r["sku_id"]: r for r in data["rows"]}
    assert set(rows) == {"SKU-1001", "SKU-1002"}

    # 0.75 is confirmed; 0.74 is pending and must not affect any conclusion.
    r1 = rows["SKU-1001"]
    assert [o["offer_id"] for o in r1["confirmed_offers"]] == ["OFR-US-001"]
    assert [o["offer_id"] for o in r1["pending_match_offers"]] == ["OFR-US-002"]
    assert r1["price_comparison"]["lowest_price_cents"] == 4599
    assert r1["price_comparison"]["promo_offer_count"] == 0
    assert r1["review_comparison"]["max_rating"] == 4.6
    assert r1["review_comparison"]["total_review_count"] == 100
    assert r1["selling_point_comparison"]["competitor_exclusive_points"] == [
        {"point": "卖点B", "offer_count": 1, "share_bps": 10000},
    ]
    assert "低价卖点" not in json.dumps(r1["selling_point_comparison"], ensure_ascii=False)
    codes = [s["code"] for s in r1["suggestions"]]
    assert codes[0] == "CONFIRM_MATCH"
    assert all(s["requires_manual_confirmation"] is True for s in r1["suggestions"])
    assert any(g.startswith("RATING_BASELINE_MISSING") for g in r1["data_gaps"])

    # SKU with only a low-confidence match: no confirmed comparison, HIGH confirm suggestion.
    r2 = rows["SKU-1002"]
    assert r2["confirmed_offer_count"] == 0
    assert r2["price_comparison"]["status"] == "NO_CONFIRMED_OFFER"
    assert r2["positioning"] == "UNKNOWN"
    assert r2["selling_point_comparison"]["status"] == "NO_CONFIRMED_OFFER"
    assert r2["suggestions"][0]["code"] == "CONFIRM_MATCH"
    assert r2["suggestions"][0]["priority"] == "HIGH"
    assert any(g.startswith("NO_CONFIRMED_OFFER") for g in r2["data_gaps"])

    assert [(q["offer_id"], q["matched_sku_id"], q["match_confidence"]) for q in data["manual_confirmation_queue"]] == [
        ("OFR-US-002", "SKU-1001", 0.74),
        ("OFR-US-005", "SKU-1002", 0.5),
    ]
    assert all(q["confirmation_required"] is True and q["reason_code"] == "LOW_MATCH_CONFIDENCE"
               for q in data["manual_confirmation_queue"])
    assert [(u["offer_id"], u["reason"]) for u in data["unmatched_offers"]] == [
        ("OFR-US-003", "NO_SKU_MATCH"),
        ("OFR-US-004", "SKU_NOT_IN_WAREHOUSE"),
    ]
    assert data["summary"]["pending_match_offer_count"] == 2
    assert data["summary"]["unmatched_offer_count"] == 2
    assert data["manual_confirmation_required"] is True
    assert "market_snapshot:MKT-DEMO-2026-12-28-01:as_of" in data["citations"]
    assert f"own_profile:{OWN_ID}:SKU-1001" in data["citations"]
    assert all(q["citations"][0] == f"market_snapshot:{MARKET_ID}:as_of" for q in data["manual_confirmation_queue"])

    # 置信度统一按两位小数四舍五入后与阈值比较，展示与判定不得矛盾。
    for confidence, expected_confirmed, expected_display in (
        (0.749, True, 0.75),
        (0.745, True, 0.75),
        (0.744, False, 0.74),
    ):
        case = _build(
            [_offer("OFR-US-006", "SKU-1001", 4000, confidence=confidence)],
            [_product("SKU-1001", 2, 10000, cost=1000)],
            profiles={"SKU-1001": ["卖点A"]},
        )
        case_row = case["rows"][0]
        assert (case_row["confirmed_offer_count"] == 1) is expected_confirmed, confidence
        if expected_confirmed:
            assert case_row["confirmed_offers"][0]["match_confidence"] == expected_display
        else:
            queue = case["manual_confirmation_queue"]
            assert queue[0]["match_confidence"] == expected_display
            assert "0.74 低于阈值 0.75" in queue[0]["reason"]


def test_price_positioning_margin_guard_promo_and_selling_suggestions():
    # own price = 10000/2 = 5000; lowest=4000 -> gap +2500 bps PREMIUM; cost=4500 -> margin 10% < 20%.
    offers = [
        _offer("OFR-US-001", "SKU-1001", 4000, promo=True, points=["卖点A", "卖点B"]),
        _offer("OFR-US-002", "SKU-1001", 5000, points=["卖点A", "卖点B"]),
    ]
    data = _build(offers, [_product("SKU-1001", 2, 10000, cost=4500)],
                  profiles={"SKU-1001": ["卖点A", "卖点C"]})
    row = data["rows"][0]
    price = row["price_comparison"]
    assert price["lowest_price_cents"] == 4000
    assert price["median_price_cents"] == 4500
    assert price["highest_price_cents"] == 5000
    assert price["own_vs_lowest_bps"] == 2500
    assert price["own_vs_median_bps"] == 1111
    assert price["positioning"] == "PREMIUM"
    assert price["promo_offer_count"] == 1
    assert row["own_margin_rate_bps"] == 1000
    by_code = {s["code"]: s for s in row["suggestions"]}
    assert by_code["PRICE_REVIEW"]["priority"] == "HIGH"
    assert "不直接跟价" in by_code["PRICE_REVIEW"]["detail"]
    assert by_code["MARGIN_GUARD"]["priority"] == "HIGH"
    assert "20.00%" in by_code["MARGIN_GUARD"]["detail"]
    assert by_code["PROMO_CHECK"]["priority"] == "MEDIUM"
    assert by_code["SELLING_POINT_TEST"]["priority"] == "MEDIUM"
    assert by_code["SELLING_POINT_AMPLIFY"]["priority"] == "LOW"
    assert by_code["REVIEW_BENCHMARK"]["priority"] == "LOW"
    assert all(s["evidence_citations"] for s in row["suggestions"])
    assert all(c in data["citations"] for s in row["suggestions"] for c in s["evidence_citations"])
    assert data["summary"]["priority_counts"]["HIGH"] == 2
    assert data["summary"]["positioning_counts"]["PREMIUM"] == 1

    # Own cheaper than lowest by >= 5% -> PRICE_ADVANTAGE, no PRICE_REVIEW.
    cheaper = _build(
        [_offer("OFR-US-001", "SKU-1001", 6000)],
        [_product("SKU-1001", 2, 10000, cost=1000)],
        profiles={"SKU-1001": ["卖点A"]},
    )["rows"][0]
    codes = [s["code"] for s in cheaper["suggestions"]]
    assert "PRICE_ADVANTAGE" in codes and "PRICE_REVIEW" not in codes
    assert cheaper["price_comparison"]["own_vs_lowest_bps"] == -1667

    # Within ±3% of median -> PARITY.
    parity = _build(
        [_offer("OFR-US-001", "SKU-1001", 4900), _offer("OFR-US-002", "SKU-1001", 5100)],
        [_product("SKU-1001", 1, 5000, cost=1000)],
        profiles={"SKU-1001": ["卖点A"]},
    )["rows"][0]
    assert parity["price_comparison"]["median_price_cents"] == 5000
    assert parity["price_comparison"]["own_vs_median_bps"] == 0
    assert parity["positioning"] == "PARITY"


def test_missing_own_price_cost_and_profile_are_disclosed_not_fabricated():
    data = _build(
        [_offer("OFR-US-001", "SKU-1001", 4000), _offer("OFR-US-002", "SKU-1001", 6000)],
        [_product("SKU-1001", 0, 0, cost=None)],
        profiles={},
    )
    row = data["rows"][0]
    assert row["own_reference_price_cents"] is None
    assert row["own_reference_price_basis"] == "MISSING_OWN_SALES_PRICE"
    assert row["own_margin_rate_bps"] is None
    assert row["price_comparison"]["status"] == "MISSING_OWN_PRICE"
    assert row["price_comparison"]["lowest_price_cents"] == 4000
    assert row["price_comparison"]["median_price_cents"] == 5000
    assert row["price_comparison"]["own_vs_lowest_bps"] is None
    assert row["positioning"] == "UNKNOWN"
    assert row["selling_point_comparison"]["status"] == "MISSING_OWN_PROFILE"
    gap_prefixes = {g.split(":")[0] for g in row["data_gaps"]}
    assert {"MISSING_OWN_SALES_PRICE", "MISSING_SKU_UNIT_COST", "MISSING_OWN_SELLING_POINTS",
            "RATING_BASELINE_MISSING"} <= gap_prefixes
    gap_codes = [g.split(":")[0] for g in row["data_gaps"]]
    assert len(gap_codes) == len(set(gap_codes))
    assert gap_codes.count("MISSING_OWN_SALES_PRICE") == 1
    codes = {s["code"] for s in row["suggestions"]}
    assert "PRICE_REVIEW" not in codes and "PRICE_ADVANTAGE" not in codes and "MARGIN_GUARD" not in codes
    assert "REVIEW_BENCHMARK" in codes


def test_invalid_snapshot_extensions_raise_data_incomplete():
    base_offer = _offer("OFR-US-001", "SKU-1001", 4599)
    cases = []
    for mutate in (
        lambda o: o.pop("selling_points"),
        lambda o: o.__setitem__("selling_points", []),
        lambda o: o.__setitem__("selling_points", ["x", "x"]),
        lambda o: o.__setitem__("selling_points", ["https://evil.example"]),
        lambda o: o.pop("match_confidence"),
        lambda o: o.__setitem__("match_confidence", 1.2),
        lambda o: o.__setitem__("match_confidence", True),
    ):
        offer = copy.deepcopy(base_offer)
        mutate(offer)
        cases.append([offer])
    for offers in cases:
        with pytest.raises(AppError) as exc:
            build_competitor_diff_payload(
                warehouse_id="WH-US-01", window_days=30,
                overview=_overview([_product("SKU-1001")]),
                snapshot=_snapshot(offers),
                own_profiles=_profiles(),
            )
        assert exc.value.code == ErrorCode.DATA_INCOMPLETE


def test_own_profile_loader_isolation_and_validation(tmp_path):
    loader = OwnProductProfileLoader()
    data = loader.load(tenant_id="TNT-000001", env_id="ENV-000001")
    assert data["snapshot_id"] == OWN_ID and data["is_demo"] is True
    assert "SKU-1001" in data["profiles"]
    assert len(data["profiles"]) >= 15
    with pytest.raises(AppError) as exc:
        loader.load(tenant_id="TNT-000002", env_id="ENV-000003")
    assert exc.value.code == ErrorCode.OBJECT_NOT_FOUND

    bad = tmp_path / "bad.json"
    bad.write_text("{broken", encoding="utf-8")
    with pytest.raises(AppError) as exc:
        OwnProductProfileLoader(path=bad).load(tenant_id="TNT-000001", env_id="ENV-000001")
    assert exc.value.code == ErrorCode.DATA_INCOMPLETE

    corrupt = json.loads(json.dumps(_profiles()))
    corrupt["profiles"]["SKU-1001"]["selling_points"] = ["卖点A", "卖点A"]
    corrupt_path = tmp_path / "corrupt.json"
    corrupt_path.write_text(json.dumps(corrupt, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(AppError) as exc:
        OwnProductProfileLoader(path=corrupt_path).load(tenant_id="TNT-000001", env_id="ENV-000001")
    assert exc.value.code == ErrorCode.DATA_INCOMPLETE

    url = json.loads(json.dumps(_profiles()))
    url["profiles"]["SKU-1001"]["selling_points"] = ["http://example.com"]
    url_path = tmp_path / "url.json"
    url_path.write_text(json.dumps(url, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(AppError) as exc:
        OwnProductProfileLoader(path=url_path).load(tenant_id="TNT-000001", env_id="ENV-000001")
    assert exc.value.code == ErrorCode.DATA_INCOMPLETE


def test_demo_fixture_contains_m23_fields_and_still_validates_as_m22_snapshot():
    snapshot = MarketSnapshotLoader().load(tenant_id="TNT-000001", env_id="ENV-000001")
    assert snapshot["snapshot_id"] == MARKET_ID
    assert len(snapshot["offers"]) == 20
    for offer in snapshot["offers"]:
        assert offer["selling_points"] and isinstance(offer["match_confidence"], float)
        assert offer["source_ref"].startswith("demo://")
    us = [o for o in snapshot["offers"] if o["warehouse_id"] == "WH-US-01"]
    de = [o for o in snapshot["offers"] if o["warehouse_id"] == "WH-DE-01"]
    assert len(us) == 12 and len(de) == 8
    us_skus = {f"SKU-{n}" for n in (1001, 1003, 1005, 1007, 1009, 1011, 1013, 1015)}
    de_skus = {"SKU-1002", "SKU-1004", "SKU-1006", "SKU-1008", "SKU-1010", "SKU-1012", "SKU-1014"}
    assert {o["offer_id"] for o in us if o["matched_sku_id"] in us_skus and o["match_confidence"] < 0.75} == {
        "OFR-US-002", "OFR-US-005",
    }
    assert {o["offer_id"] for o in de if o["matched_sku_id"] in de_skus and o["match_confidence"] < 0.75} == {
        "OFR-DE-003",
    }
