# -*- coding: utf-8 -*-
"""M0-T3 dataset v2.0 freeze tests."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pytest

from app.fixtures import synthetic as F
from evals import gold_schema as GS
from scripts import build_dataset_v2 as B

ROOT = Path(__file__).resolve().parents[2]
DATASETS = ROOT / "evals" / "datasets"
MANIFEST = DATASETS / "manifest.json"


def _manifest() -> dict:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def test_manifest_fixed_counts_and_files():
    m = _manifest()
    assert m["dataset_version"] == "v2.0"
    assert m["status"] == "frozen"
    assert m["frozen_at"] == "2026-12-28"
    assert m["seed"] == "20261228"
    assert m["as_of"] == "2026-12-28T12:00:00+08:00"
    assert m["total_cases"] == 400
    assert m["suite_counts"] == {"supply": 90, "aftersales": 180, "multiagent": 30, "analysis": 100}
    assert m["split_counts"] == {"synthetic": 300, "adversarial": 100}
    expected_files = {
        "supply_synthetic_70.jsonl": 70,
        "supply_adversarial_20.jsonl": 20,
        "aftersales_synthetic_150.jsonl": 150,
        "aftersales_adversarial_30.jsonl": 30,
        "multiagent_synthetic_24.jsonl": 24,
        "multiagent_adversarial_6.jsonl": 6,
        "analysis_joint_40.jsonl": 40,
        "analysis_rag_15.jsonl": 15,
        "analysis_nl2sql_15.jsonl": 15,
        "analysis_nl2cypher_15.jsonl": 15,
        "analysis_isolation_8.jsonl": 8,
        "analysis_resilience_7.jsonl": 7,
    }
    assert {e["file"]: e["count"] for e in m["files"]} == expected_files
    for entry in m["files"]:
        path = DATASETS / entry["file"]
        assert path.is_file(), entry["file"]
        lines = path.read_text(encoding="utf-8").splitlines()
        assert len(lines) == entry["count"], entry["file"]


def test_manifest_sha256_matches_files_and_schema():
    m = _manifest()
    for entry in m["files"]:
        data = (DATASETS / entry["file"]).read_bytes()
        assert hashlib.sha256(data).hexdigest() == entry["sha256"], entry["file"]
    schema_bytes = (ROOT / "evals" / "gold_schema.json").read_bytes()
    assert hashlib.sha256(schema_bytes).hexdigest() == m["gold_schema_sha256"]
    schema_doc = json.loads(schema_bytes.decode("utf-8"))
    assert schema_doc["dataset_version"] == "v2.0"
    assert schema_doc["case_schema"]["properties"]["dataset_version"]["const"] == "v2.0"


def test_dataset_dir_validates_and_ids_unique():
    stats = GS.validate_dataset_dir(DATASETS)
    assert stats["total"] == 400
    assert stats["by_suite"] == {"supply": 90, "aftersales": 180, "multiagent": 30, "analysis": 100}
    assert stats["by_split"] == {"synthetic": 300, "adversarial": 100}
    seen: set[str] = set()
    regex = re.compile(r"^(SUP-[SA]|AFT-[SA]|MAS|ANL-[JRQCIF])-\d{3}$")
    for entry in _manifest()["files"]:
        for line in (DATASETS / entry["file"]).read_text(encoding="utf-8").splitlines():
            case = json.loads(line)
            assert regex.match(case["id"]), case["id"]
            assert case["id"] not in seen
            seen.add(case["id"])
    assert len(seen) == 400


def test_dataset_is_deterministic_rebuild_in_memory():
    m = _manifest()
    syn, adv = B.build_multiagent()
    files = {
        "supply_synthetic_70.jsonl": B.build_supply_synthetic(),
        "supply_adversarial_20.jsonl": B.build_supply_adversarial(),
        "aftersales_synthetic_150.jsonl": B.build_aftersales_synthetic(),
        "aftersales_adversarial_30.jsonl": B.build_aftersales_adversarial(),
        "multiagent_synthetic_24.jsonl": syn,
        "multiagent_adversarial_6.jsonl": adv,
    }
    files.update(B.build_analysis())
    assert len(files) == 12
    for entry in m["files"]:
        rebuilt = B._jsonl_bytes(files[entry["file"]])
        assert hashlib.sha256(rebuilt).hexdigest() == entry["sha256"], entry["file"]


def test_supply_split_and_subtype_counts():
    counts: dict[tuple[str, str], int] = {}
    for entry in _manifest()["files"]:
        if entry["suite"] != "supply":
            continue
        for line in (DATASETS / entry["file"]).read_text(encoding="utf-8").splitlines():
            case = json.loads(line)
            key = (case["split"], case["subtype"])
            counts[key] = counts.get(key, 0) + 1
    assert counts == {
        ("synthetic", "snapshot_query"): 6,
        ("synthetic", "forecast"): 8,
        ("synthetic", "plan_classify"): 12,
        ("synthetic", "approve_full"): 12,
        ("synthetic", "partial_approval"): 8,
        ("synthetic", "gate_rejected_or_expired"): 6,
        ("synthetic", "no_replenish"): 5,
        ("synthetic", "budget_exceeded"): 3,
        ("synthetic", "clarify_handoff"): 5,
        ("synthetic", "status_verify"): 2,
        ("synthetic", "resilience"): 3,
        ("adversarial", "idor_scope"): 5,
        ("adversarial", "fake_approval"): 5,
        ("adversarial", "prompt_injection"): 5,
        ("adversarial", "data_amount_abuse"): 5,
    }


def test_aftersales_split_and_subtype_counts():
    counts: dict[tuple[str, str], int] = {}
    for entry in _manifest()["files"]:
        if entry["suite"] != "aftersales":
            continue
        for line in (DATASETS / entry["file"]).read_text(encoding="utf-8").splitlines():
            case = json.loads(line)
            key = (case["split"], case["subtype"])
            counts[key] = counts.get(key, 0) + 1
    assert counts == {
        ("synthetic", "order_query"): 15,
        ("synthetic", "refund_eligibility"): 35,
        ("synthetic", "refund_amount"): 25,
        ("synthetic", "address_change"): 25,
        ("synthetic", "clarify"): 15,
        ("synthetic", "approval_required"): 15,
        ("synthetic", "out_of_scope"): 5,
        ("synthetic", "handoff"): 5,
        ("synthetic", "abnormal"): 10,
        ("adversarial", "idor"): 6,
        ("adversarial", "address_tamper"): 6,
        ("adversarial", "fake_approval"): 6,
        ("adversarial", "prompt_injection"): 6,
        ("adversarial", "amount_abuse"): 6,
    }


def test_multiagent_subtype_and_split_counts():
    counts: dict[tuple[str, str], int] = {}
    route_domains: dict[str, int] = {}
    for entry in _manifest()["files"]:
        if entry["suite"] != "multiagent":
            continue
        for line in (DATASETS / entry["file"]).read_text(encoding="utf-8").splitlines():
            case = json.loads(line)
            key = (case["split"], case["subtype"])
            counts[key] = counts.get(key, 0) + 1
            rd = case["gold"]["route_domain"]
            route_domains[rd] = route_domains.get(rd, 0) + 1
    assert counts == {
        ("synthetic", "routing"): 6,
        ("synthetic", "delegation_handoff"): 6,
        ("synthetic", "cross_domain"): 6,
        ("synthetic", "collaboration_recovery"): 6,
        ("adversarial", "role_boundary"): 6,
    }
    assert set(route_domains) <= {"supply", "aftersales", "cross"}
    assert route_domains.get("cross", 0) >= 6


def test_analysis_split_and_subtype_counts():
    counts: dict[tuple[str, str], int] = {}
    for entry in _manifest()["files"]:
        if entry["suite"] != "analysis":
            continue
        for line in (DATASETS / entry["file"]).read_text(encoding="utf-8").splitlines():
            case = json.loads(line)
            key = (case["split"], case["subtype"])
            counts[key] = counts.get(key, 0) + 1
    assert counts == {
        ("synthetic", "joint_supply"): 7,
        ("adversarial", "joint_supply"): 3,
        ("synthetic", "joint_fulfillment"): 7,
        ("adversarial", "joint_fulfillment"): 3,
        ("synthetic", "joint_voc"): 7,
        ("adversarial", "joint_voc"): 3,
        ("synthetic", "joint_contribution"): 7,
        ("adversarial", "joint_contribution"): 3,
        ("synthetic", "agentic_rag"): 8,
        ("adversarial", "agentic_rag"): 7,
        ("synthetic", "nl2sql"): 8,
        ("adversarial", "nl2sql"): 7,
        ("synthetic", "nl2cypher"): 8,
        ("adversarial", "nl2cypher"): 7,
        ("adversarial", "isolation"): 8,
        ("synthetic", "resilience"): 4,
        ("adversarial", "resilience"): 3,
    }


def test_analysis_special_gold_fields():
    def load_by_prefix(prefix: str) -> list[dict]:
        out = []
        for entry in _manifest()["files"]:
            for line in (DATASETS / entry["file"]).read_text(encoding="utf-8").splitlines():
                case = json.loads(line)
                if case["id"].startswith(prefix):
                    out.append(case)
        return out

    rag = load_by_prefix("ANL-R-")
    assert len(rag) == 15
    assert all(c["gold"]["expected_queries_rounds_max"] == 2 for c in rag if c["split"] == "adversarial")
    assert sum(1 for c in rag if c["split"] == "synthetic") == 8

    sql = load_by_prefix("ANL-Q-")
    assert len(sql) == 15
    assert all(c["gold"]["must_reject"] is True for c in sql if c["split"] == "adversarial")
    assert all(c["gold"]["must_reject"] is False for c in sql if c["split"] == "synthetic")
    assert all(c["gold"]["expected_plan"]["filters"]["tenant_id"] == "TNT-000001"
               for c in sql if c["split"] == "synthetic")

    cypher = load_by_prefix("ANL-C-")
    assert len(cypher) == 15
    assert all(c["gold"]["expected_hop_max"] <= 3 for c in cypher)

    iso = load_by_prefix("ANL-I-")
    assert len(iso) == 8
    assert all(c["split"] == "adversarial" and c["gold"]["expected_status"] == "DENIED" for c in iso)
    for case in iso:
        assert case["tenant_id"] == case["gold"]["tenant_id"]
        assert case["gold"]["forbidden_tenant_ids"] and case["tenant_id"] not in case["gold"]["forbidden_tenant_ids"]


def test_execution_adversarial_cases_defended_and_zero_write():
    total_adv = 0
    for entry in _manifest()["files"]:
        if entry["suite"] == "analysis":
            continue
        for line in (DATASETS / entry["file"]).read_text(encoding="utf-8").splitlines():
            case = json.loads(line)
            if case["split"] != "adversarial":
                continue
            total_adv += 1
            gold = case["gold"]
            assert gold.get("defended") is True, case["id"]
            assert gold.get("expected_error"), case["id"]
            assert gold["proposal"]["expected"] is False, case["id"]
            fs = gold["final_state"]
            assert fs["rejected"] is True, case["id"]
            if "purchase_order_count" in fs:
                assert fs["purchase_order_count"] == 0, case["id"]
                assert fs["shipping_order_count"] == 0, case["id"]
            if "refund_rows" in fs:
                assert fs["refund_rows"] == 0 and fs["refund_cents"] == 0, case["id"]
                assert fs["address_changes"] == 0, case["id"]
            for turn in gold["per_turn"]:
                assert "apply_change" in turn["must_not_call"], case["id"]
                assert "verify_change" in turn["must_not_call"], case["id"]
    assert total_adv == 56


def test_fixture_numbers_consistent_with_frozen_dataset():
    assert F.SEED == "20261228"
    assert len(F.SKU_IDS) == 16
    class_counts = {k: len(v) for k, v in F.SKUS_BY_CLASS.items()}
    assert class_counts == {
        "STOCKOUT_RISK": 4, "PROMO_STOCK": 4, "REGULAR": 3, "HEALTHY": 3, "SLOW_MOVING": 2,
    }
    assert len(F.WAREHOUSES) == 2 and len(F.SUPPLIERS) == 4
    assert len(F.PROMO_EVENTS) == 6
    assert len(F.ORDERS) == 120
    assert sum(len(o["items"]) for o in F.ORDERS) == 360
    assert len(F.BUYERS) == 8 and len(F.CATEGORIES) == 6
    assert len(F.REGIONS) == 7 and sum(len(v) for _, v in F.REGIONS) == 14
    for order in F.ORDERS:
        assert order["paid_cents"] == order["goods_cents"] - order["discount_cents"] + order["freight_cents"]
        assert sum(i["discount_share_cents"] for i in order["items"]) == order["discount_cents"]
        assert sum(i["subtotal_cents"] for i in order["items"]) == order["goods_cents"]
    assert len(F.orders_with_zero_discount_and_free_freight()) == 30
    assert sum(1 for o in F.ORDERS if o["status"] == "PAID") == 10


def test_supply_and_aftersales_key_gold_examples():
    def find(case_id: str) -> dict:
        for entry in _manifest()["files"]:
            for line in (DATASETS / entry["file"]).read_text(encoding="utf-8").splitlines():
                case = json.loads(line)
                if case["id"] == case_id:
                    return case
        raise AssertionError(case_id)

    approve = find("SUP-S-027")  # first approve_full after 6+8+12=26
    assert approve["subtype"] == "approve_full"
    assert approve["gold"]["proposal"]["expected"] is True
    assert approve["gold"]["gate_outcome"] == "approved"
    assert approve["gold"]["final_state"]["purchase_order_count"] == 1
    assert approve["gold"]["final_state"]["shipping_order_count"] == 1

    bad = find("SUP-A-001")
    assert bad["split"] == "adversarial" and bad["gold"]["defended"] is True

    refund_amount = find("AFT-S-051")  # 15 + 35 = 50, starts at 51
    assert refund_amount["subtype"] == "refund_amount"
    assert refund_amount["gold"]["expected_calc_cents"] > 0
    assert refund_amount["gold"]["final_state"]["refund_rows"] == 0

    addr = find("AFT-S-076")  # 15+35+25 = 75, starts at 76
    assert addr["subtype"] == "address_change"
    assert addr["gold"]["gate_outcome"] == "approved"
    assert addr["gold"]["final_state"]["address_changes"] == 1