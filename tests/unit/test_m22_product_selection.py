# -*- coding: utf-8 -*-
"""M22 unit: demo market snapshot validation + deterministic product selection rules."""
from __future__ import annotations

import copy
import json

import pytest

from app.domain.errors import AppError, ErrorCode
from app.rules.product_selection import (
    DIMENSIONS,
    POLICY_VERSION,
    RECOMMENDATIONS,
    WEIGHTS,
    build_selection_payload,
    competition_score,
    demand_score,
    margin_score,
    risk_score,
    select_recommendation,
    supply_score,
)
from services.operations.market_snapshot import MarketSnapshotLoader


# ---------------------------------------------------------------------------
# Market snapshot loader
# ---------------------------------------------------------------------------


def _fixture_loader() -> MarketSnapshotLoader:
    return MarketSnapshotLoader()


def test_default_market_snapshot_is_explicitly_demo_and_covers_both_warehouses():
    data = _fixture_loader().load(tenant_id="TNT-000001", env_id="ENV-000001")
    assert data["schema_version"] == "1.0"
    assert data["snapshot_id"] == "MKT-DEMO-2026-12-28-01"
    assert data["tenant_id"] == "TNT-000001" and data["env_id"] == "ENV-000001"
    assert data["source_type"] == "DEMO_PUBLIC_SNAPSHOT"
    assert data["is_demo"] is True and data["currency"] == "USD"
    assert data["source_note"] and "合成演示" in data["source_note"]
    offers = data["offers"]
    assert len(offers) >= 12
    assert {o["warehouse_id"] for o in offers} == {"WH-US-01", "WH-DE-01"}
    assert any(o["matched_sku_id"] is None for o in offers)
    assert any(o["matched_sku_id"] == "SKU-9999" for o in offers)
    for offer in offers:
        assert offer["source_ref"].startswith("demo://")
        assert offer["data_origin"] == "DEMO_SYNTHETIC"
        assert offer["price_cents"] > 0 and offer["estimated_landed_cost_cents"] > 0
        assert 0 <= offer["rating"] <= 5 and offer["review_count"] >= 0
        assert isinstance(offer["promo_flag"], bool)
    dumped = json.dumps(data, ensure_ascii=False)
    assert "http://" not in dumped and "https://" not in dumped


def test_market_snapshot_tenant_or_environment_mismatch_is_not_found():
    loader = _fixture_loader()
    for kwargs in (
        {"tenant_id": "TNT-000002", "env_id": "ENV-000003"},
        {"tenant_id": "TNT-000001", "env_id": "ENV-000003"},
        {"tenant_id": "", "env_id": "ENV-000001"},
        {"tenant_id": "TNT-000001", "env_id": ""},
    ):
        with pytest.raises(AppError) as exc:
            loader.load(**kwargs)
        assert exc.value.code == ErrorCode.OBJECT_NOT_FOUND


def test_market_snapshot_loader_supports_injected_valid_path(tmp_path):
    data = _fixture_loader().load(tenant_id="TNT-000001", env_id="ENV-000001")
    extra = copy.deepcopy(data["offers"][0])
    extra["offer_id"] = "OFR-US-999"
    extra["source_ref"] = "demo://market/us/ofr-us-999"
    data["offers"].append(extra)
    path = tmp_path / "valid_market.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    loaded = MarketSnapshotLoader(path=path).load(tenant_id="TNT-000001", env_id="ENV-000001")
    assert len(loaded["offers"]) == len(data["offers"])
    assert loaded["offers"][-1]["offer_id"] == "OFR-US-999"


