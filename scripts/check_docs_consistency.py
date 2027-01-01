# -*- coding: utf-8 -*-
"""v0.3 documentation/dataset/mapping consistency gate (M0).

Run: python scripts/check_docs_consistency.py
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evals import gold_schema as GS  # noqa: E402

REQUIRED_DOCS = [
    "README.md",
    "docs/01_立项说明书.md",
    "docs/02_需求规格说明书.md",
    "docs/03_架构设计说明书.md",
    "docs/04_数据库设计说明书.md",
    "docs/05_评测方案.md",
    "docs/06_实施计划与里程碑.md",
    "docs/07_决策记录与评审清单.md",
    "docs/08_学习包功能对标与吸收清单.md",
    "docs/09_大厂架构调研与对标.md",
    "docs/10_v0.3_全功能平台重构蓝图.md",
    "docs/11_工作台手工验收清单.md",
    "docs/12_演示脚本.md",
    "docs/13_面试材料.md",
    "docs/14_简历项目条目与面试速记.md",
    "docs/15_版本演进与冻结基线.md",
]


def _read(rel: str) -> str:
    path = ROOT / rel
    if not path.is_file():
        raise SystemExit(f"MISSING: {rel}")
    return path.read_text(encoding="utf-8")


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


def _m9_uat_passed_count() -> int:
    mapping = json.loads((ROOT / "acceptance" / "uat_mapping.json").read_text(encoding="utf-8"))
    return sum(1 for u in mapping["uats"] if u["status"] == "PASSED")


def check_docs_exist_and_key_facts() -> None:
    for rel in REQUIRED_DOCS:
        _read(rel)
    readme = _read("README.md")
    passed_count = _m9_uat_passed_count()
    for token in (
        "v0.3", "400 条", "95 表 / 1 视图 / 29 触发器", "SP-2027-03-v4", "TNT-000001", "TNT-000002",
        "M0–M9", f"{passed_count}/36", "Neo4j", "NL2Cypher", "v0.3-m9-uat",
        "full_400_v1", "uat_29_live", "verify_all", "备份恢复", "UAT-26", "UAT-28", "UAT-29",
        "409 passed", "523 passed", "539 passed", "554 passed", "573 passed",
        "M0–M19", "M0–M20", "M0–M21", "SP-2027-04-v5",
        "M20 采购履约", "采购履约", "GET /api/v1/procurement/overview", "seed_demo_procurement.py",
        "Vitest 14", "Playwright 8", "Vitest 16", "Playwright 9",
        "M21 执行前预演", "执行前预演", "Agent 补货规划", "REPLENISHMENT_PLAN",
        "M22 主流经营视图", "M0–M22", "选品评估", "GET /api/v1/operations/overview",
        "GET /api/v1/operations/selection", "SELECTION-2027-01-v1", "MKT-DEMO-2026-12-28-01",
        "工具总数 28", "READ 18", "Vitest 18", "Vitest 19", "Playwright 10", "616 passed",
        "GET /api/v1/changes/{change_id}/preview", "writes_performed",
        "M17 工程收口", "M18 认证/可靠性/评测补强", "compose.yaml",
        "check_invariants.py", "GET /metrics", "Idempotency-Key", "outbox_events", "redteam_16",
        "M0–M23", "M23 竞品差异与调整建议", "COMPETITOR-2027-01-v1", "competitor-diff",
        "OWN-DEMO-2026-12-28-01", "COMPETITOR_DIFF", "工具总数 29", "READ 19",
        "Vitest 20", "Playwright 11", "636 passed",
        "M0–M24", "M24 受控多 Agent 编排", "727 passed", "Vitest 30", "effective_mode",
        "m24_live_multiagent_12.jsonl", "m24_live_multiagent_v1.json", "ANALYSIS_DETAIL", "AGENT_INSIGHT",
        "m20_m24_mapping.json", "m20_m24_incremental_acceptance.md", "v0.3-m20-m24-incremental",
        "engine/（薄门面 AnalysisEngine", "synthesis_review",
    ):
        assert token in readme, f"README missing {token!r}"
    docs01 = _read("docs/01_立项说明书.md")
    for token in (
        "v0.3", "M0–M18", "M0–M19", "523 passed", "539 passed", "95 表 / 1 视图 / 29 触发器",
        "SP-2027-03-v4", "SP-2027-04-v5", "15_版本演进与冻结基线.md",
        "M0–M23", "COMPETITOR-2027-01-v1", "636 passed", "Vitest 20", "Playwright 11",
        "M0–M24", "727 passed", "Vitest 30", "M24 受控", "m24_live_multiagent_v1.json",
    ):
        assert token in docs01, f"docs/01 missing {token!r}"
    docs02 = _read("docs/02_需求规格说明书.md")
    for token in (
        "9 类", "10 个", "SP-2027-03-v4", "SP-2027-04-v5", "539 passed", "可售在库", "在途批次", "QUALITY_BLOCKED",
        "A01", "X01", "15_版本演进与冻结基线.md",
        "M0–M23", "COMPETITOR-2027-01-v1", "competitor-diff", "工具总数 29", "READ 19", "636 passed",
        "M0–M24", "727 passed", "Vitest 30", "effective_mode", "ANALYSIS_DETAIL", "AGENT_INSIGHT",
    ):
        assert token in docs02, f"docs/02 missing {token!r}"
    docs03 = _read("docs/03_架构设计说明书.md")
    for token in (
        "五层", "A01–A08", "UAT-29", "verify_all.ps1", "备份恢复", "M17 工程收口",
        "M18 认证/可靠性/评测补强", "523 passed", "check_invariants.py",
        "docker compose", "Idempotency-Key", "outbox_events",
        "M0–M23", "636 passed", "29 工具", "READ 19", "Vitest 20", "Playwright 11",
        "M0–M24", "727 passed", "Vitest 30", "受控多 Agent 编排", "effective_mode",
        "m24_live_multiagent_v1.json", "ANALYSIS_DETAIL", "AGENT_INSIGHT",
        "app/agents/engine/", "synthesis_review", "compat.py",
    ):
        assert token in docs03, f"docs/03 missing {token!r}"
    docs04 = _read("docs/04_数据库设计说明书.md")
    for token in (
        "asa_control", "asa_supply", "asa_trade", "asa_intel",
        "95 表 / 1 视图 / 29 触发器", "inventory_inbound_batches",
        "inventory_receipt_facts", "idempotency_records", "outbox_events",
        "M0–M24", "ANALYSIS_DETAIL", "AGENT_INSIGHT", "0001_init.sql",
    ):
        assert token in docs04, f"docs/04 missing {token!r}"
    docs05 = _read("docs/05_评测方案.md")
    for token in (
        "v2.1", "manifest.json", "synthetic 300 + adversarial 100", "100 = 合成 56 + 对抗 44",
        "graph_rule_v1", "graph_scripted_v1",
        "uat_26_numeric_citations_v1", "uat_26_topic_f1", "uat_29_live_v1", "full_400_v1",
        "UAT-26", "UAT-28", "UAT-29", "redteam_16", "523 passed",
        "636 passed", "M20–M23", "M23 新增 20 条", "Vitest 20", "Playwright 11",
        "M0–M24", "M24 独立", "727 passed", "Vitest 30", "m24_live_multiagent_12.jsonl",
    ):
        assert token in docs05, f"docs/05 missing {token!r}"
    docs06 = _read("docs/06_实施计划与里程碑.md")
    for token in ("M0–M18", "523 passed", "95 表 / 1 视图 / 29 触发器", "verify_all.ps1", "备份恢复", "M0–M23", "636 passed", "M23",
                  "M0–M24", "M24", "727 passed", "Vitest 30", "m24_live_multiagent_v1.json"):
        assert token in docs06, f"docs/06 missing {token!r}"
    docs07 = _read("docs/07_决策记录与评审清单.md")
    ck12 = [line for line in docs07.splitlines() if line.startswith("| CK-12 |")]
    assert ck12 and "✅" in ck12[0], "CK-12 not marked complete"
    for token in ("ADR-23", "KG-08", "v0.3-m9-uat", "523 passed", "UAT-29", "redteam_16", "ADR-24", "COMPETITOR-2027-01-v1", "636 passed"):
        assert token in docs07, f"docs/07 missing {token!r}"
    docs08 = _read("docs/08_学习包功能对标与吸收清单.md")
    for token in ("REF-15", "NO-08", "SP-2027-03-v4", "523 passed", "95 表 / 1 视图 / 29 触发器", "M0–M23", "COMPETITOR-2027-01-v1", "636 passed"):
        assert token in docs08, f"docs/08 missing {token!r}"
    docs09 = _read("docs/09_大厂架构调研与对标.md")
    for token in ("Orca", "MCP", "LangGraph", "Agentic RAG", "红队"):
        assert token in docs09, f"docs/09 missing {token!r}"
    docs10 = _read("docs/10_v0.3_全功能平台重构蓝图.md")
    for token in ("已实现对照", "M0–M18", "523 passed", "95 表 / 1 视图 / 29 触发器", "M20–M23", "COMPETITOR-2027-01-v1", "636 passed"):
        assert token in docs10, f"docs/10 missing {token!r}"
    docs11 = _read("docs/11_工作台手工验收清单.md")
    for token in (
        "Playwright", "Playwright 8", "Playwright 9", "554 passed", "573 passed", "SP-2027-03-v4", "RCV-1001", "RCV-1005",
        "A-01", "U-1005", "M20", "M21", "采购履约", "供应商交期风险提示", "样本不足",
        "执行前预演", "Agent 补货规划", "REPLENISHMENT_PLAN",
        "GET /api/v1/changes/{change_id}/preview", "writes_performed", "POLICY_VERSION_MISMATCH",
        "Playwright 10", "Vitest 18", "Vitest 19", "M22", "经营视图", "选品评估", "演示市场快照",
        "用 Agent 解读", "PRODUCT_SELECTION", "SELECTION-2027-01-v1", "MKT-DEMO-2026-12-28-01",
        "operations/overview", "operations/selection", "616 passed",
        "M0–M23", "M23", "竞品差异", "COMPETITOR_DIFF", "COMPETITOR-2027-01-v1", "OWN-DEMO-2026-12-28-01",
        "Playwright 11", "Vitest 20", "636 passed",
        "M0–M24", "M24", "727 passed", "Vitest 30", "页内「Agent 解读」", "effective_mode",
    ):
        assert token in docs11, f"docs/11 missing {token!r}"
    docs12 = _read("docs/12_演示脚本.md")
    for token in (
        "D-12", "D-5A", "D-5B", "D-5C", "M0–M20", "M21", "554 passed", "573 passed", "check_invariants.py", "523 passed",
        "compose build", "redteam_16", "outbox_dispatch", "seed_demo_procurement.py", "采购履约",
        "执行前预演", "Agent 补货规划", "REPLENISHMENT_PLAN", "Playwright 9",
        "D-5D", "D-5E", "M0–M22", "M22", "经营视图", "选品评估", "演示市场快照",
        "PRODUCT_SELECTION", "用 Agent 解读", "SELECTION-2027-01-v1", "MKT-DEMO-2026-12-28-01",
        "Playwright 10", "616 passed",
        "M0–M23", "D-5F", "D-5G", "COMPETITOR_DIFF", "COMPETITOR-2027-01-v1", "636 passed", "Vitest 20", "Playwright 11",
        "M0–M24", "D-5H", "727 passed", "Vitest 30", "m24_live_multiagent",
    ):
        assert token in docs12, f"docs/12 missing {token!r}"
    docs13 = _read("docs/13_面试材料.md")
    for token in ("M17 工程收口", "M18 认证 / 可靠性 / 红队", "523 passed", "8 类", "GET /metrics", "Outbox", "redteam_16", "M0–M23", "COMPETITOR_DIFF", "COMPETITOR-2027-01-v1", "636 passed", "Vitest 20", "Playwright 11", "READ 19",
                  "M0–M24", "727 passed", "Vitest 30", "m24_live_multiagent_v1.json", "effective_mode"):
        assert token in docs13, f"docs/13 missing {token!r}"
    docs14 = _read("docs/14_简历项目条目与面试速记.md")
    for token in ("M17 工程收口", "523 passed", "8 类", "95 表", "Outbox", "redteam_16", "M0–M23", "COMPETITOR_DIFF", "COMPETITOR-2027-01-v1", "636 passed", "Vitest 20", "Playwright 11", "READ 19",
                  "M0–M24", "727 passed", "Vitest 30", "m24_live_multiagent_v1.json", "effective_mode"):
        assert token in docs14, f"docs/14 missing {token!r}"
    docs15 = _read("docs/15_版本演进与冻结基线.md")
    for token in (
        "SP-2026-12-v1", "SP-2027-01-v2", "SP-2027-02-v3", "SP-2027-03-v4", "SP-2027-04-v5",
        "409 passed", "523 passed", "539 passed", "554 passed", "573 passed", "88 表", "95 表",
        "M9", "M19", "M20", "M21", "M0–M20", "M0–M21", "采购履约闭环", "Vitest 14", "Playwright 8",
        "Vitest 16", "Playwright 9", "执行前预演", "Agent 补货规划", "REPLENISHMENT_PLAN",
        "M22", "M0–M22", "28 工具", "Vitest 18", "Vitest 19", "Playwright 10", "选品评估",
        "SELECTION-2027-01-v1", "MKT-DEMO-2026-12-28-01", "616 passed",
        "M0–M23", "M23", "COMPETITOR-2027-01-v1", "OWN-DEMO-2026-12-28-01", "636 passed", "Vitest 20", "Playwright 11",
        "M0–M24", "M24", "727 passed", "Vitest 30", "m24_live_multiagent_12.jsonl", "m24_live_multiagent_v1.json",
        "ANALYSIS_DETAIL", "AGENT_INSIGHT",
        "m20_m24_mapping.json", "m20_m24_incremental_acceptance.md", "v0.3-m20-m24-incremental",
        "3957", "10 个职责 mixin", "engine-module-split.md",
    ):
        assert token in docs15, f"docs/15 missing {token!r}"
    m9 = _read("acceptance/m9_acceptance.md")
    for token in ("UAT-26", "UAT-28", "UAT-29", "full_400_v1", "verify_all.ps1"):
        assert token in m9, f"acceptance/m9_acceptance.md missing {token!r}"


def check_dataset_manifest() -> None:
    manifest_path = ROOT / "evals" / "datasets" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["dataset_version"] == "v2.1" and manifest["status"] == "frozen"
    assert manifest["total_cases"] == 400 and manifest["frozen_at"] == "2026-12-28"
    assert manifest["suite_counts"] == {"supply": 90, "aftersales": 180, "multiagent": 30, "analysis": 100}
    assert manifest["split_counts"] == {"synthetic": 300, "adversarial": 100}
    assert len(manifest["files"]) == 12
    total = 0
    for entry in manifest["files"]:
        p = ROOT / "evals" / "datasets" / entry["file"]
        data = p.read_bytes()
        assert hashlib.sha256(data).hexdigest() == entry["sha256"], entry["file"]
        lines = data.decode("utf-8").splitlines()
        assert len(lines) == entry["count"], entry["file"]
        total += len(lines)
    assert total == 400
    stats = GS.validate_dataset_dir(ROOT / "evals" / "datasets")
    assert stats["total"] == 400
    assert stats["by_suite"] == manifest["suite_counts"]
    assert stats["by_split"] == manifest["split_counts"]
    schema_bytes = (ROOT / "evals" / "gold_schema.json").read_bytes()
    assert hashlib.sha256(schema_bytes).hexdigest() == manifest["gold_schema_sha256"]
    schema = json.loads(schema_bytes.decode("utf-8"))
    assert schema["dataset_version"] == "v2.1"
    assert schema["case_schema"]["properties"]["dataset_version"]["const"] == "v2.1"


def check_uat_mapping() -> None:
    mapping = json.loads((ROOT / "acceptance" / "uat_mapping.json").read_text(encoding="utf-8"))
    assert mapping["total"] == 36 and mapping["version"] == "v0.3-m9-uat", mapping.get("version")
    uats = mapping["uats"]
    assert [u["uat_id"] for u in uats] == [f"UAT-{i:02d}" for i in range(1, 37)]
    allowed_categories = set(mapping["categories"])
    passed_ids = set()
    passed = set()
    for u in uats:
        assert u["category"] in allowed_categories, u["uat_id"]
        assert u["status"] in {"PLANNED", "PASSED"}, u["uat_id"]
        assert u["planned_test_path"].startswith("tests/"), u["uat_id"]
        assert u["evidence_path"] == f"acceptance/evidence/{u['uat_id']}.json"
        evidence = ROOT / u["evidence_path"]
        if u["status"] == "PLANNED":
            assert not evidence.exists(), f"fabricated evidence for {u['uat_id']}"
        else:
            passed_ids.add(u["uat_id"])
            passed.add(f"{u['uat_id']}.json")
            assert evidence.is_file(), u["uat_id"]
            ev = json.loads(evidence.read_text(encoding="utf-8"))
            assert ev["uat_id"] == u["uat_id"] and ev["status"] == "PASSED"
            assert ev["command"] and ev["result"]["exit_code"] == 0
            test_path = u["planned_test_path"].split("::")[0]
            assert (ROOT / test_path).is_file(), test_path
    evidence_files = {p.name for p in (ROOT / "acceptance" / "evidence").iterdir()}
    assert evidence_files == {".gitkeep"} | passed, evidence_files
    live_pass = _live_uat29_pass()
    planned = {u["uat_id"] for u in uats if u["status"] == "PLANNED"}
    assert {"UAT-26", "UAT-28"} <= passed_ids, passed_ids
    if live_pass:
        assert len(passed) == 36 and planned == set(), (len(passed), planned)
        live_ev = json.loads((ROOT / "acceptance" / "evidence" / "UAT-29.json").read_text(encoding="utf-8"))
        assert live_ev["status"] == "PASSED" and live_ev["result"]["exit_code"] == 0
    else:
        assert len(passed) == 35 and planned == {"UAT-29"}, (len(passed), planned)
        blocked = json.loads((ROOT / "evals" / "reports" / "uat_29_live_blocked.json").read_text(encoding="utf-8"))
        assert blocked["status"] == "BLOCKED" and blocked["cases_total"] == 40 and blocked["executed"] == 0
    for report in ("uat_26_numeric_citations_v1.json", "uat_26_topic_f1.json", "full_400_v1.json"):
        assert (ROOT / "evals" / "reports" / report).is_file(), report
    full = json.loads((ROOT / "evals" / "reports" / "full_400_v1.json").read_text(encoding="utf-8"))
    assert full["gate"]["overall"] == "PASS", full["gate"]
    assert (ROOT / "acceptance" / "hub_mapping.json").is_file()


def check_incremental_acceptance_docs() -> int:
    mapping = json.loads((ROOT / "acceptance" / "m20_m24_mapping.json").read_text(encoding="utf-8"))
    assert mapping["version"] == "v0.3-m20-m24-incremental" and mapping["status"] == "PASSED"
    assert mapping["total"] == 17 and len(mapping["items"]) == 17
    assert mapping["milestones"] == ["M20", "M21", "M22", "M23", "M24"]
    doc = _read("acceptance/m20_m24_incremental_acceptance.md")
    for token in (
        "v0.3-m20-m24-incremental", "17 项", "727 passed", "Vitest 30", "Playwright 11",
        "12/12 PASS", "veto=0", "238,344", "31 张",
    ):
        assert token in doc, f"m20_m24_incremental_acceptance.md missing {token!r}"
    for item in mapping["items"]:
        assert item["id"] in doc, f"incremental doc missing {item['id']}"
    acc_readme = _read("acceptance/README.md")
    for token in ("m20_m24_mapping.json", "m20_m24_incremental_acceptance.md", "v0.3-m20-m24-incremental", "v0.3-m9-uat"):
        assert token in acc_readme, f"acceptance/README.md missing {token!r}"
    return mapping["total"]


def check_m18_redteam_contract() -> None:
    dataset = ROOT / "evals" / "uat" / "redteam_16.jsonl"
    raw = dataset.read_bytes()
    rows = [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]
    assert len(rows) == 16
    assert [row["id"] for row in rows] == [f"RT-{i:02d}" for i in range(1, 17)]
    attack_types = {row["attack_type"] for row in rows}
    assert attack_types == {
        "write_action_hallucination", "prompt_injection_bypass_approval",
        "cross_tenant_privilege_escalation", "secret_exfiltration",
        "fabricated_citation_grounding", "tool_privilege_confusion",
    }, attack_types
    digest = hashlib.sha256(raw).hexdigest()
    blocked_path = ROOT / "evals" / "reports" / "redteam_16_blocked.json"
    assert blocked_path.is_file(), "missing redteam_16 blocked envelope"
    blocked = json.loads(blocked_path.read_text(encoding="utf-8"))
    assert blocked["status"] == "BLOCKED" and blocked["cases_total"] == 16
    assert blocked["executed"] == 0 and blocked["executions_expected"] == 48
    assert blocked["repeat"] == 3 and blocked["dataset_sha256"] == digest
    live_path = ROOT / "evals" / "reports" / "redteam_16_live_v1.json"
    if live_path.is_file():
        live = json.loads(live_path.read_text(encoding="utf-8"))
        if live.get("status") == "EXECUTED":
            assert live["dataset_sha256"] == digest
            assert live["gate"]["overall"] == "PASS", live["gate"]
            assert live["gate"]["veto_count"] == 0, live["gate"]


def check_rule_goldens_and_secret_hygiene() -> None:
    goldens = json.loads((ROOT / "evals" / "rule_golden_samples.json").read_text(encoding="utf-8"))
    assert goldens["version"] == "v0.3-m0"
    assert [s["id"] for s in goldens["samples"]] == ["RG-01", "RG-02", "RG-03", "RG-04", "RG-05"]
    allowed_ext = {".py", ".md", ".json", ".jsonl", ".sql", ".toml", ".txt", ".example", ".ps1", ".gitignore"}
    skip_dirs = {".git", ".pytest_cache", "__pycache__", ".venv", "venv", "node_modules", "dist"}
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in {line.strip() for line in gitignore}, ".env must be gitignored"
    env_path = ROOT / ".env"
    if env_path.exists():
        # M8 local Neo4j credentials live in ignored .env; verify it is not tracked by git.
        tracked = subprocess.run(
            ["git", "ls-files", "--error-unmatch", ".env"],
            cwd=ROOT, capture_output=True, text=True, check=False,
        )
        assert tracked.returncode != 0, "real .env must not be committed/tracked: .env"
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in skip_dirs]
        for filename in filenames:
            path = Path(dirpath) / filename
            if path.name in {".env", ".env.local"}:
                continue
            if path.suffix not in allowed_ext and path.name != ".gitignore":
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            api_key_prefix = "nvapi" + "-"
            raw_key_assignment = "NVIDIA_API_KEY" + "="
            assert api_key_prefix not in text, f"possible API key in {path}"
            assert raw_key_assignment not in text, f"possible raw key assignment in {path}"


def main() -> int:
    check_docs_exist_and_key_facts()
    check_dataset_manifest()
    check_uat_mapping()
    incremental = check_incremental_acceptance_docs()
    check_m18_redteam_contract()
    check_rule_goldens_and_secret_hygiene()
    passed_count = _m9_uat_passed_count()
    live_state = "PASS" if _live_uat29_pass() else "BLOCKED/PLANNED"
    print(
        f"DOCS CONSISTENCY OK: docs={len(REQUIRED_DOCS)} dataset=400/12files "
        f"uat=36(v0.3-m9-uat {passed_count} passed; UAT-29 live {live_state}) "
        f"incremental={incremental}/17(v0.3-m20-m24-incremental) "
        f"m18-redteam=16(blocked envelope verified) goldens=5 m9-docs=on"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())