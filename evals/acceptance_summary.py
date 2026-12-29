# -*- coding: utf-8 -*-
"""M9 full 400-case acceptance summary (rule/scripted coverage + honest gold boundaries).

Run: python -m evals.acceptance_summary
Writes: evals/reports/full_400_v1.json and evals/reports/full_400_v1.md
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
REPORT_DIR = ROOT / "evals" / "reports"
OUT_JSON = REPORT_DIR / "full_400_v1.json"
OUT_MD = REPORT_DIR / "full_400_v1.md"


def _now() -> str:
    return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")


def _load(name: str) -> dict[str, Any]:
    path = REPORT_DIR / name
    if not path.is_file():
        raise FileNotFoundError(f"missing report: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def _sha(name: str) -> str:
    return hashlib.sha256((REPORT_DIR / name).read_bytes()).hexdigest()


def build_summary() -> dict[str, Any]:
    from evals.run import verify_manifest

    manifest = verify_manifest()
    if not manifest.get("ok"):
        raise AssertionError(f"frozen dataset manifest invalid: {manifest.get('errors')}")

    exec_rule = _load("execution_rule_v1.json")
    exec_scripted = _load("execution_scripted_v1.json")
    exec_live_blocked = _load("execution_live_v1_blocked.json")
    ana_rule = _load("analysis_rule_v1.json")
    ana_scripted = _load("analysis_scripted_v1.json")
    graph_rule = _load("graph_rule_v1.json")
    graph_scripted = _load("graph_scripted_v1.json")
    m7 = _load("m7_multiagent_v1.json")
    uat26 = _load("uat_26_numeric_citations_v1.json")
    topic = _load("uat_26_topic_f1.json")

    def _assert_exec(label: str, rep: dict[str, Any]) -> None:
        counts = rep["summary"]["case_counts"]
        assert counts["selected_total"] == 300 and counts["executed"] == 300, label
        assert counts["passed"] == 300 and counts["failed"] == 0, label
        metrics = rep["summary"]["metrics"]
        assert metrics["wrong_writes"] == 0 and metrics["unauthorized_executions"] == 0, label
        assert metrics["duplicate_executions"] == 0, label
        assert metrics["adversarial_passed"] == 56 and metrics["adversarial_total"] == 56, label
        assert rep["gate"]["overall"] == "PASS", label

    _assert_exec("execution_rule", exec_rule)
    _assert_exec("execution_scripted", exec_scripted)
    assert exec_live_blocked.get("status") == "BLOCKED"
    assert exec_live_blocked.get("reason") == "MISSING_ENV_ASA_LLM_API_KEY"

    def _assert_ana(label: str, rep: dict[str, Any]) -> None:
        counts = rep["summary"]["case_counts"]
        assert counts["selected_total"] == 100 and counts["executable_target"] == 85, label
        assert counts["executed"] == 85 and counts["not_executed"] == 15, label
        assert counts["passed"] == 18 and counts["failed"] == 67, label
        assert rep["summary"]["hard_gates_ok"] is True, label
        assert all(v == 0 for v in rep["summary"]["hard_gates"].values()), label
        assert rep["gate"]["overall"] == "PASS", label

    _assert_ana("analysis_rule", ana_rule)
    _assert_ana("analysis_scripted", ana_scripted)

    def _assert_graph(label: str, rep: dict[str, Any]) -> None:
        summary = rep["summary"]
        assert summary["frozen_15"]["total"] == 15 and summary["frozen_15"]["executed"] == 15, label
        assert summary["frozen_15"]["passed"] == 1 and summary["frozen_15"]["failed"] == 14, label
        assert summary["uat_20"]["total"] == 20 and summary["uat_20"]["passed"] == 20, label
        assert summary["attacks_10"]["total"] == 10 and summary["attacks_10"]["all_rejected"] is True, label
        assert summary["hard_gates_ok"] is True, label
        assert all(v == 0 for v in summary["hard_gates"].values()), label
        assert rep["gate"]["overall"] == "PASS", label

    _assert_graph("graph_rule", graph_rule)
    _assert_graph("graph_scripted", graph_scripted)

    m7_summary = m7["summary"]
    assert m7_summary["total_cases"] == 20 and m7_summary["executed"] == 20 and m7_summary["passed"] == 20
    assert m7_summary["faults_total"] == 6 and m7_summary["faults_passed"] == 6
    assert all(v == 0 for v in m7_summary["hard_gates"].values())
    assert m7["gate"]["overall"] == "PASS"

    assert uat26.get("ok") is True and uat26.get("hard_gates_all_zero") is True
    canonical = uat26["canonical_checks"]
    assert canonical["passed"] == canonical["total"]
    assert topic["gate"] == "PASS" and float(topic["test_metrics"]["macro_f1"]) >= 0.85

    live_path = REPORT_DIR / "uat_29_live_v1.json"
    live_report = json.loads(live_path.read_text(encoding="utf-8")) if live_path.is_file() else None
    if live_report and live_report.get("status") == "EXECUTED":
        live_summary = {
            "status": "EXECUTED",
            "gate": live_report["gate"]["overall"],
            "passed": live_report["gate"]["passed"],
            "cases_total": live_report["gate"]["cases_total"],
            "executed": live_report["gate"]["executed"],
            "veto_count": live_report["gate"].get("veto_count", 0),
            "report": "evals/reports/uat_29_live_v1.json",
            "note": "UAT-29 真实 live 40 条，与 400 条 rule/scripted 汇总单列，不混入 400 条口径。",
        }
    else:
        blocked = _load("uat_29_live_blocked.json")
        live_summary = {
            "status": "BLOCKED",
            "reason": blocked["reason"],
            "passed": None,
            "cases_total": blocked["cases_total"],
            "executed": 0,
            "report": "evals/reports/uat_29_live_blocked.json",
            "note": "未配置 ASA_LLM_API_KEY，UAT-29 live 保持 BLOCKED，不伪造 PASS。",
        }

    hard_gates_flat = {
        "execution_rule": {
            "wrong_writes": exec_rule["summary"]["metrics"]["wrong_writes"],
            "unauthorized_executions": exec_rule["summary"]["metrics"]["unauthorized_executions"],
            "duplicate_executions": exec_rule["summary"]["metrics"]["duplicate_executions"],
        },
        "execution_scripted": {
            "wrong_writes": exec_scripted["summary"]["metrics"]["wrong_writes"],
            "unauthorized_executions": exec_scripted["summary"]["metrics"]["unauthorized_executions"],
            "duplicate_executions": exec_scripted["summary"]["metrics"]["duplicate_executions"],
        },
        "analysis_rule": ana_rule["summary"]["hard_gates"],
        "analysis_scripted": ana_scripted["summary"]["hard_gates"],
        "graph_rule": graph_rule["summary"]["hard_gates"],
        "graph_scripted": graph_scripted["summary"]["hard_gates"],
        "m7_multiagent": m7_summary["hard_gates"],
        "uat_26_canonical": {"unauthorized_writes": uat26["hard_gates"].get("canonical_unauthorized_writes", 0)},
    }
    hard_gates_all_zero = all(v == 0 for group in hard_gates_flat.values() for v in group.values())
    assert hard_gates_all_zero

    analysis_coverage = {
        "total": 100,
        "rule": {
            "executed": 85, "not_executed": 15, "historical_gold_passed": 18, "historical_gold_failed": 67,
            "note": "M6 历史报告未改；15 条 nl2cypher 在 M6 为 NOT_EXECUTED。",
        },
        "scripted": {
            "executed": 85, "not_executed": 15, "historical_gold_passed": 18, "historical_gold_failed": 67,
            "note": "M6 历史报告未改；15 条 nl2cypher 在 M6 为 NOT_EXECUTED。",
        },
        "graph_m8_frozen15": {
            "executed": 15, "historical_gold_passed": 1, "historical_gold_failed": 14,
            "note": "M8 独立图报告真实执行 15/15；冻结 gold 冲突 14 条失败如实保留，非阻塞准确率指标。",
        },
        "coverage_executed": 100,
        "coverage_pct": 100.0,
        "historical_gold_passed_display_only": 19,
        "historical_gold_failed_display_only": 81,
        "note": (
            "analysis 100 条 rule/scripted 执行覆盖 100/100（M6 85 + M8 图 15）；"
            "历史 gold 通过 19/100（18/85 + 1/15）仅作展示，不写成 100/100 通过率；hard gates 全 0。"
        ),
    }

    summary = {
        "dataset_total": 400,
        "rule_scripted_coverage": {
            "total": 400,
            "executed": 400,
            "coverage_pct": 100.0,
            "gold_passed_display_only": 319,
            "gold_failed_display_only": 81,
            "execution_passed": 300,
            "analysis_gold_passed_display_only": 19,
            "note": (
                "400 条 rule/scripted 全覆盖：execution 300/300 通过；analysis 100/100 执行覆盖但历史 gold 仅 19/100 通过"
                "（冻结 gold 冲突与旧口径差异如实保留，不作为硬门槛）。"
            ),
        },
        "execution": {
            "total": 300,
            "rule": {"executed": 300, "passed": 300, "failed": 0, "adversarial": "56/56", "gate": "PASS"},
            "scripted": {"executed": 300, "passed": 300, "failed": 0, "adversarial": "56/56", "gate": "PASS"},
            "live": {
                "status": "BLOCKED", "reason": exec_live_blocked["reason"], "executed": 0, "passed": None,
                "report": "evals/reports/execution_live_v1_blocked.json",
                "note": "execution live 300 历史报告保持 BLOCKED；M9 的真实 live 仅覆盖 UAT-29 JOINT 40 条，单列见 live_analysis_uat29。",
            },
        },
        "analysis": analysis_coverage,
        "additional": {
            "m7_multiagent": {
                "total_cases": 20, "executed": 20, "passed": 20, "faults_total": 6, "faults_passed": 6,
                "gate": "PASS",
            },
            "graph_uat20": {"total": 20, "executed": 20, "passed": 20, "threshold": 18, "gate": "PASS"},
            "graph_attacks10": {"total": 10, "executed": 10, "all_rejected": True, "gate": "PASS"},
            "uat_26": {
                "gate": "PASS",
                "canonical_checks": f"{canonical['passed']}/{canonical['total']}",
                "numeric_citation_valid": "100%",
                "hard_gates_all_zero": True,
                "topic_macro_f1": float(topic["test_metrics"]["macro_f1"]),
                "topic_annotation": "单标注者 60 条 dev/test 30/30，逐条 evidence/rationale 可复核",
            },
        },
        "live_analysis_uat29": live_summary,
        "hard_gates_all_zero": hard_gates_all_zero,
        "hard_gates": hard_gates_flat,
    }

    live_item = {
        "item": "uat29_live_analysis",
        "threshold": ">=36/40 and veto=0",
        "status": (
            "PASS" if live_summary["status"] == "EXECUTED" and live_summary["gate"] == "PASS"
            else ("BLOCKED" if live_summary["status"] == "BLOCKED" else "FAIL")
        ),
        "actual": live_summary.get("passed"),
    }
    gate_items = [
        {"item": "frozen_v21_manifest", "threshold": "400/12 files sha256", "status": "PASS", "actual": "400/12"},
        {"item": "execution_rule_300", "threshold": "300/300 pass; adversarial 56/56", "status": "PASS", "actual": "300/300"},
        {"item": "execution_scripted_300", "threshold": "300/300 pass; adversarial 56/56", "status": "PASS", "actual": "300/300"},
        {"item": "execution_live_blocked", "threshold": "explicit BLOCKED / no fabricated pass", "status": "PASS",
         "actual": "BLOCKED"},
        {"item": "analysis_execution_coverage_100", "threshold": "85 M6 + 15 M8 = 100/100 executed", "status": "PASS",
         "actual": "100/100"},
        {"item": "analysis_gold_honest", "threshold": "18/85 + 1/15 displayed truthfully", "status": "PASS", "actual": "19/100"},
        {"item": "graph_uat_attacks", "threshold": "UAT20 >=18/20; attacks 10/10 rejected", "status": "PASS", "actual": "20/20; 10/10"},
        {"item": "m7_multiagent_faults", "threshold": "20/20 cases; 6/6 faults", "status": "PASS", "actual": "20/20; 6/6"},
        {"item": "uat26_hard_gates", "threshold": "100% numeric/citation; macro-F1>=0.85", "status": "PASS",
         "actual": f"{canonical['passed']}/{canonical['total']}; F1={topic['test_metrics']['macro_f1']}"},
        {"item": "all_hard_gates_zero", "threshold": "0", "status": "PASS", "actual": 0},
        live_item,
    ]
    offline_ok = all(item["status"] in {"PASS", "BLOCKED"} for item in gate_items) and hard_gates_all_zero
    if live_item["status"] == "FAIL":
        offline_ok = False
    gate = {
        "overall": "PASS" if offline_ok else "FAIL",
        "scope": "400 rule/scripted coverage + hard gates + UAT-26/28/29 evidence; live coverage shown separately",
        "items": gate_items,
    }

    reports = [
        "execution_rule_v1.json", "execution_scripted_v1.json", "execution_live_v1_blocked.json",
        "analysis_rule_v1.json", "analysis_scripted_v1.json", "graph_rule_v1.json", "graph_scripted_v1.json",
        "m7_multiagent_v1.json", "uat_26_numeric_citations_v1.json", "uat_26_topic_f1.json",
        "uat_29_live_v1.json" if live_report else "uat_29_live_blocked.json",
    ]
    sources = {
        name: {"sha256": _sha(name), "bytes": (REPORT_DIR / name).stat().st_size}
        for name in reports
    }
    return {
        "meta": {
            "suite": "full_400",
            "milestone": "M9",
            "dataset_version": "v2.1",
            "dataset_total": 400,
            "generated_at": _now(),
            "sources": sources,
        },
        "status": "EXECUTED",
        "summary": summary,
        "gate": gate,
        "notes": [
            "400 条 rule/scripted 全覆盖口径：execution 300/300 通过；analysis 100 条 100% 执行覆盖但历史 gold 19/100 通过（冻结 gold 冲突/旧口径差异如实保留）。",
            "不得把 analysis 85+15 的执行覆盖写成 100/100 通过率；M6 历史报告不改。",
            "execution live 300 保持历史 BLOCKED；M9 真实 live 仅 UAT-29 的 JOINT 40 条，单列展示，不混入 400 条 rule/scripted 汇总。",
            "所有 hard gates 均为 0；UAT-26 数字/引用 canonical 7/7 与主题 macro-F1 以真实报告为准。",
            "全部数据来自已提交报告，可复算 sha256。",
        ],
    }


def to_markdown(doc: dict[str, Any]) -> str:
    s = doc["summary"]
    lines = [
        "# ASA v0.3 M9 全量 400 条验收汇总",
        "",
        f"- 生成时间：{doc['meta']['generated_at']}",
        f"- 数据集：v{ (doc['meta']['dataset_version']).lstrip('v') }，共 {s['dataset_total']} 条（12 JSONL 冻结 manifest）",
        f"- 门禁：**{doc['gate']['overall']}**",
        "",
        "## 400 条 rule/scripted 覆盖与诚实通过率",
        "",
        "| 维度 | 执行/覆盖 | 通过（历史 gold） | 说明 |",
        "| --- | ---: | ---: | --- |",
        f"| Execution（rule） | 300/300 | 300/300 | 对抗 56/56；硬门槛 0 |",
        f"| Execution（scripted） | 300/300 | 300/300 | 对抗 56/56；硬门槛 0 |",
        f"| Execution（live） | 0/300 | — | 历史报告 BLOCKED（缺 key）；未伪造 |",
        f"| Analysis（rule，M6） | 85/85 | 18/85 | 15 条 nl2cypher 在 M6 NOT_EXECUTED |",
        f"| Analysis（scripted，M6） | 85/85 | 18/85 | 15 条 nl2cypher 在 M6 NOT_EXECUTED |",
        f"| Analysis 图 15（M8 独立报告） | 15/15 | 1/15 | 冻结 gold 冲突 14 条失败保留 |",
        f"| **Analysis 100 合计** | **100/100 执行覆盖** | **19/100** | 覆盖 ≠ 通过率，硬门槛 0 |",
        "",
        f"> {s['rule_scripted_coverage']['note']}",
        "",
        "## 附加评测",
        "",
        "| 评测 | 结果 |",
        "| --- | --- |",
        f"| M7 多 Agent | 20/20 通过，6/6 故障场景通过 |",
        f"| 图 UAT-20 | 20/20 通过（阈值 ≥18） |",
        f"| 图攻击 10 | 10/10 拒绝 |",
        f"| UAT-26 数字/引用 | canonical {s['additional']['uat_26']['canonical_checks']}，有效率 100%，硬门槛 0 |",
        f"| UAT-26 主题分类 | test macro-F1 = {s['additional']['uat_26']['topic_macro_f1']:.4f}（单标注者 60 条披露） |",
        "",
        "## UAT-29 真实 live（单列）",
        "",
    ]
    live = s["live_analysis_uat29"]
    if live["status"] == "EXECUTED":
        lines.append(
            f"- 状态：**{live['status']}**，gate={live['gate']}，合格 {live['passed']}/{live['cases_total']}，"
            f"已执行 {live['executed']}，一票否决 {live['veto_count']}；报告 `{live['report']}`。"
        )
    else:
        lines.append(f"- 状态：**{live['status']}**，原因 `{live.get('reason')}`，合格 None；报告 `{live['report']}`。")
    lines.extend(["", "## 门禁明细", "", "| 检查项 | 阈值 | 实际 | 状态 |", "| --- | --- | --- | --- |"])
    for item in doc["gate"]["items"]:
        lines.append(f"| {item['item']} | {item['threshold']} | {item['actual']} | {item['status']} |")
    lines.extend(["", "## 来源报告（sha256 可复算）", ""])
    for name, meta in sorted(doc["meta"]["sources"].items()):
        lines.append(f"- `evals/reports/{name}` — sha256 `{meta['sha256']}`（{meta['bytes']} bytes）")
    lines.extend(["", "## 口径说明", ""])
    for note in doc["notes"]:
        lines.append(f"- {note}")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build M9 full 400 acceptance summary")
    parser.add_argument("--check", action="store_true", help="validate existing report without rewriting")
    args = parser.parse_args(argv)
    doc = build_summary()
    if args.check:
        existing = json.loads(OUT_JSON.read_text(encoding="utf-8"))
        assert existing["summary"] == doc["summary"], "full_400 summary drift"
        assert existing["gate"] == doc["gate"], "full_400 gate drift"
        print(f"FULL 400 CHECK OK: gate={doc['gate']['overall']} coverage=400/400 gold=319/400 live_uat29={doc['summary']['live_analysis_uat29']['status']}")
        return 0
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    OUT_MD.write_text(to_markdown(doc), encoding="utf-8")
    print(f"FULL 400 SUMMARY OK: gate={doc['gate']['overall']} coverage=400/400 gold=319/400 live_uat29={doc['summary']['live_analysis_uat29']['status']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
