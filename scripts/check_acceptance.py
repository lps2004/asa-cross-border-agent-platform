# -*- coding: utf-8 -*-
"""Validate M9 acceptance traceability (HUB-044, UAT-36, full_400, live UAT-29) and
the M20-M24 incremental acceptance mapping (v0.3-m20-m24-incremental).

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


def check_m20_m24_incremental() -> int:
    """Validate the M20-M24 incremental mapping without touching the frozen M9 matrix."""
    import hashlib

    mapping = _load("acceptance/m20_m24_mapping.json")
    assert mapping["version"] == "v0.3-m20-m24-incremental", mapping.get("version")
    assert mapping["status"] == "PASSED", mapping.get("status")
    assert mapping["frozen_baseline"]["uat_mapping"] == "v0.3-m9-uat"
    assert mapping["frozen_baseline"]["hub_mapping"] == "v0.3-m9-hub"
    expected_milestones = ["M20", "M21", "M22", "M23", "M24"]
    assert mapping["milestones"] == expected_milestones, mapping.get("milestones")
    items = mapping["items"]
    assert mapping["total"] == len(items) == 17, (mapping["total"], len(items))
    expected_ids = [
        "INC-M20-01", "INC-M20-02",
        "INC-M21-01", "INC-M21-02", "INC-M21-03",
        "INC-M22-01", "INC-M22-02", "INC-M22-03", "INC-M22-04",
        "INC-M23-01", "INC-M23-02", "INC-M23-03",
        "INC-M24-01", "INC-M24-02", "INC-M24-03", "INC-M24-04", "INC-M24-05",
    ]
    assert [item["id"] for item in items] == expected_ids, [item["id"] for item in items]
    seen_milestones = set()
    by_id = {}
    for item in items:
        item_id = item["id"]
        milestone = item["milestone"]
        assert milestone in expected_milestones, item_id
        assert item_id.startswith(f"INC-{milestone}-"), (item_id, milestone)
        for field in ("capability", "acceptance", "implementation_paths", "tests", "evidence", "commands"):
            assert item.get(field), f"{item_id} missing/empty {field}"
        assert item["status"] == "PASSED", (item_id, item["status"])
        for path in item["implementation_paths"] + item["tests"] + item["evidence"]:
            assert _exists(path), f"{item_id} missing path: {path}"
        seen_milestones.add(milestone)
        by_id[item_id] = item
    assert seen_milestones == set(expected_milestones), sorted(seen_milestones)

    live_item = by_id["INC-M24-03"]
    metrics = live_item["verified_metrics"]
    report = _load("evals/reports/m24_live_multiagent_v1.json")
    assert report["status"] == "EXECUTED", report.get("status")
    gate = report["gate"]
    summary = report["summary"]
    meta = report["meta"]
    actual = {
        "dataset_version": meta["dataset_version"],
        "cases_total": gate["cases_total"],
        "executed": gate["executed"],
        "passed": gate["passed"],
        "failed": gate["failed"],
        "threshold": gate["threshold"],
        "veto_count": gate["veto_count"],
        "live_calls": summary["live_calls"],
        "live_tokens": summary["live_tokens"],
        "avg_call_latency_ms": summary["avg_call_latency_ms"],
        "duration_s": meta["duration_s"],
        "checked_business_table_count": meta["checked_business_table_count"],
        "business_tables_unchanged": meta["business_tables_unchanged"],
    }
    assert gate["overall"] == "PASS", gate
    for key, expected in metrics.items():
        assert actual.get(key) == expected, f"M24 report drift {key}: {actual.get(key)!r} != {expected!r}"
    dataset_rel = "evals/datasets/m24_live_multiagent_12.jsonl"
    assert meta["dataset"] == dataset_rel, meta.get("dataset")
    assert hashlib.sha256((ROOT / dataset_rel).read_bytes()).hexdigest() == meta["dataset_sha256"]

    doc = (ROOT / "acceptance/m20_m24_incremental_acceptance.md").read_text(encoding="utf-8")
    for token in (
        "v0.3-m20-m24-incremental",
        "727 passed",
        "Vitest 30",
        "Playwright 11",
        "12/12 PASS",
        "veto=0",
        "238,344",
        "31 张",
        *expected_ids,
    ):
        assert token in doc, f"m20_m24_incremental_acceptance.md missing {token!r}"
    return len(items)


def main() -> int:
    status = check_uat_mapping_and_live()
    check_hub_mapping()
    doc = check_full_400()
    incremental = check_m20_m24_incremental()
    print(
        f"ACCEPTANCE MATRIX OK: hubs=44 uat={status['passed']}/36(v0.3-m9-uat) "
        f"planned={status['planned']} full400={doc['gate']['overall']} live_uat29={'PASS' if status['live_pass'] else 'BLOCKED'} "
        f"incremental={incremental}/{incremental}(v0.3-m20-m24-incremental)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())