# -*- coding: utf-8 -*-
"""M0-T3 UAT-01–36 mapping freeze tests."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MAPPING = ROOT / "acceptance" / "uat_mapping.json"
CATEGORIES = {"功能链路", "隔离权限", "故障注入", "AI 质量", "RAG", "NL2SQL", "NL2Cypher", "多 Agent"}
LAYERS = {"unit", "contract", "integration", "security", "e2e", "evals"}


def _doc() -> dict:
    return json.loads(MAPPING.read_text(encoding="utf-8"))


def _live_uat29_pass() -> bool:
    path = ROOT / "evals" / "reports" / "uat_29_live_v1.json"
    if not path.is_file():
        return False
    live = json.loads(path.read_text(encoding="utf-8"))
    gate = live.get("gate", {})
    return bool(
        live.get("status") == "EXECUTED"
        and gate.get("overall") == "PASS"
        and gate.get("executed") == 40
        and gate.get("passed", 0) >= 36
        and gate.get("veto_count") == 0
    )


def test_mapping_has_36_unique_entries():
    doc = _doc()
    assert doc["version"] == "v0.3-m9-uat"
    assert doc["frozen_at"] == "2026-12-29"
    assert doc["total"] == 36
    uats = doc["uats"]
    assert len(uats) == 36
    assert [u["uat_id"] for u in uats] == [f"UAT-{i:02d}" for i in range(1, 37)]
    assert len({u["uat_id"] for u in uats}) == 36


def test_each_entry_schema_and_status_planned():
    doc = _doc()
    for u in doc["uats"]:
        assert u["requirement"]
        assert u["category"] in CATEGORIES, u["uat_id"]
        assert u["milestone"] in {f"M{i}" for i in range(10)}
        assert isinstance(u["test_layers"], list) and u["test_layers"]
        assert set(u["test_layers"]) <= LAYERS
        assert isinstance(u["eval_refs"], list)
        assert u["scenario"] and len(u["scenario"]) >= 15
        assert u["planned_test_path"].startswith("tests/")
        assert u["planned_test_path"].endswith(".py")
        assert u["evidence_path"] == f"acceptance/evidence/{u['uat_id']}.json"
        assert u["status"] in {"PLANNED", "PASSED"}, u["uat_id"]
        evidence_file = ROOT / u["evidence_path"]
        if u["status"] == "PLANNED":
            # PLANNED entries must not have fabricated evidence files.
            assert not evidence_file.exists(), u["uat_id"]
        else:
            assert evidence_file.is_file(), u["uat_id"]
            ev = json.loads(evidence_file.read_text(encoding="utf-8"))
            assert ev["uat_id"] == u["uat_id"] and ev["status"] == "PASSED"
            assert ev["command"] and ev["result"]["exit_code"] == 0
            test_path = u["planned_test_path"].split("::")[0]
            assert (ROOT / test_path).is_file(), test_path


def test_category_coverage_matches_v03_plan():
    doc = _doc()
    seen = {u["category"] for u in doc["uats"]}
    assert seen == CATEGORIES
    multi = [u for u in doc["uats"] if u["category"] == "多 Agent"]
    assert [u["uat_id"] for u in multi] == ["UAT-36"]
    for cat in ("RAG", "NL2SQL", "NL2Cypher"):
        assert sum(1 for u in doc["uats"] if u["category"] == cat) == 1
    isolation = [u for u in doc["uats"] if u["category"] == "隔离权限"]
    assert len(isolation) >= 7


def test_milestones_and_eval_refs_cover_key_stages():
    doc = _doc()
    by_id = {u["uat_id"]: u for u in doc["uats"]}
    # Hard gates / eval-heavy UATs must reference frozen datasets.
    for uat_id in ("UAT-26", "UAT-29", "UAT-33", "UAT-34", "UAT-35", "UAT-36"):
        assert by_id[uat_id]["eval_refs"], uat_id
        assert "evals" in by_id[uat_id]["test_layers"], uat_id
    assert "ANL-J-001..040" in by_id["UAT-29"]["eval_refs"]
    assert "ANL-R-001..015" in by_id["UAT-33"]["eval_refs"]
    assert "ANL-Q-001..015" in by_id["UAT-34"]["eval_refs"]
    assert "ANL-C-001..015" in by_id["UAT-35"]["eval_refs"]
    assert "MAS-001..030" in by_id["UAT-36"]["eval_refs"]
    # Security / isolation gates.
    for uat_id in ("UAT-18", "UAT-24", "UAT-25", "UAT-31", "UAT-32"):
        assert "security" in by_id[uat_id]["test_layers"], uat_id
    # M0 only freezes the mapping; evidence files empty.
    evidence_dir = ROOT / "acceptance" / "evidence"
    assert evidence_dir.is_dir()
    names = {p.name for p in evidence_dir.iterdir()}
    assert ".gitkeep" in names
    expected = {f"{u['uat_id']}.json" for u in doc["uats"] if u["status"] == "PASSED"}
    assert names - {".gitkeep"} == expected
    passed_ids = {u["uat_id"] for u in doc["uats"] if u["status"] == "PASSED"}
    assert {"UAT-20", "UAT-23", "UAT-30", "UAT-31", "UAT-32", "UAT-35", "UAT-36"} <= passed_ids
    assert {"UAT-26", "UAT-28"} <= passed_ids
    assert {u["status"] for u in doc["uats"] if u["uat_id"] in {"UAT-20", "UAT-23", "UAT-31", "UAT-35"}} == {"PASSED"}
    by_id = {u["uat_id"]: u for u in doc["uats"]}
    if _live_uat29_pass():
        assert len(passed_ids) == 36, len(passed_ids)
        assert {u["uat_id"] for u in doc["uats"] if u["status"] == "PLANNED"} == set()
        assert by_id["UAT-29"]["status"] == "PASSED"
        assert by_id["UAT-29"].get("executed_command") and by_id["UAT-29"].get("verified_at") == "2026-12-29"
    else:
        assert len(passed_ids) == 35, len(passed_ids)
        assert {u["uat_id"] for u in doc["uats"] if u["status"] == "PLANNED"} == {"UAT-29"}
        assert by_id["UAT-29"]["status"] == "PLANNED"
        blocked = json.loads((ROOT / "evals" / "reports" / "uat_29_live_blocked.json").read_text(encoding="utf-8"))
        assert blocked["status"] == "BLOCKED" and blocked["cases_total"] == 40 and blocked["executed"] == 0
    for uat_id in ("UAT-26", "UAT-28"):
        assert by_id[uat_id].get("executed_command") and by_id[uat_id].get("verified_at") == "2026-12-29", uat_id