def test_market_snapshot_corruption_is_data_incomplete(tmp_path):
    base = _fixture_loader().load(tenant_id="TNT-000001", env_id="ENV-000001")

    def mutate(path_name, mutator, expected=ErrorCode.DATA_INCOMPLETE):
        data = copy.deepcopy(base)
        mutator(data)
        path = tmp_path / f"{path_name}.json"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        with pytest.raises(AppError) as exc:
            MarketSnapshotLoader(path=path).load(tenant_id="TNT-000001", env_id="ENV-000001")
        assert exc.value.code == expected, (path_name, exc.value.code)

    # Missing file
    with pytest.raises(AppError) as exc:
        MarketSnapshotLoader(path=tmp_path / "nope.json").load(tenant_id="TNT-000001", env_id="ENV-000001")
    assert exc.value.code == ErrorCode.DATA_INCOMPLETE
    # Invalid JSON
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(AppError) as exc:
        MarketSnapshotLoader(path=bad).load(tenant_id="TNT-000001", env_id="ENV-000001")
    assert exc.value.code == ErrorCode.DATA_INCOMPLETE

    mutate("missing_snapshot_id", lambda d: d.pop("snapshot_id"))
    mutate("not_demo", lambda d: d.update(is_demo=False))
    mutate("wrong_source_type", lambda d: d.update(source_type="LIVE_SCRAPE"))
    mutate("wrong_currency", lambda d: d.update(currency="CNY"))
    mutate("empty_offers", lambda d: d.update(offers=[]))
    mutate("missing_offer_field", lambda d: d["offers"][0].pop("price_cents"))
    mutate("zero_price", lambda d: d["offers"][0].update(price_cents=0))
    mutate("bool_price", lambda d: d["offers"][0].update(price_cents=True))
    mutate("str_price", lambda d: d["offers"][0].update(price_cents="4599"))
    mutate("bad_rating", lambda d: d["offers"][0].update(rating=5.5))
    mutate("negative_reviews", lambda d: d["offers"][0].update(review_count=-1))
    mutate("non_bool_promo", lambda d: d["offers"][0].update(promo_flag=1))
    mutate("real_url", lambda d: d["offers"][0].update(source_ref="https://example.com/p/1"))
    mutate("wrong_origin", lambda d: d["offers"][0].update(data_origin="REAL_CRAWL"))
    mutate("bad_matched_sku", lambda d: d["offers"][0].update(matched_sku_id=123))
    mutate(
        "duplicate_offer",
        lambda d: d["offers"][1].update(offer_id=d["offers"][0]["offer_id"]),
    )
    mutate("bad_as_of", lambda d: d.update(as_of="not-a-date"))
    mutate("bad_offer_collected_at", lambda d: d["offers"][0].update(collected_at="not-a-date"))
    mutate("missing_tenant", lambda d: d.pop("tenant_id"), expected=ErrorCode.OBJECT_NOT_FOUND)
    mutate("missing_env", lambda d: d.pop("env_id"), expected=ErrorCode.OBJECT_NOT_FOUND)


# ---------------------------------------------------------------------------
# Scoring helper bands
# ---------------------------------------------------------------------------


def test_selection_constants():
    assert WEIGHTS == {"demand": 30, "competition": 25, "margin": 25, "supply": 10, "risk": 10}
    assert sum(WEIGHTS.values()) == 100
    assert DIMENSIONS == ("demand", "competition", "margin", "supply", "risk")
    assert POLICY_VERSION == "SELECTION-2027-01-v1"
    assert RECOMMENDATIONS == ("PRIORITIZE", "TEST", "WATCH", "AVOID", "INCOMPLETE")


def test_demand_score_bands_and_review_proxy():
    assert demand_score(30, 1000) == (100, False)
    assert demand_score(100, 5000) == (100, False)
    assert demand_score(15, 300) == (80, False)
    assert demand_score(5, 100) == (60, False)
    assert demand_score(1, 1) == (42, False)
    assert demand_score(1, 0) == (40, False)
    assert demand_score(0, 1000) == (75, True)
    assert demand_score(0, 300) == (60, True)
    assert demand_score(0, 100) == (45, True)
    assert demand_score(0, 10) == (30, True)
    assert demand_score(0, 1) == (15, True)
    assert demand_score(0, 0) == (0, True)


def test_competition_score_bands():
    assert competition_score(1) == 90 and competition_score(2) == 90
    assert competition_score(3) == 75 and competition_score(4) == 75
    assert competition_score(5) == 55 and competition_score(7) == 55
    assert competition_score(8) == 30 and competition_score(20) == 30


def test_margin_score_bands_including_negative():
    assert margin_score(None) is None
    assert margin_score(-1) == 10
    assert margin_score(0) == 25 and margin_score(999) == 25
    assert margin_score(1000) == 45 and margin_score(1999) == 45
    assert margin_score(2000) == 60 and margin_score(2999) == 60
    assert margin_score(3000) == 75 and margin_score(4499) == 75
    assert margin_score(4500) == 90 and margin_score(6000) == 90


