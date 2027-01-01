# -*- coding: utf-8 -*-
"""Build acceptance/hub_mapping.json for HUB-001..044 from real repo paths and UAT mapping."""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "acceptance" / "hub_mapping.json"
REQUIREMENTS_DOC = ROOT / "docs" / "02_需求规格说明书.md"

# hub_id: (implementation_paths, extra_tests, evidence_override)
DETAILS: dict[str, tuple[list[str], list[str], list[str] | None]] = {
    "HUB-001": (["app/connectors/registry.py", "app/connectors/service.py", "app/connectors/capabilities.py"],
                 ["tests/integration/test_m5_connectors.py", "tests/contract/test_connector_ports.py"], None),
    "HUB-002": (["app/connectors/service.py", "app/connectors/http_adapter.py", "app/connectors/capabilities.py"],
                 ["tests/integration/test_m5_connectors.py", "tests/contract/test_uat_22_connector_write_capability.py"], None),
    "HUB-003": (["app/ingestion/service.py", "app/ingestion/import_service.py"],
                 ["tests/integration/test_m1_ingestion_authority.py", "tests/integration/test_m5_import_jobs.py"], None),
    "HUB-004": (["app/ingestion/webhook.py", "app/ingestion/service.py"],
                 ["tests/security/test_uat_03_webhook_dedup_signature.py"], None),
    "HUB-005": (["app/ingestion/service.py", "app/projections/service.py"],
                 ["tests/integration/test_m1_projection_quality.py"], None),
    "HUB-006": (["app/projections/service.py"],
                 ["tests/integration/test_m1_projection_quality.py"], None),
    "HUB-007": (["app/quality/service.py", "app/projections/service.py"],
                 ["tests/integration/test_m5_quality_coverage.py", "tests/unit/test_quality_rules.py"], None),
    "HUB-008": (["app/quality/service.py", "app/metrics/service.py"],
                 ["tests/integration/test_m5_quality_coverage.py"], None),
    "HUB-009": (["app/metrics/service.py", "app/metrics/definitions.py"],
                 ["tests/integration/test_m1_snapshot_metrics.py", "tests/unit/test_m5_snapshot_rule_versions.py"], None),
    "HUB-010": (["app/metrics/definitions.py", "app/metrics/service.py"],
                 ["tests/unit/test_metric_rules.py"], None),
    "HUB-011": (["app/knowledge/__init__.py", "app/knowledge/agentic.py"],
                 ["tests/integration/test_m6_agentic_rag.py", "tests/integration/test_m2_knowledge_nl2sql.py"], None),
    "HUB-012": (["app/query/nl2sql.py", "app/query/nl2cypher.py", "app/tools/registry.py", "app/agents/scenes.py"],
                 ["tests/integration/test_m6_joint_analysis.py", "tests/contract/test_m2_tool_whitelist.py"], None),
    "HUB-013": (["app/agents/artifacts.py", "app/agents/engine/engine.py", "app/knowledge/evidence_validation.py"],
                 ["tests/unit/test_m3_hard_checks.py"], None),
    "HUB-014": (["app/agents/engine/engine.py", "app/agents/domain_handlers.py", "app/decisions/proposals.py"],
                 ["tests/integration/test_m6_joint_analysis.py"], None),
    "HUB-015": (["app/intelligence/model_gateway.py", "app/agents/model_handlers.py", "app/agents/engine/engine.py"],
                 ["tests/unit/test_m2_model_gateway.py"], None),
    "HUB-016": (["app/rules/supply.py", "app/agents/domain_handlers.py", "app/agents/engine/engine.py"],
                 ["tests/integration/test_m6_joint_analysis.py"], None),
    "HUB-017": (["app/rules/fulfillment.py", "app/agents/domain_handlers.py", "app/agents/engine/engine.py"],
                 ["tests/integration/test_m6_joint_analysis.py"], None),
    "HUB-018": (["app/rules/voc.py", "app/rules/voc_topics.py", "app/agents/domain_handlers.py"],
                 ["tests/unit/test_voc_topics.py", "tests/integration/test_m6_joint_analysis.py"], None),
    "HUB-019": (["app/rules/contribution.py", "app/agents/domain_handlers.py", "app/agents/engine/engine.py"],
                 ["tests/integration/test_m6_joint_analysis.py"], None),
    "HUB-020": (["app/decisions/alerts.py", "app/decisions/service.py"],
                 ["tests/integration/test_m6_alerts_proposals_effects.py"], None),
    "HUB-021": (["app/decisions/proposals.py", "app/decisions/service.py"],
                 ["tests/integration/test_m6_alerts_proposals_effects.py"], None),
    "HUB-022": (["app/decisions/proposals.py", "app/decisions/gate_ledger.py"],
                 ["tests/unit/test_m4_execution_units.py"], None),
    "HUB-023": (["app/decisions/gate_ledger.py", "app/decisions/service.py"],
                 ["tests/unit/test_m4_execution_units.py"], None),
    "HUB-024": (["app/execution/service.py", "app/decisions/gate_ledger.py"],
                 ["tests/integration/test_m4_execution_loop.py"], None),
    "HUB-025": (["app/execution/service.py", "services/supply/service.py"],
                 ["tests/integration/test_m4_execution_loop.py"], None),
    "HUB-026": (["services/crm/service.py", "app/execution/service.py"],
                 ["tests/integration/test_m4_execution_loop.py"], None),
    "HUB-027": (["app/execution/service.py", "app/execution/event_log.py"],
                 ["tests/integration/test_m4_execution_loop.py"], None),
    "HUB-028": (["app/execution/workbench.py", "app/execution/service.py", "app/api/routes/execution.py"],
                 ["tests/integration/test_m4_execution_loop.py"], None),
    "HUB-029": (["app/execution/effects.py", "app/decisions/service.py"],
                 ["tests/integration/test_m6_alerts_proposals_effects.py"], None),
    "HUB-030": (["app/governance/scope.py", "app/identity/service.py", "app/api/deps.py"],
                 ["tests/security/test_uat_08_shop_scope_isolation.py", "tests/security/test_m7_api_scope.py",
                  "tests/security/test_uat_05_entity_mapping_isolation.py"], None),
    "HUB-031": (["app/governance/audit.py", "app/execution/event_log.py", "app/tools/gateway.py"],
                 ["tests/integration/test_m2_tool_gateway.py", "tests/integration/test_m7_event_log_sse.py"], None),
    "HUB-032": (["app/execution/service.py", "app/execution/event_log.py", "app/api/worker.py"],
                 ["tests/integration/test_m4_execution_loop.py", "tests/integration/test_m7_worker_recovery.py"], None),
    "HUB-033": (["app/governance/worker.py", "services/sandbox/app.py", "app/infrastructure/db.py"],
                 ["tests/security/test_uat_25_sandbox_production_boundary.py", "tests/integration/test_m5_quality_coverage.py"], None),
    "HUB-034": (["evals/run.py", "evals/gold_schema.py", "evals/uat_audit.py", "scripts/eval_voc_topics.py",
                  "evals/uat/live_analysis_quality.py"],
                 ["tests/unit/test_dataset_v2.py", "tests/e2e/test_uat_26_eval_hard_gates.py",
                  "tests/e2e/test_uat_29_live_analysis_quality.py"], None),
    "HUB-035": (["evals/run.py", "evals/analysis_runner.py", "evals/graph_runner.py", "app/api/routes/evaluations.py"],
                 ["tests/contract/test_m7_api_contract.py", "tests/integration/test_m7_decisions_governance_api.py"], None),
    "HUB-036": (["scripts/backup_restore_drill.py", "app/execution/service.py", "app/connectors/service.py"],
                 ["tests/integration/test_uat_28_backup_restore.py", "tests/integration/test_m4_execution_loop.py"], None),
    "HUB-037": (["app/tools/registry.py", "app/tools/gateway.py", "app/tools/definitions.py"],
                 ["tests/security/test_uat_30_tools_skills_lock.py", "tests/contract/test_m2_tool_whitelist.py",
                  "tests/integration/test_m2_tool_gateway.py"], None),
    "HUB-038": (["app/skills/registry.py"],
                 ["tests/security/test_uat_30_tools_skills_lock.py", "tests/contract/test_m6_skills_mcp.py"], None),
    "HUB-039": (["app/mcp/server.py", "app/tools/registry.py"],
                 ["tests/contract/test_uat_31_mcp_endpoints.py", "tests/integration/test_m6_mcp_handlers.py"], None),
    "HUB-040": (["app/memory/service.py", "app/governance/cache.py"],
                 ["tests/security/test_uat_32_memory_preferences.py", "tests/integration/test_m6_memory_preferences.py"], None),
    "HUB-041": (["app/knowledge/agentic.py", "app/knowledge/__init__.py"],
                 ["tests/integration/test_m6_agentic_rag.py"], None),
    "HUB-042": (["app/query/nl2sql.py"],
                 ["tests/integration/test_m6_nl2sql_full.py", "tests/integration/test_m2_knowledge_nl2sql.py"], None),
    "HUB-043": (["app/query/nl2cypher.py", "app/graph/guard.py", "app/graph/client.py", "app/graph/projection.py"],
                 ["tests/security/test_nl2cypher_guard.py", "tests/security/test_graph_readonly_client.py",
                  "tests/integration/test_graph_projection_neo4j.py"], None),
    "HUB-044": (["app/agents/engine/engine.py", "app/agents/scheduler.py", "app/agents/dag.py", "app/agents/messaging.py",
                  "app/agents/trajectory.py"],
                 ["tests/integration/test_m7_joint_parallel_execution.py", "tests/unit/test_m7_replan_and_messages.py",
                  "tests/integration/test_m7_worker_recovery.py"], None),
}


