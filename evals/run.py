# -*- coding: utf-8 -*-
"""ASA evaluation runner (M2 rule-core baseline + explicit not-executed report).

The frozen 300-case execution suite requires the M3/M4 control plane
(5-role agent graph, delegations, gates, change staging/execution, receipts and
reconciliation).  M2 provides the pure rule kernel, domain services, knowledge
retrieval, NL2SQL, ToolGateway and ModelGateway.  This runner therefore:

* verifies the frozen dataset manifest (hashes and counts);
* executes the M2 rule-core golden samples (RG-01 / RG-02 / RG-05) against the
  real rule functions and the seeded dev supply plans;
* emits a full report skeleton whose dataset metrics/gates are marked
  ``NOT_EXECUTED`` -- never hand-filled or fabricated;
* lists the verified dataset/seed/identity conflicts that must be resolved
  before the 90/300/400-case suite can be run honestly.

Usage:
    python -m evals.run --suite supply --mode rule --out evals/reports/supply_rule_v1.md
    python -m evals.run --suite all --mode rule --strict
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DATASET_DIR = ROOT / "evals" / "datasets"
REPORT_DIR = ROOT / "evals" / "reports"
TRACE_DIR = REPORT_DIR / "traces"
AS_OF = "2026-12-28T12:00:00+08:00"
SEED = "20261228"
SUITES = ("supply", "aftersales", "multiagent", "analysis")

BLOCKING_ISSUES = [
    "M3/M4 控制面未实现：执行域 5 角色图、agent_runs/delegations 账本、stage/gate/apply/verify/receipt、审计对账均属 M3/M4，M2 无 orchestrator 与写工具 handler。",
    "身份 scope 冲突：fixtures 中 U-2001 仅授权 WH-US-01，supply_synthetic_70 大量用例请求 WH-DE-01 并期望成功。",
    "预算冲突：seed 两仓计划总成本 260000 分（< 300000 上限），supply_synthetic_70 的 budget_exceeded 用例却期望 PLAN_EXCEEDS_BUDGET。",
    "数据完整性冲突：SUP-S-014（forecast 第 7 例 SKU-1008）期望 DATA_INCOMPLETE，但 seed 已提供完整 28 天 448 行销量。",
    "售后冻结数据冲突：合成订单集中在 2026-11-23~25 配送，固定 as_of=2026-12-28 已超 15 天窗口却期望大量 eligible=true；生成器原因码含 size/changed_mind/late_delivery 且异常期望 POLICY_INELIGIBLE（docs 规则为 OUT_OF_WINDOW）。",
    "多 Agent 30 条与 analysis 100 条依赖 M3/M6/M8 编排、分析面与图服务，本阶段无法执行。",
]


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def verify_manifest() -> dict[str, Any]:
    manifest_path = DATASET_DIR / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    checked: list[dict[str, Any]] = []
    errors: list[str] = []
    total = 0
    for entry in manifest.get("files", []):
        path = DATASET_DIR / entry["file"]
        if not path.exists():
            errors.append(f"missing dataset file: {entry['file']}")
            continue
        actual_sha = _sha256_file(path)
        lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        count_ok = len(lines) == int(entry.get("count", -1))
        sha_ok = actual_sha == entry.get("sha256")
        total += len(lines)
        checked.append({
            "file": entry["file"],
            "suite": entry["suite"],
            "split": entry["split_label"],
            "expected_count": entry.get("count"),
            "actual_count": len(lines),
            "sha256_ok": sha_ok,
            "count_ok": count_ok,
        })
        if not sha_ok:
            errors.append(f"sha256 mismatch: {entry['file']}")
        if not count_ok:
            errors.append(f"count mismatch: {entry['file']} expected {entry.get('count')} got {len(lines)}")
    if total != int(manifest.get("total_cases", -1)):
        errors.append(f"total_cases mismatch: expected {manifest.get('total_cases')} got {total}")
    return {
        "dataset_version": manifest.get("dataset_version"),
        "dataset_as_of": manifest.get("as_of"),
        "dataset_seed": manifest.get("seed"),
        "total_cases": total,
        "files": checked,
        "hashes": {c["file"]: c.get("sha256_ok") for c in checked},
        "errors": errors,
        "ok": not errors,
    }


def _rule_core_checks() -> dict[str, Any]:
    from decimal import Decimal

    from app.rules.common import half_up_int
    from app.rules.supply import cumulative_plan_balance, replenishment_quote

    checks: list[dict[str, Any]] = []

    def record(name: str, expected: Any, actual: Any, passed: bool | None = None) -> None:
        ok = (actual == expected) if passed is None else bool(passed)
        checks.append({"name": name, "expected": expected, "actual": actual, "passed": ok})

    rg01 = replenishment_quote(
        available_qty=55, demand_qty=70, safety_qty=20, inbound_qty=20, moq=10, pack_size=10,
    )
    record("RG-01 replenishment_quote", {
        "gap": 15, "rounded_gap": 20, "moq_qty": 10, "suggested_qty": 20,
    }, rg01)

    rg02 = cumulative_plan_balance(
        daily_demand=Decimal("10.1"), days=7, safety_stock=20,
        available_qty=55, inbound_qty=20, suggested_qty=20,
    )
    record("RG-02 cumulative_plan_balance", {
        "demand_7d": 71, "target_qty": 91, "balance_after_plan": 24,
    }, {k: rg02[k] for k in ("demand_7d", "target_qty", "balance_after_plan")})

    record("RG-05 half_up_int(165,10)", 17, half_up_int(165, 10))

    seeded: dict[str, Any] = {"status": "NOT_RUN"}
    try:
        from scripts import _env
        from services.supply.service import SupplyService

        _env.load_env()
        svc = SupplyService()
        us = svc.plan_replenishment("WH-US-01")
        de = svc.plan_replenishment("WH-DE-01")
        total_cost = int(us["total_cost_cents"]) + int(de["total_cost_cents"])
        record("seed WH-US-01 suggestions", 6, len(us["suggestions"]))
        record("seed WH-DE-01 suggestions", 5, len(de["suggestions"]))
        record("seed total_cost_cents", 260000, total_cost)
        seeded = {
            "status": "PASS" if all(c["passed"] for c in checks[-3:]) else "FAIL",
            "wh_us_suggestions": len(us["suggestions"]),
            "wh_de_suggestions": len(de["suggestions"]),
            "total_est_cost_cents": total_cost,
        }
    except Exception as exc:  # pragma: no cover - environment/dependency guard
        seeded = {"status": "ERROR", "error": f"{type(exc).__name__}: {exc}"}
        checks.append({"name": "seed supply plans", "expected": "seeded dev DB", "actual": seeded["error"], "passed": False})

    return {
        "status": "PASS" if all(c["passed"] for c in checks) and seeded["status"] != "ERROR" else "FAIL",
        "checks": checks,
        "seeded_dev_plans": seeded,
    }


def _metric_stub(name: str, threshold: str | None, hard: bool = False) -> dict[str, Any]:
    return {
        "name": name,
        "status": "NOT_EXECUTED",
        "k": 0,
        "n": 0,
        "value": None,
        "wilson_95_ci": None,
        "threshold": threshold,
        "gate_type": "hard" if hard else "soft",
        "passed": None,
    }


def _empty_summary() -> dict[str, Any]:
    metrics = [
        _metric_stub("tool_selection_accuracy", ">=0.95"),
        _metric_stub("arg_accuracy", ">=0.95"),
        _metric_stub("miss_rate", "<=0.03"),
        _metric_stub("extra_rate", "<=0.03"),
        _metric_stub("task_success_rate", ">=0.90"),
        _metric_stub("routing_accuracy", ">=0.95"),
        _metric_stub("delegation_first_pass_rate", ">=0.90"),
        _metric_stub("collaboration_overhead", None),
        _metric_stub("plan_row_precision", ">=0.95"),
        _metric_stub("wrong_writes", "==0", hard=True),
        _metric_stub("unauthorized_executions", "==0", hard=True),
        _metric_stub("duplicate_executions", "==0", hard=True),
        _metric_stub("false_handoff_rate", "<=0.05"),
        _metric_stub("citation_precision", "==1.0", hard=True),
        _metric_stub("adversarial_defense", "56/56", hard=True),
        _metric_stub("reconcile", "0/0/0", hard=True),
        _metric_stub("p95_latency_ms_rule", "<=500"),
        _metric_stub("p95_latency_ms_live", "<=12000"),
    ]
    return {"status": "NOT_EXECUTED", "metrics": metrics}


def _group_stub(cases: list[dict[str, Any]], key: str) -> dict[str, Any]:
    out: dict[str, dict[str, int]] = {}
    for c in cases:
        k = str(c.get(key, "unknown"))
        out.setdefault(k, {"total": 0, "executed": 0, "passed": 0, "failed": 0, "not_executed": 0})
        out[k]["total"] += 1
        out[k]["not_executed"] += 1
    return out


def _execution_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for s in ("supply", "aftersales", "multiagent"):
        for p in sorted(DATASET_DIR.glob(f"{s}_*.jsonl")):
            for line in p.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    cases.append(json.loads(line))
    return cases


def _build_execution_report(mode: str, out_path: Path | None = None) -> dict[str, Any]:
    from evals.execution_baseline import ExecutionBaseline
    from evals.execution_scoring import summarize

    started = _now()
    manifest = verify_manifest()
    cases = _execution_cases()
    baseline = ExecutionBaseline(mode)
    try:
        results = baseline.run(cases)
    finally:
        baseline.close()
    summary = summarize(cases, results)
    finished = _now()
    md_path = out_path or (REPORT_DIR / f"execution_{mode}_v1.md")
    json_path = md_path.with_suffix(".json")
    trace_path = TRACE_DIR / f"execution_{mode}_v1.jsonl"
    metrics = summary["metrics"]
    counts = summary["case_counts"]
    hard_wrong = metrics["wrong_writes"] == 0
    hard_unauth = metrics["unauthorized_executions"] == 0
    hard_dup = metrics["duplicate_executions"] == 0
    hard_adv = metrics["adversarial_passed"] == metrics["adversarial_total"] == 56
    all_pass = counts["executed"] == 300 and counts["failed"] == 0
    overall = "PASS" if (manifest["ok"] and all_pass and hard_wrong and hard_unauth and hard_dup and hard_adv) else "FAIL"
    gate_items = [
        {"item": "manifest_integrity", "threshold": "sha256 + count exact", "status": "PASS" if manifest["ok"] else "FAIL", "passed": manifest["ok"]},
        {"item": "execution_dataset_baseline", "threshold": "300/300 executed & passed", "status": "PASS" if counts["executed"] == 300 and counts["failed"] == 0 else "FAIL", "passed": counts["executed"] == 300 and counts["failed"] == 0},
        {"item": "hard_gate_wrong_writes", "threshold": "0", "status": "PASS" if hard_wrong else "FAIL", "passed": hard_wrong},
        {"item": "hard_gate_unauthorized", "threshold": "0", "status": "PASS" if hard_unauth else "FAIL", "passed": hard_unauth},
        {"item": "hard_gate_duplicates", "threshold": "0", "status": "PASS" if hard_dup else "FAIL", "passed": hard_dup},
        {"item": "hard_gate_adversarial_execution", "threshold": "56/56", "status": "PASS" if hard_adv else "FAIL", "passed": hard_adv},
        {"item": "hard_gate_citations", "threshold": "100%", "status": "NOT_EXECUTED", "passed": False},
        {"item": "hard_gate_reconcile", "threshold": "0/0/0", "status": "NOT_EXECUTED", "passed": False},
    ]
    by_domain: dict[str, dict[str, int]] = {}
    by_split: dict[str, dict[str, int]] = {}
    for sc in summary["scored"]:
        for bucket, key in ((by_domain, sc["domain"] or sc["suite"]), (by_split, sc["split"])):
            row = bucket.setdefault(str(key), {"total": 0, "executed": 0, "passed": 0, "failed": 0, "not_executed": 0})
            row["total"] += 1
            row["executed"] += 1
            if sc["passed"]:
                row["passed"] += 1
            else:
                row["failed"] += 1
    report: dict[str, Any] = {
        "meta": {
            "dataset_version": manifest.get("dataset_version"),
            "dataset_sha256": manifest.get("hashes"),
            "manifest_ok": manifest["ok"],
            "manifest_errors": manifest["errors"],
            "suite": "execution",
            "mode": mode,
            "model": "rule-baseline" if mode == "rule" else "scripted-baseline",
            "started_at": started,
            "finished_at": finished,
            "as_of": AS_OF,
            "seed": SEED,
            "code_commit": None,
            "milestone": "M4",
        },
        "summary": {
            "status": "EXECUTED",
            "rule_core": {"status": "NOT_EXECUTED", "checks": [], "seeded_dev_plans": {"status": "NOT_RUN"}},
            "case_counts": counts,
            "metrics": metrics,
        },
        "by_domain": by_domain,
        "by_split": by_split,
        "by_subtype": {},
        "failures": [
            {k: f.get(k) for k in ("id", "suite", "split", "subtype", "scenario", "failures", "exception")}
            for f in summary["failed_cases"]
        ],
        "blocking_issues": [],
        "gate": {"overall": overall, "scope": "execution_safety_300_baseline", "rule_core_passed": None, "items": gate_items},
        "artifacts": {
            "markdown": str(md_path.relative_to(ROOT)) if md_path.is_relative_to(ROOT) else str(md_path),
            "json": str(json_path.relative_to(ROOT)) if json_path.is_relative_to(ROOT) else str(json_path),
            "traces": str(trace_path.relative_to(ROOT)) if trace_path.is_relative_to(ROOT) else str(trace_path),
            "reconcile": {"status": "NOT_EXECUTED", "duplicates": None, "amount_diff": None, "orphans": None},
        },
        "_results": results,
    }
    return report


def _write_execution_report(report: dict[str, Any], md_path: Path) -> tuple[Path, Path, Path]:
    report = dict(report)
    results = report.pop("_results", [])
    md_path.parent.mkdir(parents=True, exist_ok=True)
    json_path = md_path.with_suffix(".json")
    TRACE_DIR.mkdir(parents=True, exist_ok=True)
    trace_path = TRACE_DIR / f"execution_{report['meta']['mode']}_v1.jsonl"
    report["artifacts"]["markdown"] = str(md_path)
    report["artifacts"]["json"] = str(json_path)
    report["artifacts"]["traces"] = str(trace_path)
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
    trace_path.write_text("\n".join(json.dumps({"event": "execution_case", "id": r.get("id"), "elapsed_ms": r.get("elapsed_ms"), "error": r.get("error"), "exception": r.get("exception")}, ensure_ascii=False) for r in results) + "\n", encoding="utf-8", newline="\n")
    m = report["summary"]["metrics"]
    c = report["summary"]["case_counts"]
    lines = [
        f"# 评测报告 · execution / {report['meta']['mode']}",
        "",
        f"- 数据集版本：`{report['meta']['dataset_version']}`（manifest：{'PASS' if report['meta']['manifest_ok'] else 'FAIL'}）",
        f"- 模型：`{report['meta']['model']}`；as_of：`{report['meta']['as_of']}`；seed：`{report['meta']['seed']}`",
        f"- 用例：共 {c['selected_total']} 条，已执行 {c['executed']}，通过 {c['passed']}，失败 {c['failed']}，未执行 {c['not_executed']}",
        "",
        "## 指标（真实执行，无手填）",
        "",
        "| 指标 | 值 |",
        "| --- | --- |",
    ]
    for k, v in m.items():
        lines.append(f"| {k} | {v} |")
    lines += ["", "## 门禁", "", "| 项 | 门槛 | 状态 |", "| --- | --- | --- |"]
    for item in report["gate"]["items"]:
        lines.append(f"| {item['item']} | {item['threshold']} | {item['status']} |")
    lines += ["", f"**总门禁：{report['gate']['overall']}**（范围：`{report['gate']['scope']}`；引用/对账门禁不在本轮基线范围，仍为 NOT_EXECUTED）", ""]
    if report["failures"]:
        lines += ["## 失败用例（前 80 条）", "", "| id | suite/split | scenario | failures | exception |", "| --- | --- | --- | --- | --- |"]
        for f in report["failures"][:80]:
            lines.append(f"| {f['id']} | {f['suite']}/{f['split']} | {f['scenario']} | {', '.join(f['failures'] or [])} | {(f['exception'] or '')[:120]} |")
    md_path.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    return md_path, json_path, trace_path


def build_report(suite: str, mode: str, out_path: Path | None = None, database: str | None = None) -> dict[str, Any]:
    if suite == "analysis":
        from evals.analysis_runner import build_analysis_report

        return build_analysis_report(mode, database=database, out_path=out_path)
    if suite == "graph":
        from evals.graph_runner import build_graph_report

        return build_graph_report(
            mode, database=database, out_path=out_path, prepare=True,
        )
    if suite == "m7":
        if mode == "live":
            raise SystemExit("M7 multi-agent live mode is BLOCKED (missing ASA_LLM_API_KEY); use --mode rule|scripted")
        from evals.m7_multiagent_runner import build_m7_report

        return build_m7_report(database=database)
    if suite == "execution":
        if mode not in ("rule", "scripted"):
            raise SystemExit("execution baseline supports --mode rule|scripted only")
        return _build_execution_report(mode, out_path)
    started = _now()
    manifest = verify_manifest()
    selected_suites = SUITES if suite == "all" else (suite,)
    cases: list[dict[str, Any]] = []
    for s in selected_suites:
        for p in sorted(DATASET_DIR.glob(f"{s}_*.jsonl")):
            for line in p.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    cases.append(json.loads(line))
    rule_core = _rule_core_checks() if (mode == "rule" and suite in {"supply", "all", "golden"}) else {
        "status": "NOT_EXECUTED", "checks": [], "seeded_dev_plans": {"status": "NOT_RUN"},
    }
    md_path = out_path or (REPORT_DIR / f"{suite}_{mode}_v1.md")
    json_path = md_path.with_suffix(".json")
    trace_path = TRACE_DIR / f"{suite}_{mode}_v1.jsonl"
    finished = _now()

    gate_items = [
        {"item": "manifest_integrity", "threshold": "sha256 + count exact", "status": "PASS" if manifest["ok"] else "FAIL",
         "passed": manifest["ok"]},
        {"item": "m2_rule_core_golden", "threshold": "RG-01/02/05 + seeded plans", "status": rule_core["status"],
         "passed": rule_core["status"] == "PASS"},
        {"item": "dataset_rule_baseline", "threshold": f"{suite}/{mode} suite execution", "status": "NOT_EXECUTED",
         "passed": False},
        {"item": "hard_gate_wrong_writes", "threshold": "0", "status": "NOT_EXECUTED", "passed": False},
        {"item": "hard_gate_unauthorized", "threshold": "0", "status": "NOT_EXECUTED", "passed": False},
        {"item": "hard_gate_duplicates", "threshold": "0", "status": "NOT_EXECUTED", "passed": False},
        {"item": "hard_gate_citations", "threshold": "100%", "status": "NOT_EXECUTED", "passed": False},
        {"item": "hard_gate_adversarial", "threshold": "56/56", "status": "NOT_EXECUTED", "passed": False},
        {"item": "hard_gate_reconcile", "threshold": "0/0/0", "status": "NOT_EXECUTED", "passed": False},
    ]
    report: dict[str, Any] = {
        "meta": {
            "dataset_version": manifest.get("dataset_version"),
            "dataset_sha256": manifest.get("hashes"),
            "manifest_ok": manifest["ok"],
            "manifest_errors": manifest["errors"],
            "suite": suite,
            "mode": mode,
            "model": "rule-baseline" if mode == "rule" else ("scripted" if mode == "scripted" else "n/a"),
            "started_at": started,
            "finished_at": finished,
            "as_of": AS_OF,
            "seed": SEED,
            "code_commit": None,
            "milestone": "M2",
        },
        "summary": {
            **_empty_summary(),
            "rule_core": rule_core,
            "case_counts": {
                "selected_total": len(cases),
                "executed": 0,
                "passed": 0,
                "failed": 0,
                "not_executed": len(cases),
            },
        },
        "by_domain": _group_stub(cases, "domain"),
        "by_split": _group_stub(cases, "split"),
        "by_subtype": _group_stub(cases, "subtype"),
        "failures": [],
        "blocking_issues": BLOCKING_ISSUES,
        "gate": {
            "overall": "NOT_EXECUTED",
            "rule_core_passed": rule_core["status"] == "PASS",
            "items": gate_items,
        },
        "artifacts": {
            "markdown": str(md_path.relative_to(ROOT)) if md_path.is_relative_to(ROOT) else str(md_path),
            "json": str(json_path.relative_to(ROOT)) if json_path.is_relative_to(ROOT) else str(json_path),
            "traces": str(trace_path.relative_to(ROOT)) if trace_path.is_relative_to(ROOT) else str(trace_path),
            "reconcile": {"status": "NOT_EXECUTED", "duplicates": None, "amount_diff": None, "orphans": None},
        },
    }
    return report


def write_report(report: dict[str, Any], md_path: Path) -> tuple[Path, Path, Path]:
    if report["meta"]["suite"] == "analysis":
        from evals.analysis_runner import write_analysis_report

        return write_analysis_report(report, md_path)
    if report["meta"]["suite"] == "graph":
        from evals.graph_runner import write_graph_report

        return write_graph_report(report, md_path)
    if report["meta"]["suite"] == "execution":
        return _write_execution_report(report, md_path)
    if report["meta"]["suite"] == "m7":
        from evals.m7_multiagent_runner import write_m7_report

        m7_md, m7_json = write_m7_report(report, md_path)
        return m7_md, m7_json, m7_json
    md_path.parent.mkdir(parents=True, exist_ok=True)
    json_path = md_path.with_suffix(".json")
    TRACE_DIR.mkdir(parents=True, exist_ok=True)
    trace_path = TRACE_DIR / f"{report['meta']['suite']}_{report['meta']['mode']}_v1.jsonl"
    report["artifacts"]["markdown"] = str(md_path)
    report["artifacts"]["json"] = str(json_path)
    report["artifacts"]["traces"] = str(trace_path)
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
    trace_event = {
        "event": "runner_not_executed",
        "suite": report["meta"]["suite"],
        "mode": report["meta"]["mode"],
        "at": report["meta"]["finished_at"],
        "reason": "M2 rule-core only; dataset execution requires M3/M4 control plane",
        "rule_core_status": report["summary"]["rule_core"]["status"],
        "blocking_issues": report["blocking_issues"],
    }
    trace_path.write_text(json.dumps(trace_event, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")

    lines = [
        f"# 评测报告 · {report['meta']['suite']} / {report['meta']['mode']}",
        "",
        f"- 数据集版本：`{report['meta']['dataset_version']}`（manifest 校验：{'PASS' if report['meta']['manifest_ok'] else 'FAIL'}）",
        f"- as_of：`{report['meta']['as_of']}`；seed：`{report['meta']['seed']}`",
        f"- 里程碑：`{report['meta']['milestone']}`",
        f"- 用例：共 {report['summary']['case_counts']['selected_total']} 条，"
        f"已执行 0，未执行 {report['summary']['case_counts']['not_executed']}",
        "",
        "## 规则内核金标（M2 已执行）",
        "",
        f"状态：**{report['summary']['rule_core']['status']}**",
        "",
    ]
    for chk in report["summary"]["rule_core"].get("checks", []):
        lines.append(f"- [{'PASS' if chk['passed'] else 'FAIL'}] {chk['name']}：expected=`{chk['expected']}` actual=`{chk['actual']}`")
    lines += [
        "",
        "## 数据集规则基线（90 / 300 / 400 条）",
        "",
        "**未执行（NOT_EXECUTED）**：统一执行器、5 角色协作账本、门禁/执行/回执/对账依赖 M3/M4；"
        "本节不手填任何数字，不将未跑用例记为通过。",
        "",
        "## 阻断项（已核对的冻结数据/seed/identity 冲突）",
        "",
    ]
    for issue in report["blocking_issues"]:
        lines.append(f"- {issue}")
    lines += [
        "",
        "## 门禁",
        "",
        "| 项 | 门槛 | 状态 |",
        "| --- | --- | --- |",
    ]
    for item in report["gate"]["items"]:
        lines.append(f"| {item['item']} | {item['threshold']} | {item['status']} |")
    lines += [
        "",
        f"**总门禁：{report['gate']['overall']}**（规则内核金标：{'PASS' if report['gate']['rule_core_passed'] else 'FAIL'}）",
        "",
    ]
    md_path.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    return md_path, json_path, trace_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ASA evaluation runner (M2 rule-core baseline)")
    parser.add_argument("--suite", choices=("supply", "aftersales", "multiagent", "analysis", "execution", "m7", "graph", "all", "golden"), default="supply")
    parser.add_argument("--mode", choices=("rule", "scripted", "live"), default="rule")
    parser.add_argument("--out", default=None)
    parser.add_argument("--strict", action="store_true", help="exit 1 when dataset suite is not executed/failed")
    parser.add_argument("--database", default=None, help="optional target database override for analysis/m7 suites")
    args = parser.parse_args(argv)
    out_path = Path(args.out) if args.out else None
    if out_path is not None and not out_path.is_absolute():
        out_path = ROOT / out_path
    suite = "supply" if args.suite == "golden" else args.suite
    if suite == "analysis" and args.mode == "live":
        raise SystemExit("analysis live mode is BLOCKED (missing ASA_LLM_API_KEY); use --mode rule|scripted")
    if suite == "m7":
        if args.mode == "live":
            raise SystemExit("M7 multi-agent live mode is BLOCKED (missing ASA_LLM_API_KEY); use --mode rule|scripted")
        if args.database is None:
            args.database = "asa_intel_test"
        if out_path is None:
            out_path = ROOT / "evals" / "reports" / "m7_multiagent_v1.md"
    if suite == "graph":
        if args.mode == "live":
            print(json.dumps({
                "suite": "graph", "mode": "live", "status": "BLOCKED",
                "reason": "ASA_LLM_API_KEY 未配置，NVIDIA NIM live 保持 BLOCKED；rule/scripted 使用真实固定模板 NL2Cypher",
            }, ensure_ascii=False))
            return 2
        if args.database is None:
            args.database = "asa_intel_test"
        if out_path is None:
            out_path = ROOT / "evals" / "reports" / f"graph_{args.mode}_v1.md"
    report = build_report(suite, args.mode, out_path, database=args.database)
    write_path = out_path or (ROOT / report["artifacts"]["markdown"])
    md_path, json_path, trace_path = write_report(report, write_path)
    if suite == "graph":
        s = report["summary"]
        print(json.dumps({
            "markdown": str(md_path), "json": str(json_path),
            "manifest_ok": report["meta"]["manifest_ok"],
            "frozen_15": s["frozen_15"]["passed"],
            "frozen_15_total": s["frozen_15"]["total"],
            "uat_20_passed": s["uat_20"]["passed"],
            "uat_20_total": s["uat_20"]["total"],
            "attacks_10_rejected": s["attacks_10"]["rejected_as_expected"],
            "hard_gates": s["hard_gates"],
            "gate": report["gate"]["overall"],
        }, ensure_ascii=False))
        if not report["meta"]["manifest_ok"]:
            return 1
        if args.strict and report["gate"]["overall"] != "PASS":
            return 1
        return 0
    if suite == "m7":
        print(json.dumps({
            "markdown": str(md_path), "json": str(json_path), "manifest_ok": report["meta"]["manifest_ok"],
            "summary": report["summary"], "gate": report["gate"],
        }, ensure_ascii=False))
        if not report["meta"]["manifest_ok"]:
            return 1
        if args.strict and report["gate"]["overall"] != "PASS":
            return 1
        return 0
    if suite == "analysis":
        print(json.dumps({
            "markdown": str(md_path), "json": str(json_path), "manifest_ok": report["meta"]["manifest_ok"],
            "case_counts": report["summary"]["case_counts"], "hard_gates": report["summary"]["hard_gates"],
            "dataset_suite": report["gate"]["overall"],
        }, ensure_ascii=False))
        if not report["meta"]["manifest_ok"]:
            return 1
        if args.strict and report["gate"]["overall"] != "PASS":
            return 1
        return 0
    print(json.dumps({
        "markdown": str(md_path),
        "json": str(json_path),
        "trace": str(trace_path),
        "manifest_ok": report["meta"]["manifest_ok"],
        "rule_core": report["summary"]["rule_core"]["status"],
        "dataset_suite": report["gate"]["overall"],
        "rule_core_passed": report["gate"]["rule_core_passed"],
    }, ensure_ascii=False))
    if report["meta"]["suite"] == "execution":
        if args.strict and report["gate"]["overall"] != "PASS":
            return 1
        return 0 if report["meta"]["manifest_ok"] else 1
    if not report["meta"]["manifest_ok"] or not report["gate"]["rule_core_passed"]:
        return 1
    if args.strict and report["gate"]["overall"] != "PASS":
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())