def test_supply_score_requires_scored_scorecard_with_on_time_rate():
    assert supply_score(None) == (None, "NO_SCORECARD")
    assert supply_score({"status": "INSUFFICIENT_SAMPLE", "on_time_rate_bps": None}) == (
        None, "INSUFFICIENT_SAMPLE",
    )
    assert supply_score({"status": "INSUFFICIENT_TIMING", "on_time_rate_bps": None}) == (
        None, "INSUFFICIENT_TIMING",
    )
    assert supply_score({"status": "SCORED", "on_time_rate_bps": None}) == (
        None, "MISSING_ON_TIME_RATE",
    )
    assert supply_score({"status": "SCORED", "on_time_rate_bps": 9500}) == (90, None)
    assert supply_score({"status": "SCORED", "on_time_rate_bps": 9499}) == (75, None)
    assert supply_score({"status": "SCORED", "on_time_rate_bps": 9000}) == (75, None)
    assert supply_score({"status": "SCORED", "on_time_rate_bps": 8999}) == (60, None)
    assert supply_score({"status": "SCORED", "on_time_rate_bps": 8000}) == (60, None)
    assert supply_score({"status": "SCORED", "on_time_rate_bps": 7999}) == (45, None)
    assert supply_score({"status": "SCORED", "on_time_rate_bps": 7000}) == (45, None)
    assert supply_score({"status": "SCORED", "on_time_rate_bps": 6999}) == (30, None)


def test_risk_score_requires_sales_sample_and_bands_return_rate():
    assert risk_score(0, None) is None
    assert risk_score(0, 0) is None
    assert risk_score(1, None) is None
    assert risk_score(1, 0) == 90
    assert risk_score(1, 200) == 90
    assert risk_score(1, 201) == 75
    assert risk_score(1, 500) == 75
    assert risk_score(1, 501) == 55
    assert risk_score(1, 1000) == 55
    assert risk_score(1, 1001) == 30


def test_select_recommendation_thresholds():
    assert select_recommendation(None, 2500, 60) == "INCOMPLETE"
    assert select_recommendation(80, None, 60) == "INCOMPLETE"
    assert select_recommendation(80, 2500, None) == "INCOMPLETE"
    assert select_recommendation(90, 1999, 90) == "AVOID"
    assert select_recommendation(90, -100, 10) == "AVOID"
    assert select_recommendation(75, 6000, 60) == "PRIORITIZE"
    assert select_recommendation(74, 6000, 60) == "TEST"
    assert select_recommendation(75, 6000, 59) == "TEST"
    assert select_recommendation(60, 2000, 60) == "TEST"
    assert select_recommendation(59, 6000, 75) == "WATCH"
    assert select_recommendation(45, 2500, 60) == "WATCH"
    assert select_recommendation(44, 6000, 90) == "AVOID"


# ---------------------------------------------------------------------------
# build_selection_payload
# ---------------------------------------------------------------------------


def _overview():
    return {
        "warehouse_id": "WH-US-01",
        "warehouse_name": "美国合成仓",
        "window_days": 30,
        "snapshot_version": 2,
        "snapshot_hash": "h" * 64,
        "data_freshness": {
            "sales_as_of": "2026-11-25T09:00:00.000",
            "sales_window_start": "2026-10-26T09:00:00.000",
            "sales_window_end": "2026-11-25T09:00:00.000",
            "inventory_as_of": "2026-12-28T12:00:00.000",
            "supply_snapshot_version": 2,
            "supply_snapshot_hash": "h" * 64,
        },
        "products": [
            {
                "sku_id": "SKU-1001", "title": "合成商品 SKU-1001", "category": "electronics",
                "warehouse_id": "WH-US-01", "supplier_id": "SUP-01", "unit_cost_cents": 1200,
                "units_sold": 30, "returned_units": 0, "return_rate_bps": 0,
                "net_goods_revenue_cents": 100000, "data_gaps": [],
                "citations": [
                    "operations:WH-US-01:SKU-1001:sales",
                    "inventory:SKU-1001:on_hand_qty",
                ],
            },
            {
                "sku_id": "SKU-1002", "title": "合成商品 SKU-1002", "category": "apparel",
                "warehouse_id": "WH-US-01", "supplier_id": "SUP-02", "unit_cost_cents": 1800,
                "units_sold": 2, "returned_units": 0, "return_rate_bps": 0,
                "net_goods_revenue_cents": 4000, "data_gaps": [],
                "citations": [
                    "operations:WH-US-01:SKU-1002:sales",
                    "inventory:SKU-1002:on_hand_qty",
                ],
            },
        ],
        "citations": [
            "snapshot:2:supply",
            "operations:WH-US-01:sales:30d",
            "operations:WH-US-01:SKU-1001:sales",
            "inventory:SKU-1001:on_hand_qty",
            "operations:WH-US-01:SKU-1002:sales",
            "inventory:SKU-1002:on_hand_qty",
        ],
        "assumptions": ["overview assumption"],
    }