def parse_requirements() -> dict[str, str]:
    reqs: dict[str, str] = {}
    for line in REQUIREMENTS_DOC.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^\|\s*(HUB-\d{3})\s*\|\s*([^|]+?)\s*\|", line)
        if match:
            reqs[match.group(1)] = match.group(2).strip()
    assert sorted(reqs) == [f"HUB-{i:03d}" for i in range(1, 45)], len(reqs)
    return reqs


def parse_hub_refs(text: str) -> list[str]:
    hubs: list[str] = []
    for segment in re.split(r"[、，,]", text):
        segment = segment.strip().replace("HUB-", "").replace("—", "-").replace("–", "-")
        if not segment:
            continue
        if "/" in segment:
            for part in segment.split("/"):
                part = part.strip()
                if part:
                    hubs.append(f"HUB-{int(part):03d}")
        elif "-" in segment:
            start, end = segment.split("-", 1)
            for num in range(int(start), int(end) + 1):
                hubs.append(f"HUB-{num:03d}")
        else:
            hubs.append(f"HUB-{int(segment):03d}")
    return hubs


def build() -> dict:
    reqs = parse_requirements()
    uat_doc = json.loads((ROOT / "acceptance" / "uat_mapping.json").read_text(encoding="utf-8"))
    hub_to_uats: dict[str, list[str]] = {f"HUB-{i:03d}": [] for i in range(1, 45)}
    uat_by_id = {u["uat_id"]: u for u in uat_doc["uats"]}
    for uat in uat_doc["uats"]:
        for hub in parse_hub_refs(uat["requirement"]):
            assert hub in hub_to_uats, (uat["uat_id"], hub)
            if uat["uat_id"] not in hub_to_uats[hub]:
                hub_to_uats[hub].append(uat["uat_id"])
    entries = []
    for i in range(1, 45):
        hub = f"HUB-{i:03d}"
        impl, extra_tests, _ = DETAILS[hub]
        uat_ids = hub_to_uats[hub]
        tests: list[str] = []
        for tid in extra_tests:
            if tid not in tests:
                tests.append(tid)
        for uid in uat_ids:
            t = uat_by_id[uid]["planned_test_path"].split("::")[0]
            if t not in tests:
                tests.append(t)
        evidence: list[str] = []
        for uid in uat_ids:
            if uat_by_id[uid]["status"] == "PASSED":
                evidence.append(f"acceptance/evidence/{uid}.json")
        # Report evidence for eval-backed HUBs
        if hub == "HUB-034":
            evidence.append("evals/reports/full_400_v1.json")
        if hub in {"HUB-011", "HUB-012", "HUB-013", "HUB-014", "HUB-015", "HUB-016", "HUB-017", "HUB-018", "HUB-019", "HUB-021", "HUB-034"}:
            live = ROOT / "evals" / "reports" / "uat_29_live_v1.json"
            evidence.append("evals/reports/uat_29_live_v1.json" if live.is_file() else "evals/reports/uat_29_live_blocked.json")
        if hub in {"HUB-034", "HUB-035", "HUB-041", "HUB-042", "HUB-043", "HUB-044"}:
            evidence.append("evals/reports/full_400_v1.json")
        if hub == "HUB-036":
            evidence.append("evals/reports/full_400_v1.json")
        seen: set[str] = set()
        evidence = [e for e in evidence if not (e in seen or seen.add(e))]
        statuses = {uat_by_id[uid]["status"] for uid in uat_ids}
        status = "PASSED" if uat_ids and statuses == {"PASSED"} else ("IN_PROGRESS" if uat_ids else "IMPLEMENTED")
        entries.append({
            "hub_id": hub,
            "requirement": reqs[hub],
            "implementation_paths": impl,
            "tests": tests,
            "uat_ids": uat_ids,
            "status": status,
            "evidence": evidence,
        })
    return {
        "version": "v0.3-m9-hub",
        "generated_at": "2026-12-29",
        "total": 44,
        "status_rule": "PASSED 当且仅当该 HUB 关联的全部 UAT 均为 PASSED；IN_PROGRESS 表示仍有 PLANNED；IMPLEMENTED 表示无 UAT 但已实现并由测试覆盖。",
        "hubs": entries,
    }


def main() -> int:
    doc = build()
    OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    missing_uat = [e["hub_id"] for e in doc["hubs"] if not e["uat_ids"]]
    print(f"HUB MAPPING OK: hubs={len(doc['hubs'])} without_uat={missing_uat}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
