# -*- coding: utf-8 -*-
"""Validate M9 acceptance traceability: HUB-001..044, UAT-01..36, full_400, live UAT-29.

Run: python scripts/check_acceptance.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _load(rel: str):
    path = ROOT / rel
    if not path.is_file():
        raise AssertionError(f"missing required acceptance file: {rel}")
    return json.loads(path.read_text(encoding="utf-8"))


def _exists(rel: str) -> bool:
    return (ROOT / rel).is_file()


def check_hub_mapping() -> None:
    doc = _load("acceptance/hub_mapping.json")
    assert doc["version"] == "v0.3-m9-hub", doc["version"]
    assert doc["total"] == 44 and len(doc["hubs"]) == 44
    hubs = doc["hubs"]
    assert [h["hub_id"] for h in hubs] == [f"HUB-{i:03d}" for i in range(1, 45)]
    assert len({h["hub_id"] for h in hubs}) == 44
    uat_doc = _load("acceptance/uat_mapping.json")
    uat_by_id = {u["uat_id"]: u for u in uat_doc["uats"]}
    for h in hubs:
        for field in ("requirement", "implementation_paths", "tests", "uat_ids", "status", "evidence"):
            assert h.get(field), f"{h['hub_id']} missing/empty {field}"
        assert h["status"] in {"PASSED", "IN_PROGRESS", "IMPLEMENTED"}, (h["hub_id"], h["status"])
        for path in h["implementation_paths"] + h["tests"]:
            assert _exists(path), f"{h['hub_id']} missing path: {path}"
        assert h["uat_ids"], f"{h['hub_id']} has no UAT"
        for uid in h["uat_ids"]:
            assert uid in uat_by_id, f"{h['hub_id']} unknown UAT {uid}"
        for ev in h["evidence"]:
            assert ev.startswith("acceptance/evidence/") or ev.startswith("evals/reports/"), (h["hub_id"], ev)
            assert _exists(ev), f"{h['hub_id']} missing evidence: {ev}"
        if all(uat_by_id[uid]["status"] == "PASSED" for uid in h["uat_ids"]):
            assert h["status"] == "PASSED", h["hub_id"]
        elif any(uat_by_id[uid]["status"] == "PLANNED" for uid in h["uat_ids"]):
            assert h["status"] == "IN_PROGRESS", h["hub_id"]


def check_uat_mapping_and_live() -> dict:
    mapping = _load("acceptance/uat_mapping.json")
    assert mapping["version"] == "v0.3-m9-uat", mapping["version"]
    assert mapping["total"] == 36 and len(mapping["uats"]) == 36
    assert [u["uat_id"] for u in mapping["uats"]] == [f"UAT-{i:02d}" for i in range(1, 37)]
    live_path = ROOT / "evals/reports/uat_29_live_v1.json"
    live_pass = False
    if live_path.is_file():
        live = json.loads(live_path.read_text(encoding="utf-8"))
        if live.get("status") == "EXECUTED" and (live.get("gate") or {}).get("overall") == "PASS":
            assert live["gate"]["passed"] >= 36 and live["gate"].get("veto_count") == 0, live["gate"]
            live_pass = True
    passed = set()
    planned = set()
    for u in mapping["uats"]:
        assert u["status"] in {"PLANNED", "PASSED"}, u["uat_id"]
        ev = ROOT / u["evidence_path"]
        if u["status"] == "PASSED":
            passed.add(u["uat_id"])
            assert ev.is_file(), f"missing evidence: {u['evidence_path']}"
            evidence = json.loads(ev.read_text(encoding="utf-8"))
            assert evidence["uat_id"] == u["uat_id"] and evidence["status"] == "PASSED"
            assert evidence["command"] and evidence["result"]["exit_code"] == 0, u["uat_id"]
            assert u.get("executed_command") == evidence["command"], u["uat_id"]
            assert u.get("verified_at"), u["uat_id"]
            if u["uat_id"] in {"UAT-26", "UAT-28", "UAT-29"}:
                assert u["verified_at"] == "2026-12-29", u["uat_id"]
            assert (ROOT / u["planned_test_path"].split("::")[0]).is_file(), u["uat_id"]
        else:
            planned.add(u["uat_id"])
            assert not ev.exists(), f"fabricated evidence for PLANNED {u['uat_id']}"
    by_id = {u["uat_id"]: u for u in mapping["uats"]}
    for uid in ("UAT-26", "UAT-28"):
        assert uid in passed, uid
    if live_pass:
        assert passed == {f"UAT-{i:02d}" for i in range(1, 37)}, sorted(set(f"UAT-{i:02d}" for i in range(1, 37)) - passed)
        assert planned == set(), planned
        assert by_id["UAT-29"]["status"] == "PASSED"
        assert _exists("acceptance/evidence/UAT-29.json")
        assert _exists("evals/reports/uat_29_live_v1.json")
    else:
        blocked_path = ROOT / "evals/reports/uat_29_live_blocked.json"
        assert blocked_path.is_file(), "live report missing and blocked envelope missing"
        blocked = json.loads(blocked_path.read_text(encoding="utf-8"))
        assert blocked["status"] == "BLOCKED" and blocked["reason"] == "MISSING_ENV_ASA_LLM_API_KEY"
        assert by_id["UAT-29"]["status"] == "PLANNED"
        assert planned == {"UAT-29"}, planned
        assert len(passed) == 35
        assert not _exists("acceptance/evidence/UAT-29.json")
    evidence_files = {p.name for p in (ROOT / "acceptance/evidence").iterdir()}
    assert evidence_files == {".gitkeep"} | {f"{uid}.json" for uid in passed}, sorted(evidence_files)
    return {"live_pass": live_pass, "passed": len(passed), "planned": sorted(planned)}


def check_full_400() -> dict:
    from evals.acceptance_summary import build_summary

    doc = _load("evals/reports/full_400_v1.json")
    fresh = build_summary()
    assert doc["summary"] == fresh["summary"], "full_400 summary drift; regenerate with python -m evals.acceptance_summary"
    assert doc["gate"] == fresh["gate"], "full_400 gate drift"
    assert doc["gate"]["overall"] == "PASS"
    assert doc["summary"]["hard_gates_all_zero"] is True
    assert doc["summary"]["rule_scripted_coverage"]["executed"] == 400
    assert doc["summary"]["rule_scripted_coverage"]["gold_passed_display_only"] == 319
    assert doc["summary"]["analysis"]["historical_gold_failed_display_only"] == 81
    assert _exists("evals/reports/full_400_v1.md")
    return doc


def main() -> int:
    status = check_uat_mapping_and_live()
    check_hub_mapping()
    doc = check_full_400()
    print(
        f"ACCEPTANCE MATRIX OK: hubs=44 uat={status['passed']}/36(v0.3-m9-uat) "
        f"planned={status['planned']} full400={doc['gate']['overall']} live_uat29={'PASS' if status['live_pass'] else 'BLOCKED'}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())