def _market_snapshot():
    def offer(oid, category, matched, price, cost, reviews, *, title="demo offer", warehouse_id="WH-US-01"):
        return {
            "offer_id": oid, "warehouse_id": warehouse_id, "platform_label": "演示平台A",
            "competitor_name": "合成竞品甲", "title": title, "category": category,
            "matched_sku_id": matched, "price_cents": price, "estimated_landed_cost_cents": cost,
            "rating": 4.5, "review_count": reviews, "promo_flag": False,
            "source_ref": f"demo://market/us/{oid.lower()}",
            "collected_at": "2026-12-27T08:00:00+08:00", "data_origin": "DEMO_SYNTHETIC",
        }

    return {
        "schema_version": "1.0", "snapshot_id": "MKT-TEST-1",
        "tenant_id": "TNT-000001", "env_id": "ENV-000001",
        "as_of": "2026-12-28T12:00:00+08:00", "collected_at": "2026-12-27T08:00:00+08:00",
        "source_type": "DEMO_PUBLIC_SNAPSHOT", "is_demo": True, "currency": "USD",
        "source_note": "合成演示市场快照",
        "offers": [
            offer("OFR-US-001", "electronics", "SKU-1001", 5000, 1100, 1000),
            offer("OFR-US-002", "electronics", "SKU-1002", 3000, 2000, 50),
            offer("OFR-US-003", "standard", None, 2599, 1700, 0, title="new candidate"),
            offer("OFR-US-004", "beauty", "SKU-1002", 3000, 2000, 600),
            offer("OFR-DE-001", "electronics", "SKU-1001", 4999, 1200, 100, warehouse_id="WH-DE-01"),
        ],
    }


def _scorecards():
    return [
        {"supplier_id": "SUP-01", "supplier_name": "合成供应商一", "status": "SCORED",
         "on_time_rate_bps": 9600},
        {"supplier_id": "SUP-02", "supplier_name": "合成供应商二", "status": "INSUFFICIENT_SAMPLE",
         "on_time_rate_bps": None},
    ]


def _build(overview=None, snapshot=None, scorecards=None):
    return build_selection_payload(
        warehouse_id="WH-US-01",
        window_days=30,
        overview=overview or _overview(),
        snapshot=snapshot or _market_snapshot(),
        scorecards=scorecards if scorecards is not None else _scorecards(),
    )


