# -*- coding: utf-8 -*-
"""M22 contract: product selection response shape, score invariants and demo/read-only guarantees."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.api.main import create_app
from app.rules.product_selection import DIMENSIONS, RECOMMENDATIONS, WEIGHTS

H_2001 = {"X-Tenant-Id": "TNT-000001", "X-Environment-Id": "ENV-000001", "X-User-Id": "U-2001"}

TOP_KEYS = {
    "warehouse_id", "window_days", "policy_version", "weights", "snapshot", "summary",
    "candidates", "data_freshness", "assumptions", "citations",
}
SNAPSHOT_KEYS = {
    "snapshot_id", "as_of", "collected_at", "source_type", "is_demo", "source_note", "currency",
}
SUMMARY_KEYS = {"candidate_count", "recommendation_counts", "low_data_count"}
CANDIDATE_KEYS = {
    "offer_id", "platform_label", "competitor_name", "title", "category", "matched_sku_id",
    "price_cents", "currency", "rating", "review_count", "recommendation", "score_total",
    "score_breakdown", "weights_used", "missing_dimensions", "margin_rate_bps", "data_gaps",
    "reasons", "citations", "basis",
}
FORBIDDEN_WRITE_KEYS = {
    "change_id", "staged", "applied", "write_actions", "approval", "purchase_order",
    "shipping_order", "execution_id", "mutation_receipt",
}


def _walk_keys(value):
    if isinstance(value, dict):
        for key, inner in value.items():
            yield key
            yield from _walk_keys(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _walk_keys(inner)


def test_selection_contract(topology, m4_env):
    client = TestClient(create_app(
        database=topology["intel"]["test_name"], control_database=m4_env["control_db"],
    ))
    resp = client.get("/api/v1/operations/selection?warehouse_id=WH-US-01&window_days=30", headers=H_2001)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert TOP_KEYS <= set(body.keys())
    assert body["warehouse_id"] == "WH-US-01" and body["window_days"] == 30
    assert body["weights"] == WEIGHTS
    assert body["policy_version"] == "SELECTION-2027-01-v1"
    assert SNAPSHOT_KEYS <= set(body["snapshot"].keys())
    assert body["snapshot"]["is_demo"] is True
    assert body["snapshot"]["source_type"] == "DEMO_PUBLIC_SNAPSHOT"
    assert "合成演示" in body["snapshot"]["source_note"]
    assert SUMMARY_KEYS <= set(body["summary"].keys())
    assert body["summary"]["recommendation_counts"].keys() == set(RECOMMENDATIONS)
    assert isinstance(body["data_freshness"], dict)
    assert body["data_freshness"]["market_as_of"] == body["snapshot"]["as_of"]
    assert isinstance(body["assumptions"], list) and body["assumptions"]
    assert any("不构成自动改价" in a or "不构成自动" in a for a in body["assumptions"])
    citations = body["citations"]
    assert isinstance(citations, list) and citations
    assert all(isinstance(c, str) and c for c in citations) and len(citations) == len(set(citations))

    candidates = body["candidates"]
    assert isinstance(candidates, list) and candidates
    assert body["summary"]["candidate_count"] == len(candidates)
    assert sum(body["summary"]["recommendation_counts"].values()) == len(candidates)
    assert body["summary"]["low_data_count"] == sum(
        1 for c in candidates if c["score_total"] is None or c["missing_dimensions"]
    )
    sorted_keys = []
    for c in candidates:
        assert CANDIDATE_KEYS <= set(c.keys())
        assert isinstance(c["offer_id"], str) and c["offer_id"]
        assert c["currency"] == "USD"
        assert isinstance(c["price_cents"], int) and c["price_cents"] > 0
        assert isinstance(c["review_count"], int) and c["review_count"] >= 0
        assert isinstance(c["promo_flag"], bool)
        assert c["data_origin"] == "DEMO_SYNTHETIC"
        assert c["source_ref"].startswith("demo://") and "http" not in c["source_ref"]
        assert c["recommendation"] in RECOMMENDATIONS
        assert set(c["score_breakdown"].keys()) == set(DIMENSIONS)
        for dim, score in c["score_breakdown"].items():
            assert score is None or (isinstance(score, int) and 0 <= score <= 100), (dim, score)
        assert c["missing_dimensions"] == [d for d in DIMENSIONS if c["score_breakdown"][d] is None]
        assert c["weights_used"] == {
            d: WEIGHTS[d] for d in DIMENSIONS if c["score_breakdown"][d] is not None
        }
        if c["score_breakdown"]["margin"] is None:
            assert c["score_total"] is None and c["recommendation"] == "INCOMPLETE"
        if c["score_total"] is None:
            assert c["recommendation"] == "INCOMPLETE"
        else:
            assert isinstance(c["score_total"], int) and 0 <= c["score_total"] <= 100
        if c["recommendation"] in {"PRIORITIZE", "TEST", "WATCH"}:
            assert c["score_total"] is not None and c["margin_rate_bps"] is not None
            assert c["margin_rate_bps"] >= 2000
        assert isinstance(c["data_gaps"], list) and all(isinstance(g, str) for g in c["data_gaps"])
        assert isinstance(c["reasons"], list) and len(c["reasons"]) == 5
        assert isinstance(c["citations"], list) and c["citations"]
        assert set(c["citations"]) <= set(citations)
        basis = c["basis"]
        assert basis["price_basis"] in {"OWN_WINDOW_NET_AVG", "MARKET_SNAPSHOT"}
        assert basis["cost_basis"] in {"SUPPLY_SKU_UNIT_COST", "MARKET_ESTIMATED_LANDED_COST"}
        if basis["is_matched"]:
            assert c["matched_sku_id"] is not None
            assert basis["cost_basis"] == "SUPPLY_SKU_UNIT_COST"
        else:
            assert basis["cost_basis"] == "MARKET_ESTIMATED_LANDED_COST"
        sorted_keys.append((
            0 if c["score_total"] is not None else 1,
            -(c["score_total"] if c["score_total"] is not None else 0),
            0 if c["margin_rate_bps"] is not None else 1,
            -(c["margin_rate_bps"] if c["margin_rate_bps"] is not None else 0),
            c["offer_id"],
        ))
    assert sorted_keys == sorted(sorted_keys)
    assert all(key not in FORBIDDEN_WRITE_KEYS for key in _walk_keys(body))
