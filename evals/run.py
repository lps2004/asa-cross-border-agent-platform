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


def build_report(suite: str, mode: str, out_path: Path | None = None) -> dict[str, Any]:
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
    parser.add_argument("--suite", choices=("supply", "aftersales", "multiagent", "analysis", "all", "golden"), default="supply")
    parser.add_argument("--mode", choices=("rule", "scripted", "live"), default="rule")
    parser.add_argument("--out", default=None)
    parser.add_argument("--strict", action="store_true", help="exit 1 when dataset suite is not executed/failed")
    args = parser.parse_args(argv)
    out_path = Path(args.out)
    if not out_path.is_absolute():
        out_path = ROOT / out_path
    suite = "supply" if args.suite == "golden" else args.suite
    report = build_report(suite, args.mode, out_path)
    md_path, json_path, trace_path = write_report(report, out_path)
    print(json.dumps({
        "markdown": str(md_path),
        "json": str(json_path),
        "trace": str(trace_path),
        "manifest_ok": report["meta"]["manifest_ok"],
        "rule_core": report["summary"]["rule_core"]["status"],
        "dataset_suite": report["gate"]["overall"],
        "rule_core_passed": report["gate"]["rule_core_passed"],
    }, ensure_ascii=False))
    if not report["meta"]["manifest_ok"] or not report["gate"]["rule_core_passed"]:
        return 1
    if args.strict and report["gate"]["overall"] != "PASS":
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())