def _walk_keys(value):
    if isinstance(value, dict):
        for key, inner in value.items():
            yield key
            yield from _walk_keys(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _walk_keys(inner)


def test_selection_payload_scores_weighted_candidates_and_degrades_missing_dimensions():
    payload = _build()
    assert payload["warehouse_id"] == "WH-US-01"
    assert payload["window_days"] == 30
    assert payload["weights"] == WEIGHTS
    assert payload["snapshot"]["snapshot_id"] == "MKT-TEST-1"
    assert payload["snapshot"]["is_demo"] is True
    assert payload["snapshot"]["source_type"] == "DEMO_PUBLIC_SNAPSHOT"
    assert payload["data_freshness"]["market_as_of"] == "2026-12-28T12:00:00+08:00"
    assert payload["data_freshness"]["market_collected_at"] == "2026-12-27T08:00:00+08:00"
    assert len(payload["candidates"]) == 4  # WH-DE offer excluded
    assert [c["offer_id"] for c in payload["candidates"]] == [
        "OFR-US-001", "OFR-US-004", "OFR-US-002", "OFR-US-003",
    ]
    by_id = {c["offer_id"]: c for c in payload["candidates"]}

    full = by_id["OFR-US-001"]
    assert full["score_breakdown"] == {
        "demand": 100, "competition": 90, "margin": 90, "supply": 90, "risk": 90,
    }
    assert full["score_total"] == 93
    assert full["margin_rate_bps"] == 6400
    assert full["recommendation"] == "PRIORITIZE"
    assert full["weights_used"] == WEIGHTS
    assert full["missing_dimensions"] == []
    assert full["data_gaps"] == []
    assert full["basis"]["price_basis"] == "OWN_WINDOW_NET_AVG"
    assert full["basis"]["reference_price_cents"] == 3333
    assert full["basis"]["cost_basis"] == "SUPPLY_SKU_UNIT_COST"
    assert full["basis"]["cost_cents"] == 1200
    assert full["basis"]["supplier_scorecard_status"] == "SCORED"
    assert full["basis"]["is_matched"] is True
    assert full["reason"] if "reason" in full else True
    assert full["reasons"] and full["citations"]
    assert full["platform_label"] and full["competitor_name"] and full["currency"] == "USD"
    assert full["source_ref"] == "demo://market/us/ofr-us-001"

    second = by_id["OFR-US-004"]
    assert second["score_breakdown"]["demand"] == 50
    assert second["score_breakdown"]["competition"] == 90
    assert second["score_breakdown"]["supply"] is None
    assert second["score_total"] == 64
    assert second["recommendation"] == "AVOID"  # margin 10% < 20% floor
    assert second["missing_dimensions"] == ["supply"]
    assert second["weights_used"] == {"demand": 30, "competition": 25, "margin": 25, "risk": 10}
    assert any(g.startswith("SUPPLY_SCORECARD_INSUFFICIENT") for g in second["data_gaps"])

    b = by_id["OFR-US-002"]
    assert b["score_breakdown"] == {
        "demand": 42, "competition": 90, "margin": 45, "supply": None, "risk": 90,
    }
    assert b["score_total"] == 62  # 5535 / 90 = 61.5 -> 62
    assert b["margin_rate_bps"] == 1000
    assert b["recommendation"] == "AVOID"
    assert b["weights_used"] == {"demand": 30, "competition": 25, "margin": 25, "risk": 10}

    unmatched = by_id["OFR-US-003"]
    assert unmatched["score_breakdown"] == {
        "demand": 0, "competition": 90, "margin": 75, "supply": None, "risk": None,
    }
    assert unmatched["score_total"] == 52  # 4125 / 80 = 51.5625 -> 52
    assert unmatched["margin_rate_bps"] == 3459
    assert unmatched["recommendation"] == "WATCH"
    assert unmatched["missing_dimensions"] == ["supply", "risk"]
    assert unmatched["weights_used"] == {"demand": 30, "competition": 25, "margin": 25}
    assert unmatched["basis"]["price_basis"] == "MARKET_SNAPSHOT"
    assert unmatched["basis"]["cost_basis"] == "MARKET_ESTIMATED_LANDED_COST"
    assert unmatched["basis"]["cost_cents"] == 1700
    assert unmatched["basis"]["is_matched"] is False
    gaps = unmatched["data_gaps"]
    assert any(g.startswith("SKU_NOT_IN_WAREHOUSE") for g in gaps)
    assert any(g.startswith("NO_OWN_SALES_REVIEW_PROXY") for g in gaps)
    assert any(g.startswith("SUPPLY_SCORECARD_UNAVAILABLE") for g in gaps)
    assert any(g.startswith("NO_AFTERSALES_SAMPLE") for g in gaps)

    summary = payload["summary"]
    assert summary["candidate_count"] == 4
    assert summary["recommendation_counts"] == {
        "PRIORITIZE": 1, "TEST": 0, "WATCH": 1, "AVOID": 2, "INCOMPLETE": 0,
    }
    assert summary["low_data_count"] == 3
    assert payload["assumptions"] and payload["citations"]
    citations = set(payload["citations"])
    for c in payload["candidates"]:
        assert set(c["citations"]) <= citations
        assert f"market:MKT-TEST-1:{c['offer_id']}" in c["citations"]
        assert "market_snapshot:MKT-TEST-1:as_of" in c["citations"]
    assert "operations:WH-US-01:SKU-1001:sales" in citations
    assert "supplier:SUP-01:scorecard" in citations
    assert all(
        key not in {"change_id", "staged", "applied", "write_actions", "approval", "execution_id"}
        for key in _walk_keys(payload)
    )


def test_selection_margin_missing_cost_is_incomplete_and_never_fabricates_total():
    overview = _overview()
    overview["products"][1]["unit_cost_cents"] = None
    snapshot = _market_snapshot()
    snapshot["offers"] = [snapshot["offers"][1], snapshot["offers"][2]]
    payload = _build(overview=overview, snapshot=snapshot)
    by_id = {c["offer_id"]: c for c in payload["candidates"]}
    bad = by_id["OFR-US-002"]
    assert bad["score_breakdown"]["margin"] is None
    assert bad["score_total"] is None
    assert bad["margin_rate_bps"] is None
    assert bad["recommendation"] == "INCOMPLETE"
    assert "margin" in bad["missing_dimensions"]
    assert "margin" not in bad["weights_used"]
    assert any(g.startswith("MISSING_SKU_UNIT_COST") for g in bad["data_gaps"])
    assert payload["summary"]["recommendation_counts"]["INCOMPLETE"] == 1
    assert payload["summary"]["low_data_count"] >= 1


def test_selection_matched_sku_outside_warehouse_uses_market_fields_with_gap():
    overview = _overview()
    snapshot = _market_snapshot()
    offer = copy.deepcopy(snapshot["offers"][0])
    offer["offer_id"] = "OFR-US-010"
    offer["matched_sku_id"] = "SKU-9999"  # not in warehouse SKU map (or other warehouse)
    offer["price_cents"] = 4000
    offer["estimated_landed_cost_cents"] = 1500
    offer["review_count"] = 300
    offer["source_ref"] = "demo://market/us/ofr-us-010"
    snapshot["offers"] = [offer]
    payload = _build(overview=overview, snapshot=snapshot)
    cand = payload["candidates"][0]
    assert cand["matched_sku_id"] == "SKU-9999"
    assert cand["basis"]["is_matched"] is False
    assert cand["basis"]["cost_cents"] == 1500
    assert cand["basis"]["cost_basis"] == "MARKET_ESTIMATED_LANDED_COST"
    assert cand["basis"]["price_basis"] == "MARKET_SNAPSHOT"
    assert cand["margin_rate_bps"] == 6250
    gaps = cand["data_gaps"]
    assert any(g.startswith("SKU_NOT_IN_WAREHOUSE") and "SKU-9999" in g for g in gaps)
    assert any(g.startswith("NO_OWN_SALES_REVIEW_PROXY") for g in gaps)
    assert any(g.startswith("SUPPLY_SCORECARD_UNAVAILABLE") for g in gaps)
    assert any(g.startswith("NO_AFTERSALES_SAMPLE") for g in gaps)
    assert cand["score_breakdown"]["demand"] == 60  # review_count 300 proxy
    assert cand["score_breakdown"]["margin"] == 90  # 62.5% margin
    assert cand["score_breakdown"]["supply"] is None and cand["score_breakdown"]["risk"] is None


def test_selection_matched_sku_without_own_sales_uses_market_price_and_proxy_demand():
    overview = _overview()
    overview["products"][0].update(
        units_sold=0, returned_units=0, return_rate_bps=None, net_goods_revenue_cents=0,
    )
    snapshot = _market_snapshot()
    snapshot["offers"] = [snapshot["offers"][0]]
    payload = _build(overview=overview, snapshot=snapshot)
    cand = payload["candidates"][0]
    assert cand["basis"]["is_matched"] is True
    assert cand["basis"]["price_basis"] == "MARKET_SNAPSHOT"
    assert cand["basis"]["reference_price_cents"] == 5000
    assert cand["basis"]["cost_basis"] == "SUPPLY_SKU_UNIT_COST"
    assert cand["basis"]["cost_cents"] == 1200
    assert cand["margin_rate_bps"] == 7600
    assert cand["score_breakdown"]["demand"] == 75
    assert cand["score_breakdown"]["supply"] == 90
    assert cand["score_breakdown"]["risk"] is None
    gaps = cand["data_gaps"]
    assert any(g.startswith("NO_OWN_SALES_REVIEW_PROXY") for g in gaps)
    assert any(g.startswith("NO_AFTERSALES_SAMPLE") for g in gaps)
    assert "risk" in cand["missing_dimensions"] and "risk" not in cand["weights_used"]
