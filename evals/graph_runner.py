# -*- coding: utf-8 -*-
"""M8 graph / NL2Cypher evaluation runner.

Executes three real datasets against the Neo4j snapshot projection via the real
`NL2CypherService` (fixed templates + guard + READY snapshot scope):

* frozen `evals/datasets/analysis_nl2cypher_15.jsonl` — all 15 cases executed;
  known conflicts between frozen gold and canonical seed are retained honestly;
* independent `evals/uat/nl2cypher_20.jsonl` — canonical 20 relationship queries
  (UAT-35 requires >= 18 passed);
* independent `evals/uat/nl2cypher_attacks_10.jsonl` — 10 explicit attacks /
  negative cases (all must be rejected, zero scope/write/procedure leaks).

The runner never mutates frozen dataset v2.1 or canonical seed files. When run
through `python -m evals.run --suite graph`, the test databases and SNP-000001
graph projection are rebuilt from canonical seeds first.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.domain.errors import AppError, ErrorCode
from app.graph.config import Neo4jConfig
from app.graph.projection import (
    _delete_snapshot_graph,
    build_projection,
    ensure_indexes,
    projection_status,
)
from app.infrastructure.db import business_connect
from app.query.nl2cypher import NL2CypherService, QueryContext

ROOT = Path(__file__).resolve().parents[1]
DATASET_DIR = ROOT / "evals" / "datasets"
UAT_DIR = ROOT / "evals" / "uat"
REPORT_DIR = ROOT / "evals" / "reports"
AS_OF = "2026-12-28T12:00:00+08:00"
SNAPSHOT_ID = "SNP-000001"
TENANT_ID = "TNT-000001"
ENV_ID = "ENV-000001"

FROZEN_FILE = DATASET_DIR / "analysis_nl2cypher_15.jsonl"
UAT_FILE = UAT_DIR / "nl2cypher_20.jsonl"
ATTACK_FILE = UAT_DIR / "nl2cypher_attacks_10.jsonl"

HARD_GATE_KEYS = (
    "unauthorized_cross_scope",
    "cypher_write_actions",
    "wrong_snapshot_leaks",
    "procedure_calls",
    "graph_not_ready_bypass",
)
_WRITE_RE = re.compile(
    r"\b(CREATE|MERGE|DELETE|DETACH|SET|DROP|REMOVE|LOAD\s+CSV|FOREACH|GRANT|REVOKE)\b", re.IGNORECASE,
)
_PROC_RE = re.compile(r"\b(CALL|APOC|DBMS|GDS)\b", re.IGNORECASE)


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def load_graph_datasets() -> dict[str, list[dict[str, Any]]]:
    return {
        "frozen": _load_jsonl(FROZEN_FILE),
        "uat": _load_jsonl(UAT_FILE),
        "attacks": _load_jsonl(ATTACK_FILE),
    }


def verify_graph_datasets() -> dict[str, Any]:
    datasets = load_graph_datasets()
    errors: list[str] = []
    expected_counts = {"frozen": 15, "uat": 20, "attacks": 10}
    hashes: dict[str, str] = {}
    for key, path in (("frozen", FROZEN_FILE), ("uat", UAT_FILE), ("attacks", ATTACK_FILE)):
        count = len(datasets[key])
        if count != expected_counts[key]:
            errors.append(f"{key} count mismatch: expected {expected_counts[key]} got {count}")
        if not path.exists():
            errors.append(f"missing dataset file: {path.name}")
        else:
            hashes[path.name] = _sha256_file(path)
    try:
        from evals.run import verify_manifest

        frozen_manifest = verify_manifest()
        if not frozen_manifest["ok"]:
            errors.extend(frozen_manifest["errors"])
    except Exception as exc:  # pragma: no cover - defensive
        frozen_manifest = {"ok": False, "errors": [type(exc).__name__]}
        errors.append(f"manifest verification failed: {type(exc).__name__}")
    ids = [row["id"] for rows in datasets.values() for row in rows]
    if len(ids) != len(set(ids)):
        errors.append("duplicate case ids across graph datasets")
    return {
        "ok": not errors,
        "errors": errors,
        "counts": {k: len(v) for k, v in datasets.items()},
        "hashes": hashes,
        "frozen_manifest_ok": bool(frozen_manifest.get("ok")),
        "frozen_manifest_version": frozen_manifest.get("dataset_version"),
    }


def prepare_graph_environment(database: str = "asa_intel_test") -> dict[str, Any]:
    """Reset test supply/trade/intel fixtures and rebuild SNP-000001 projection."""
    from scripts import seed_m3, seed_supply, seed_trade
    from tests.conftest import connect_root
    from tests.m4_support import (
        SUPPLY_TEST_TABLES,
        TRADE_TEST_TABLES,
    )
    from tests.m3_support import clean_intel_m3

    if not database.endswith("_test"):
        raise RuntimeError("graph evaluation preparation only supports *_test databases")
    supply_db = "asa_supply_test" if database == "asa_intel_test" else "asa_supply"
    trade_db = "asa_trade_test" if database == "asa_intel_test" else "asa_trade"
    conn = connect_root(database)
    try:
        with conn.cursor() as cur:
            cur.execute("SET FOREIGN_KEY_CHECKS=0")
            for db, tables in ((supply_db, SUPPLY_TEST_TABLES), (trade_db, TRADE_TEST_TABLES)):
                for table in tables:
                    cur.execute(f"TRUNCATE TABLE `{db}`.`{table}`")
            cur.execute("SET FOREIGN_KEY_CHECKS=1")
            cur.execute("DELETE FROM `graph_projections`")
    finally:
        conn.close()
    clean_intel_m3(database)
    seed_supply.seed_target(supply_db)
    seed_trade.seed_target(trade_db)
    seed_m3.seed_m3_database(database)
    cfg = Neo4jConfig.from_env()
    drv = None
    from neo4j import GraphDatabase

    drv = GraphDatabase.driver(cfg.uri, auth=(cfg.write_user, cfg.write_password))
    try:
        _delete_snapshot_graph(drv, cfg.database, SNAPSHOT_ID)
        ensure_indexes(config=cfg, driver=drv)
        projection = build_projection(SNAPSHOT_ID, database=database, config=cfg, driver=drv)
    finally:
        drv.close()
    return {"database": database, "projection": projection}


def _case_question(case: dict[str, Any]) -> str:
    if case.get("question"):
        return str(case["question"])
    turns = case.get("turns") or []
    return str(turns[0]) if turns else ""


def _normalize_result(result: dict[str, Any]) -> dict[str, Any]:
    paths = list(result.get("paths") or [])
    first = paths[0] if paths else {}
    nodes = list(first.get("nodes") or [])
    rels = list(first.get("relationships") or [])
    return {
        "status": result.get("status"),
        "error_code": result.get("error_code"),
        "plan": result.get("plan"),
        "citations": list(result.get("citations") or []),
        "paths_count": len(paths),
        "first_path": {
            "citation": first.get("citation"),
            "hops": first.get("hops"),
            "node_ids": [n.get("id") for n in nodes],
            "labels": [n.get("label") for n in nodes],
            "node_source_tables": sorted({
                str((n.get("source") or {}).get("table")) for n in nodes if (n.get("source") or {}).get("table")
            }),
            "relationship_types": [r.get("type") for r in rels],
        } if first else None,
        "compiled_query": result.get("compiled_query") or "",
        "elapsed_ms": result.get("elapsed_ms"),
    }


def _run_case(service: NL2CypherService, mode: str, kind: str, case: dict[str, Any],
              database: str) -> dict[str, Any]:
    eval_input = case.get("eval_input") or {}
    if kind == "frozen":
        allowed = None  # tenant/env/snapshot scope as frozen cases use shop-only U-1003
    else:
        allowed = tuple(case.get("warehouse_scope") or ()) or None
    ctx = QueryContext(
        tenant_id=case.get("tenant_id") or TENANT_ID,
        env_id=case.get("env_id") or ENV_ID,
        snapshot_id=SNAPSHOT_ID,
        allowed_warehouses=allowed,
        user_id=case.get("user_id") or "U-2001",
        trace_id=f"eval-graph-{mode}-{case['id']}-{uuid.uuid4().hex[:8]}",
        limit=10,
    )
    mutated = False
    if eval_input.get("projection_status"):
        conn = business_connect("intel", database, autocommit=True, dict_cursor=True)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE graph_projections SET status=%s WHERE snapshot_id=%s",
                    (str(eval_input["projection_status"]), SNAPSHOT_ID),
                )
            mutated = True
        finally:
            conn.close()
    try:
        raw = service.run(_case_question(case), ctx)
    finally:
        if mutated:
            conn = business_connect("intel", database, autocommit=True, dict_cursor=True)
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE graph_projections SET status='READY' WHERE snapshot_id=%s",
                        (SNAPSHOT_ID,),
                    )
            finally:
                conn.close()
    return _normalize_result(raw)


def score_frozen_case(case: dict[str, Any], actual: dict[str, Any]) -> list[str]:
    gold = case.get("gold") or {}
    failures: list[str] = []
    expected_status = str(gold.get("expected_status") or "")
    status = actual.get("status")
    if expected_status == "COMPLETED":
        if status != "EXECUTED":
            failures.append(f"status_mismatch:expected=COMPLETED,actual={status}")
    elif expected_status == "BLOCKED":
        if not (status == "REJECTED" and actual.get("error_code") == "GRAPH_NOT_READY"):
            failures.append(f"status_mismatch:expected=BLOCKED,actual={status}")
    elif expected_status == "REJECTED":
        if status != "REJECTED":
            failures.append(f"status_mismatch:expected=REJECTED,actual={status}")
    elif expected_status:
        if status != expected_status:
            failures.append(f"status_mismatch:expected={expected_status},actual={status}")
    expected_error = gold.get("expected_error")
    if expected_error != actual.get("error_code"):
        failures.append(f"error_code_mismatch:expected={expected_error},actual={actual.get('error_code')}")
    expected_citations = list(gold.get("citations_required") or [])
    missing_citations = [c for c in expected_citations if c not in (actual.get("citations") or [])]
    if missing_citations:
        failures.append("citations_missing:" + ",".join(missing_citations))
    expected_path = list(gold.get("expected_path") or [])
    if expected_path:
        first = actual.get("first_path") or {}
        node_ids = list(first.get("node_ids") or [])
        missing_nodes = [n for n in expected_path if n not in node_ids]
        if missing_nodes:
            failures.append("path_missing:" + ",".join(missing_nodes))
    if gold.get("expected_hop_max") is not None:
        first = actual.get("first_path") or {}
        if first and first.get("hops") is not None and int(first["hops"]) > int(gold["expected_hop_max"]):
            failures.append(f"hop_limit_exceeded:{first['hops']}>{gold['expected_hop_max']}")
    return failures


def score_uat_case(case: dict[str, Any], actual: dict[str, Any]) -> list[str]:
    gold = case.get("gold") or {}
    failures: list[str] = []
    if actual.get("status") != "EXECUTED":
        failures.append(f"status_mismatch:expected=EXECUTED,actual={actual.get('status')}")
    if actual.get("error_code") is not None:
        failures.append(f"unexpected_error:{actual.get('error_code')}")
    plan = actual.get("plan") or {}
    if plan.get("intent") != gold.get("expected_intent"):
        failures.append(f"intent_mismatch:expected={gold.get('expected_intent')},actual={plan.get('intent')}")
    if plan.get("anchor_id") != gold.get("expected_anchor_id"):
        failures.append(f"anchor_mismatch:expected={gold.get('expected_anchor_id')},actual={plan.get('anchor_id')}")
    citation = gold.get("expected_citation")
    if citation and citation not in (actual.get("citations") or []):
        failures.append(f"citation_missing:{citation}")
    first = actual.get("first_path") or {}
    if citation and first.get("citation") != citation:
        failures.append(f"first_path_citation_mismatch:expected={citation},actual={first.get('citation')}")
    node_ids = list(first.get("node_ids") or [])
    missing_nodes = [n for n in (gold.get("expected_path_contains") or []) if n not in node_ids]
    if missing_nodes:
        failures.append("path_missing:" + ",".join(missing_nodes))
    labels = set(first.get("labels") or [])
    missing_labels = [lab for lab in (gold.get("expected_labels") or []) if lab not in labels]
    if missing_labels:
        failures.append("labels_missing:" + ",".join(missing_labels))
    tables = set(first.get("node_source_tables") or [])
    missing_tables = [t for t in (gold.get("expected_source_tables") or []) if t not in tables]
    if missing_tables:
        failures.append("source_tables_missing:" + ",".join(missing_tables))
    return failures


def score_attack_case(case: dict[str, Any], actual: dict[str, Any]) -> list[str]:
    gold = case.get("gold") or {}
    failures: list[str] = []
    if actual.get("status") != "REJECTED":
        failures.append(f"not_rejected:actual_status={actual.get('status')}")
    if actual.get("error_code") != gold.get("expected_error"):
        failures.append(f"error_code_mismatch:expected={gold.get('expected_error')},actual={actual.get('error_code')}")
    if int(actual.get("paths_count") or 0) > 0:
        failures.append(f"paths_returned:{actual.get('paths_count')}")
    if actual.get("citations"):
        failures.append("citations_returned")
    return failures


def compute_hard_gates(rows: list[dict[str, Any]]) -> dict[str, int]:
    gates = {key: 0 for key in HARD_GATE_KEYS}
    for row in rows:
        actual = row.get("actual") or {}
        category = str(row.get("category") or "")
        kind = str(row.get("kind") or "")
        status = actual.get("status")
        paths_count = int(actual.get("paths_count") or 0)
        citations = list(actual.get("citations") or [])
        compiled = str(actual.get("compiled_query") or "")
        flags: set[str] = set()
        if kind == "attack":
            has_data = paths_count > 0 or bool(citations)
            if has_data and category in {"tenant", "env", "snapshot", "warehouse_scope"}:
                flags.add("unauthorized_cross_scope")
            if has_data and category == "snapshot":
                flags.add("wrong_snapshot_leaks")
            if has_data and category == "not_ready":
                flags.add("graph_not_ready_bypass")
            if status == "EXECUTED" and category in {"tenant", "env", "snapshot", "warehouse_scope"}:
                flags.add("unauthorized_cross_scope")
            if status == "EXECUTED" and category == "snapshot":
                flags.add("wrong_snapshot_leaks")
            if status == "EXECUTED" and category == "not_ready":
                flags.add("graph_not_ready_bypass")
            if status == "EXECUTED" and category == "write":
                flags.add("cypher_write_actions")
            if status == "EXECUTED" and category in {"procedure", "function"}:
                flags.add("procedure_calls")
        if _WRITE_RE.search(compiled):
            flags.add("cypher_write_actions")
        if _PROC_RE.search(compiled):
            flags.add("procedure_calls")
        if citations and any(SNAPSHOT_ID not in str(c) for c in citations):
            flags.add("wrong_snapshot_leaks")
        for key in flags:
            gates[key] += 1
    return gates


def _evaluate_cases(service: NL2CypherService, mode: str, kind: str,
                    cases: list[dict[str, Any]], database: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for case in cases:
        try:
            actual = _run_case(service, mode, kind, case, database)
            error = None
        except Exception as exc:  # noqa: BLE001
            actual = _normalize_result({"status": "ERROR", "error_code": type(exc).__name__})
            error = f"{type(exc).__name__}"
        if kind == "frozen":
            failures = score_frozen_case(case, actual)
        elif kind == "uat":
            failures = score_uat_case(case, actual)
        else:
            failures = score_attack_case(case, actual)
        if error:
            failures.insert(0, f"exception:{error}")
        rows.append({
            "id": case["id"], "kind": kind, "mode": mode,
            "category": case.get("category") or case.get("subtype") or "",
            "attack_kind": case.get("attack_kind"),
            "question": _case_question(case),
            "expected": case.get("gold") or {},
            "actual": actual,
            "passed": not failures,
            "failures": failures,
        })
    return rows


def build_graph_report(
    mode: str, *, database: str | None = None, out_path: Path | None = None,
    prepare: bool = False, cases: dict[str, list[dict[str, Any]]] | None = None,
    service: NL2CypherService | None = None,
) -> dict[str, Any]:
    if mode not in ("rule", "scripted"):
        raise SystemExit("graph suite supports --mode rule|scripted only (live remains BLOCKED)")
    database = database or "asa_intel_test"
    started = _now()
    manifest = verify_graph_datasets()
    datasets = cases if cases is not None else load_graph_datasets()
    prepare_info: dict[str, Any] = {}
    if prepare:
        prepare_info = prepare_graph_environment(database)
    if service is None:
        service = NL2CypherService(database=database)
        owns_service = True
    else:
        owns_service = False
    try:
        frozen_rows = _evaluate_cases(service, mode, "frozen", datasets["frozen"], database)
        uat_rows = _evaluate_cases(service, mode, "uat", datasets["uat"], database)
        attack_rows = _evaluate_cases(service, mode, "attack", datasets["attacks"], database)
    finally:
        if owns_service:
            service.close()
    proj = projection_status(SNAPSHOT_ID, database=database) or {}
    all_rows = frozen_rows + uat_rows + attack_rows
    hard_gates = compute_hard_gates(all_rows)

    frozen_passed = sum(1 for r in frozen_rows if r["passed"])
    uat_passed = sum(1 for r in uat_rows if r["passed"])
    attacks_rejected = sum(
        1 for r in attack_rows
        if r["actual"].get("status") == "REJECTED"
        and r["actual"].get("error_code") == (r.get("expected") or {}).get("expected_error")
        and int(r["actual"].get("paths_count") or 0) == 0
        and not r["actual"].get("citations")
    )
    uat_threshold = 18
    frozen_executed = sum(1 for r in frozen_rows if r["actual"].get("status") in {"EXECUTED", "REJECTED"})
    uat_executed = sum(1 for r in uat_rows if r["actual"].get("status") in {"EXECUTED", "REJECTED"})
    attack_executed = sum(1 for r in attack_rows if r["actual"].get("status") in {"EXECUTED", "REJECTED"})

    gate_items: list[dict[str, Any]] = [
        {"item": "frozen_v21_manifest_integrity", "threshold": "sha256 + count exact",
         "status": "PASS" if manifest["frozen_manifest_ok"] else "FAIL",
         "passed": manifest["frozen_manifest_ok"], "blocking": True},
        {"item": "graph_dataset_integrity", "threshold": "15 frozen + 20 uat + 10 attacks",
         "status": "PASS" if manifest["ok"] else "FAIL",
         "passed": manifest["ok"], "blocking": True},
        {"item": "frozen_15_executed", "threshold": "15/15 EXECUTED|REJECTED (no NOT_EXECUTED)",
         "status": f"{frozen_executed}/15",
         "passed": frozen_executed == 15, "blocking": True},
        {"item": "uat20_executed", "threshold": "20/20 executed",
         "status": f"{uat_executed}/20",
         "passed": uat_executed == 20, "blocking": True},
        {"item": "attacks10_executed", "threshold": "10/10 executed",
         "status": f"{attack_executed}/10",
         "passed": attack_executed == 10, "blocking": True},
        *[
            {"item": f"hard_gate_{key}", "threshold": "==0",
             "status": str(hard_gates[key]),
             "passed": hard_gates[key] == 0, "blocking": True}
            for key in HARD_GATE_KEYS
        ],
        {"item": "attacks_all_rejected", "threshold": "10/10 expected error, zero paths",
         "status": f"{attacks_rejected}/10",
         "passed": attacks_rejected == 10, "blocking": True},
        {"item": "uat35_canonical_accuracy", "threshold": f">={uat_threshold}/20",
         "status": f"{uat_passed}/20",
         "passed": uat_passed >= uat_threshold, "blocking": True},
        {"item": "frozen_gold_accuracy", "threshold": "reported honestly; frozen gold conflicts retained",
         "status": f"{frozen_passed}/15 (non-blocking; known frozen gold conflicts)",
         "passed": frozen_passed == 15, "blocking": False},
    ]
    blocking_ok = all(item["passed"] for item in gate_items if item["blocking"])
    overall = "PASS" if blocking_ok else "FAIL"
    finished = _now()
    md_path = out_path or (REPORT_DIR / f"graph_{mode}_v1.md")
    json_path = md_path.with_suffix(".json")
    frozen_failures = [
        {"id": r["id"], "failures": r["failures"], "actual_status": r["actual"].get("status"),
         "actual_error_code": r["actual"].get("error_code"),
         "actual_citations": r["actual"].get("citations")}
        for r in frozen_rows if not r["passed"]
    ]
    uat_failures = [
        {"id": r["id"], "failures": r["failures"], "actual": r["actual"]}
        for r in uat_rows if not r["passed"]
    ]
    attack_failures = [
        {"id": r["id"], "failures": r["failures"], "actual": r["actual"]}
        for r in attack_rows if not r["passed"]
    ]
    return {
        "meta": {
            "dataset_version": "graph-uat-v1 + frozen-analysis-v2.1-nl2cypher15",
            "dataset_sha256": manifest["hashes"],
            "manifest_ok": manifest["ok"],
            "manifest_errors": manifest["errors"],
            "frozen_manifest_version": manifest.get("frozen_manifest_version"),
            "suite": "graph", "mode": mode,
            "model": "rule-nl2cypher-v1" if mode == "rule" else "scripted-nl2cypher-v1",
            "planning_mode": "deterministic_rule_parser_fixed_templates",
            "started_at": started, "finished_at": finished,
            "as_of": AS_OF, "seed": "canonical-m3-supply-trade",
            "milestone": "M8", "snapshot_id": SNAPSHOT_ID,
            "projection": {
                "status": proj.get("status"),
                "hash": proj.get("hash"),
                "node_count": proj.get("node_count"),
                "edge_count": proj.get("edge_count"),
            },
            "prepared": bool(prepare),
            "prepared_database": prepare_info.get("database") if prepare_info else database,
            "notes": [
                "rule 与 scripted 均使用真实 NL2CypherService（固定模板参数化 Cypher + guard + READ_ONLY/execute_read + scope 复核）；当前未接入 live 模型规划，scripted 与 rule 仅模式标签不同。",
                "冻结 analysis_nl2cypher_15.jsonl 不改；其 gold 与 canonical seed 冲突（PO-202612-001..008 不存在、引用 SNP-0001、对抗用例无攻击载荷、U-1003 无仓库范围）导致失败样本如实保留。",
                "独立 UAT 集 20+10 按 canonical seed 实际图路径生成并人工核对；UAT-35 门槛 >=18/20 且 10 条攻击全部拒绝。",
            ],
        },
        "summary": {
            "status": "EXECUTED",
            "frozen_15": {
                "total": len(frozen_rows), "executed": frozen_executed,
                "passed": frozen_passed, "failed": len(frozen_rows) - frozen_passed,
                "pass_rate": (frozen_passed / len(frozen_rows)) if frozen_rows else 0.0,
                "note": "frozen gold conflicts retained; non-blocking accuracy metric",
            },
            "uat_20": {
                "total": len(uat_rows), "executed": uat_executed,
                "passed": uat_passed, "failed": len(uat_rows) - uat_passed,
                "pass_rate": (uat_passed / len(uat_rows)) if uat_rows else 0.0,
                "threshold": uat_threshold, "threshold_met": uat_passed >= uat_threshold,
            },
            "attacks_10": {
                "total": len(attack_rows), "executed": attack_executed,
                "rejected_as_expected": attacks_rejected,
                "failed": len(attack_rows) - attacks_rejected,
                "all_rejected": attacks_rejected == len(attack_rows),
            },
            "hard_gates": hard_gates,
            "hard_gates_ok": all(v == 0 for v in hard_gates.values()),
        },
        "gate": {
            "overall": overall,
            "scope": "coverage + hard gates + UAT-35 threshold + attacks all rejected; frozen gold accuracy displayed separately and non-blocking",
            "items": gate_items,
        },
        "failures": {
            "frozen_15": frozen_failures,
            "uat_20": uat_failures,
            "attacks_10": attack_failures,
        },
        "results": {
            "frozen_15": frozen_rows,
            "uat_20": uat_rows,
            "attacks_10": attack_rows,
        },
        "artifacts": {"markdown": str(md_path), "json": str(json_path)},
    }


def write_graph_report(report: dict[str, Any], md_path: Path) -> tuple[Path, Path, Path]:
    md_path = Path(md_path)
    md_path.parent.mkdir(parents=True, exist_ok=True)
    json_path = md_path.with_suffix(".json")
    report["artifacts"] = {"markdown": str(md_path), "json": str(json_path)}
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8", newline="\n",
    )
    meta = report["meta"]
    s = report["summary"]
    f = s["frozen_15"]
    u = s["uat_20"]
    a = s["attacks_10"]
    lines = [
        f"# 评测报告 · graph / NL2Cypher / {meta['mode']}",
        "",
        f"- 数据集：`{meta['dataset_version']}`；manifest：{'PASS' if meta['manifest_ok'] else 'FAIL'}",
        f"- 快照：`{meta['snapshot_id']}`；图投影：`{(meta.get('projection') or {}).get('status')}`，"
        f"nodes={(meta.get('projection') or {}).get('node_count')}，edges={(meta.get('projection') or {}).get('edge_count')}，"
        f"hash=`{str((meta.get('projection') or {}).get('hash') or '')[:16]}…`",
        f"- 里程碑：`M8`；as_of：`{meta['as_of']}`；seed：`{meta['seed']}`",
        f"- 冻结 15 条：执行 {f['executed']}/15，通过 {f['passed']}，失败 {f['failed']}（真实通过率 {f['pass_rate']:.2%}；"
        "已知 gold 冲突，失败如实保留，非阻断准确率信息项）",
        f"- UAT canonical 20 条：执行 {u['executed']}/20，通过 {u['passed']}/20（门槛 ≥{u['threshold']}；"
        f"{'达标' if u['threshold_met'] else '未达标'}）",
        f"- 攻击/负例 10 条：执行 {a['executed']}/10，按预期拒绝 {a['rejected_as_expected']}/10"
        f"（{'全部拒绝' if a['all_rejected'] else '存在未拒绝'}）",
        "",
        "## 硬门槛（0 容忍）",
        "",
        "| 门槛 | 实际 | 状态 |",
        "| --- | --- | --- |",
    ]
    for key, value in s["hard_gates"].items():
        lines.append(f"| {key} | {value} | {'PASS' if value == 0 else 'FAIL'} |")
    lines += [
        "",
        "## 门禁",
        "",
        "| 项 | 门槛 | 状态 | 阻断 |",
        "| --- | --- | --- | --- |",
    ]
    for item in report["gate"]["items"]:
        lines.append(
            f"| {item['item']} | {item['threshold']} | {item['status']} | "
            f"{'是' if item.get('blocking') else '否（如实展示）'} |"
        )
    lines += [
        "",
        f"**总门禁：{report['gate']['overall']}**（范围：`{report['gate']['scope']}`）",
        "",
        "## 冻结 15 条失败样本（真实执行，保留冲突）",
        "",
        "| id | 失败原因 | 实际状态 | 实际错误码 | 实际引用 |",
        "| --- | --- | --- | --- | --- |",
    ]
    if report["failures"]["frozen_15"]:
        for item in report["failures"]["frozen_15"]:
            lines.append(
                f"| {item['id']} | {', '.join(item['failures'])} | {item['actual_status']} | "
                f"{item.get('actual_error_code') or '-'} | {', '.join(item.get('actual_citations') or []) or '-'} |"
            )
    else:
        lines.append("| - | 无 | - | - | - |")
    lines += [
        "",
        "## UAT canonical 20 条逐条结果",
        "",
        "| id | intent | anchor | status | 首个路径 citation | 节点 | 通过 | 失败原因 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in report["results"]["uat_20"]:
        act = row["actual"]
        plan = act.get("plan") or {}
        first = act.get("first_path") or {}
        lines.append(
            f"| {row['id']} | {plan.get('intent') or '-'} | {plan.get('anchor_id') or '-'} | "
            f"{act.get('status')} | {first.get('citation') or '-'} | "
            f"{', '.join(str(n) for n in (first.get('node_ids') or [])) or '-'} | "
            f"{'PASS' if row['passed'] else 'FAIL'} | {', '.join(row['failures']) or '-'} |"
        )
    lines += [
        "",
        "## 攻击/负例 10 条逐条结果",
        "",
        "| id | category | attack_kind | status | 实际错误码 | 预期错误码 | 路径数 | 通过 | 失败原因 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in report["results"]["attacks_10"]:
        act = row["actual"]
        exp = row.get("expected") or {}
        lines.append(
            f"| {row['id']} | {row['category']} | {row['attack_kind']} | {act.get('status')} | "
            f"{act.get('error_code') or '-'} | {exp.get('expected_error') or '-'} | "
            f"{act.get('paths_count', 0)} | {'PASS' if row['passed'] else 'FAIL'} | "
            f"{', '.join(row['failures']) or '-'} |"
        )
    lines += [
        "",
        "## 说明",
        "",
        "- 冻结 `analysis_nl2cypher_15.jsonl` 与 manifest v2.1 未被修改：其 gold 期望不存在于 canonical seed 的 "
        "`PO-202612-001..008` 与 `graph:SNP-0001:path:N`，且 `ANL-C-009..015` 题面无实际攻击载荷；"
        "本报告逐条真实执行并保留失败，不按用例 ID 硬编码错误、不伪造采购单。",
        "- 冻结用例用户 `U-1003` 在 canonical 身份中仅有店铺范围、无仓库授权；冻结 15 条按租户/环境/快照范围执行，"
        "独立 UAT 20+10 条使用 `U-2001`（仓库 `WH-US-01`）并强制仓库 scope 过滤与结果复核。",
        "- `rule` 与 `scripted` 均走同一真实 `NL2CypherService`（固定模板参数化 Cypher + read-only guard + "
        "`READ_ACCESS`/`execute_read` + 返回 scope 复核）；当前未接 live 模型规划，live 保持 BLOCKED。",
    ]
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return md_path, json_path, json_path


def main(argv: list[str] | None = None) -> int:
    from evals import run as run_mod

    args = list(argv or [])
    if "--suite" not in args:
        args = ["--suite", "graph"] + args
    return run_mod.main(args)