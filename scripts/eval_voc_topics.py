# -*- coding: utf-8 -*-
"""Evaluate deterministic bilingual VOC topic classifier on the independent 60-case set.

The set is NOT part of the frozen v2.1 400-case dataset. Labels are project-internal
single-annotator labels with per-case evidence span + rationale; this is disclosed in
the report and annotation manual (never presented as third-party annotation).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
DATASET = ROOT / "evals" / "uat" / "voc_topic_labeled.jsonl"
SHA_FILE = ROOT / "evals" / "uat" / "voc_topic_labeled.sha256"
MANUAL = ROOT / "evals" / "uat" / "voc_topic_annotation.md"
REPORT_DIR = ROOT / "evals" / "reports"
REPORT_JSON = REPORT_DIR / "uat_26_topic_f1.json"
REPORT_MD = REPORT_DIR / "uat_26_topic_f1.md"
TOPICS = ("quality", "damaged", "wrong_item", "logistics", "other")
TOPIC_LABELS = {
    "quality": "质量问题",
    "damaged": "破损/包装",
    "wrong_item": "错发/少发/漏发",
    "logistics": "物流延误/清关/配送",
    "other": "无理由/其他/中性",
}
REQUIRED_FIELDS = (
    "id", "text", "label", "split", "evidence_span", "rationale", "annotation_version",
)
THRESHOLD = 0.85


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_dataset(path: Path = DATASET) -> list[dict[str, Any]]:
    rows = [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    return rows


def validate_dataset(rows: list[dict[str, Any]], dataset_sha: str, frozen_sha: str) -> list[str]:
    errors: list[str] = []
    if len(rows) != 60:
        errors.append(f"row count expected 60 got {len(rows)}")
    ids = [r.get("id") for r in rows]
    if len(ids) != len(set(ids)):
        errors.append("duplicate ids")
    counts = Counter((r.get("label"), r.get("split")) for r in rows)
    for topic in TOPICS:
        if counts[(topic, "dev")] != 6:
            errors.append(f"{topic} dev expected 6 got {counts[(topic, 'dev')]}")
        if counts[(topic, "test")] != 6:
            errors.append(f"{topic} test expected 6 got {counts[(topic, 'test')]}")
        if counts[(topic, "dev")] + counts[(topic, "test")] != 12:
            errors.append(f"{topic} total expected 12")
    for r in rows:
        for f in REQUIRED_FIELDS:
            if not isinstance(r.get(f), str) or not r[f].strip():
                errors.append(f"{r.get('id')}: missing/empty {f}")
        if r.get("label") not in TOPICS:
            errors.append(f"{r.get('id')}: invalid label {r.get('label')}")
        if r.get("split") not in {"dev", "test"}:
            errors.append(f"{r.get('id')}: invalid split {r.get('split')}")
        if r.get("evidence_span") and r["evidence_span"] not in r.get("text", ""):
            errors.append(f"{r.get('id')}: evidence_span not a substring of text")
    if dataset_sha != frozen_sha:
        errors.append("dataset sha256 differs from frozen sha256 file")
    return errors


def evaluate_split(rows: list[dict[str, Any]], split: str) -> dict[str, Any]:
    from app.rules.voc_topics import classify_voc_topic

    subset = [r for r in rows if r["split"] == split]
    confusion: dict[str, dict[str, int]] = {g: {p: 0 for p in TOPICS} for g in TOPICS}
    per_case: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for r in subset:
        out = classify_voc_topic(r["text"])
        gold, pred = r["label"], out["topic"]
        confusion[gold][pred] += 1
        per_case.append({
            "id": r["id"], "text": r["text"], "gold": gold, "predicted": pred,
            "correct": gold == pred, "matched_terms": out["matched_terms"],
            "rationale": out["rationale"],
        })
        if gold != pred:
            errors.append({
                "id": r["id"], "text": r["text"], "gold": gold, "predicted": pred,
                "evidence_span": r["evidence_span"], "annotation_rationale": r["rationale"],
                "matched_terms": out["matched_terms"], "classifier_rationale": out["rationale"],
            })
    per_class: dict[str, dict[str, Any]] = {}
    for topic in TOPICS:
        tp = confusion[topic][topic]
        fp = sum(confusion[g][topic] for g in TOPICS if g != topic)
        fn = sum(confusion[topic][p] for p in TOPICS if p != topic)
        precision = tp / (tp + fp) if (tp + fp) else 0.0
        recall = tp / (tp + fn) if (tp + fn) else 0.0
        f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
        per_class[topic] = {
            "label_zh": TOPIC_LABELS[topic], "support": sum(confusion[topic].values()),
            "precision": round(precision, 4), "recall": round(recall, 4), "f1": round(f1, 4),
            "tp": tp, "fp": fp, "fn": fn,
        }
    accuracy = sum(c["correct"] for c in per_case) / len(per_case) if per_case else 0.0
    macro_f1 = sum(v["f1"] for v in per_class.values()) / len(TOPICS)
    return {
        "split": split, "count": len(subset), "accuracy": round(accuracy, 4),
        "macro_f1": round(macro_f1, 4), "per_class": per_class,
        "confusion_matrix": confusion, "labels": list(TOPICS),
        "errors": errors, "per_case": per_case,
    }


def _write_manual(rows: list[dict[str, Any]], dataset_sha: str) -> None:
    counts = Counter((r["label"], r["split"]) for r in rows)
    lines = [
        "# VOC 主题分类标注手册与逐条依据（UAT-26 独立标注集）",
        "",
        f"- 标注版本：`voc-topic-m9-v1`；冻结日期：`2026-12-29`",
        f"- 数据集：`evals/uat/voc_topic_labeled.jsonl`（60 条 = 5 类 × 12 条；30 dev / 30 test，每类 dev 6 + test 6）",
        f"- 数据集冻结 SHA-256：`{dataset_sha}`（同 `evals/uat/voc_topic_labeled.sha256`）",
        "- 独立性：本标注集独立于冻结 v2.1 400 条评测集，不修改冻结集；仅用于 UAT-26 主题分类 macro-F1 验收。",
        "",
        "## 1. 标注口径（五类互斥）",
        "",
        "| 标签 | 中文 | 判定边界 |",
        "| --- | --- | --- |",
        "| `quality` | 质量问题 | 商品本身功能/材质/工艺/食品质量缺陷（无法开机、失灵、发霉、变质、过敏、掉色等）；不含运输外力导致的包装破损。 |",
        "| `damaged` | 破损/包装 | 运输或包装导致的破损、压扁、变形、开裂、漏液、碎裂、受潮、缓冲不足等；强调运输/包装/内容物被外力损坏。 |",
        "| `wrong_item` | 错发/少发/漏发 | 收到的型号/颜色/尺码/款与下单不符（错发），或数量少于订单、配件/赠品漏寄（少发/漏发）。 |",
        "| `logistics` | 物流延误/清关/配送 | 物流轨迹停滞/不更新、派送慢/晚于承诺、转运或揽收滞留、海关清关扣留等；不包含商品质量或包装破损本身。 |",
        "| `other` | 无理由/其他/中性 | 无理由退货、改变主意、拍错取消、发票/优惠券/流程咨询、正面中性反馈等；未陈述四类投诉主题。 |",
        "",
        "### 边界规则",
        "",
        "1. 否定优先：明确“没有质量问题/包装完好/不是发错/物流很快/no issues/no damage”等否定或中性表述不按对应投诉类计（例如“商品没有质量问题，只是不想要了”标 `other`）。",
        "2. 多主题并存时按最具体、可执行的首要诉求与规则优先级标注；分类器并列时固定优先级 `wrong_item > damaged > quality > logistics > other`。",
        f"3. 语种：中英双语混合，中文 {sum(1 for r in rows if r.get('language') == 'zh')} 条、英文 {sum(1 for r in rows if r.get('language') == 'en')} 条；每条含原文中逐字出现的 `evidence_span` 与 `rationale`。",
        "4. 标注来源披露：**单标注者项目内标注**（项目作者/维护者），逐条给出可复核的证据片段与理由；**不是第三方独立双盲标注**，报告中不冒称第三方标注。",
        "5. 评估冻结：标注集哈希先于分类器评估冻结；分类器词表仅依据领域先验与 dev 错误分析迭代，test 集标签只在评估时使用，不按结果改标签。",
        "",
        "## 2. 样本数量与分层",
        "",
        "| 标签 | 中文 | dev | test | 合计 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for topic in TOPICS:
        lines.append(
            f"| `{topic}` | {TOPIC_LABELS[topic]} | {counts[(topic, 'dev')]} | "
            f"{counts[(topic, 'test')]} | {counts[(topic, 'dev')] + counts[(topic, 'test')]} |"
        )
    lines += [
        "",
        "## 3. 逐条标注依据（60 条）",
        "",
        "| ID | split | label | evidence_span | rationale | text |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for r in rows:
        text = str(r["text"]).replace("|", "\\|").replace("\n", " ")
        span = str(r["evidence_span"]).replace("|", "\\|")
        rationale = str(r["rationale"]).replace("|", "\\|")
        lines.append(
            f"| {r['id']} | {r['split']} | `{r['label']}` | {span} | {rationale} | {text} |"
        )
    lines += [
        "",
        "## 4. 复核方式",
        "",
        "- 逐条核对 `evidence_span` 是否出现在 `text` 中、`label` 是否符合第 1 节边界、`rationale` 是否说明关键判断依据。",
        "- 运行 `python scripts/eval_voc_topics.py` 重新计算混淆矩阵、各类 P/R/F1、macro-F1 与数据集 sha256。",
        "",
    ]
    MANUAL.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def build_report() -> dict[str, Any]:
    rows = load_dataset()
    dataset_sha = _sha256(DATASET)
    frozen_sha = SHA_FILE.read_text(encoding="utf-8").strip()
    errors = validate_dataset(rows, dataset_sha, frozen_sha)
    dev = evaluate_split(rows, "dev")
    test = evaluate_split(rows, "test")
    gate = "PASS" if (not errors and test["macro_f1"] >= THRESHOLD) else "FAIL"
    counts = Counter(r["label"] for r in rows)
    return {
        "version": "m9-v1",
        "generated_at": _now(),
        "gate": gate,
        "threshold": {"test_macro_f1": THRESHOLD},
        "dataset": {
            "path": "evals/uat/voc_topic_labeled.jsonl",
            "sha256": dataset_sha,
            "frozen_sha256": frozen_sha,
            "sha256_matches_frozen": dataset_sha == frozen_sha,
            "total": len(rows), "classes": len(TOPICS),
            "class_counts": {t: counts[t] for t in TOPICS},
            "split_counts": {"dev": dev["count"], "test": test["count"]},
            "independent_of_frozen_400": True,
            "annotation_version": "voc-topic-m9-v1",
            "validation_errors": errors,
        },
        "annotation": {
            "manual_path": "evals/uat/voc_topic_annotation.md",
            "evidence_per_case": all(
                r.get("evidence_span") and r["evidence_span"] in r.get("text", "")
                and r.get("rationale") for r in rows
            ),
            "evidence_span_field": "evidence_span",
            "rationale_field": "rationale",
        },
        "annotation_disclosure": {
            "single_annotator_in_project": True,
            "third_party_annotation": False,
            "note": "单标注者项目内标注 + 逐条证据片段/理由可复核；非第三方独立标注；不冒称第三方标注。",
        },
        "classifier": {
            "module": "app/rules/voc_topics.py",
            "entry": "classify_voc_topic",
            "deterministic": True,
            "bilingual": True,
            "notes": "确定性中英关键词 + 简单否定剥离 + 组合规则；无模型调用；并列时固定优先级 wrong_item>damaged>quality>logistics>other，无匹配回退 other。",
        },
        "dev_metrics": {
            "count": dev["count"], "accuracy": dev["accuracy"], "macro_f1": dev["macro_f1"],
            "per_class": dev["per_class"], "confusion_matrix": dev["confusion_matrix"],
            "errors": dev["errors"],
        },
        "test_metrics": {
            "count": test["count"], "accuracy": test["accuracy"], "macro_f1": test["macro_f1"],
            "threshold": THRESHOLD, "threshold_met": test["macro_f1"] >= THRESHOLD,
            "per_class": test["per_class"], "confusion_matrix": test["confusion_matrix"],
            "labels": test["labels"], "errors": test["errors"],
        },
    }


def write_report(report: dict[str, Any]) -> tuple[Path, Path]:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_JSON.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    t = report["test_metrics"]
    d = report["dev_metrics"]
    lines = [
        "# UAT-26 主题分类评测报告（独立 60 条标注集）",
        "",
        f"- 门禁：**{report['gate']}**（测试集 macro-F1 门槛 ≥ {report['threshold']['test_macro_f1']}）",
        f"- 数据集：60 条，5 类 × 12，dev 30 / test 30；sha256=`{report['dataset']['sha256']}`（与冻结文件一致：{report['dataset']['sha256_matches_frozen']}）",
        f"- 标注披露：单标注者项目内标注 + 逐条 evidence_span/rationale 可复核；非第三方独立标注；不冒称第三方标注。",
        f"- 分类器：`app/rules/voc_topics.py::classify_voc_topic`，确定性中英关键词 + 否定/组合规则，无模型调用。",
        "",
        "## 测试集指标（test，30 条）",
        "",
        f"- Accuracy：`{t['accuracy']:.4f}`；Macro-F1：`{t['macro_f1']:.4f}`（门槛 ≥ {t['threshold']}）",
        "",
        "| 类别 | 中文 | support | precision | recall | f1 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for topic, row in t["per_class"].items():
        lines.append(
            f"| `{topic}` | {row['label_zh']} | {row['support']} | {row['precision']:.4f} | "
            f"{row['recall']:.4f} | {row['f1']:.4f} |"
        )
    lines += ["", "### 测试集混淆矩阵（行=gold，列=pred）", "", "| gold \\ pred | " + " | ".join(t["labels"]) + " |", "| --- | " + " | ".join("---" for _ in t["labels"]) + " |"]
    for gold in t["labels"]:
        row = t["confusion_matrix"][gold]
        lines.append(f"| {gold} | " + " | ".join(str(row[p]) for p in t["labels"]) + " |")
    lines += [
        "",
        f"- 测试集错误样本数：{len(t['errors'])}",
        f"- dev 集 macro-F1：`{d['macro_f1']:.4f}`（accuracy `{d['accuracy']:.4f}`，错误 {len(d['errors'])} 条）",
        "",
        "## 边界与说明",
        "",
        "- 本标注集独立于冻结 v2.1 400 条评测集，不修改冻结数据集；只用于 UAT-26 主题分类指标。",
        "- 标注为项目内单标注者完成，每条有人工证据片段与理由；不是第三方标注，不能替代外部双盲标注。",
        "- 分类器仅依据领域先验与 dev 集错误分析迭代；测试集标签在评估时使用，不按测试结果改标签；数据哈希已冻结。",
        "",
    ]
    REPORT_MD.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    return REPORT_MD, REPORT_JSON


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate deterministic VOC topic classifier (60 labeled cases)")
    parser.add_argument("--write-manual", action="store_true", help="regenerate annotation manual from frozen dataset")
    args = parser.parse_args(argv)
    rows = load_dataset()
    dataset_sha = _sha256(DATASET)
    if args.write_manual:
        _write_manual(rows, dataset_sha)
    report = build_report()
    md_path, json_path = write_report(report)
    print(json.dumps({
        "gate": report["gate"],
        "dataset_sha256": dataset_sha,
        "sha256_matches_frozen": report["dataset"]["sha256_matches_frozen"],
        "test_macro_f1": report["test_metrics"]["macro_f1"],
        "test_accuracy": report["test_metrics"]["accuracy"],
        "dev_macro_f1": report["dev_metrics"]["macro_f1"],
        "validation_errors": report["dataset"]["validation_errors"],
        "errors": len(report["test_metrics"]["errors"]),
        "markdown": str(md_path), "json": str(json_path),
    }, ensure_ascii=False))
    return 0 if report["gate"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())