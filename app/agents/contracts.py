# -*- coding: utf-8 -*-
"""Typed request/result contracts and deterministic review helpers for the analysis engine."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.infrastructure.budget import RunBudget

DEFAULT_AS_OF = "2026-12-28T12:00:00+08:00"
_SELECTION_FORBIDDEN_KEYS = {
    "staged", "change_id", "applied", "write_actions", "approval", "execution_id",
}


def _find_forbidden_key(value: Any, forbidden: set[str]) -> str | None:
    if isinstance(value, dict):
        for key, child in value.items():
            if key in forbidden:
                return str(key)
            found = _find_forbidden_key(child, forbidden)
            if found:
                return found
    elif isinstance(value, list):
        for child in value:
            found = _find_forbidden_key(child, forbidden)
            if found:
                return found
    return None


@dataclass(frozen=True)
class AnalysisRequest:
    tenant_id: str
    env_id: str
    user_id: str
    question: str
    warehouse_id: str
    sku_ids: tuple[str, ...] = ()
    scope_warehouses: tuple[str, ...] = ()
    as_of: str = DEFAULT_AS_OF
    scene: str | None = None
    knowledge_query: str | None = None
    mode: str | None = None
    analysis_id: str | None = None
    session_id: str | None = None
    run_id: str | None = None
    budget: RunBudget | None = field(default=None, repr=False)


@dataclass
class AnalysisResult:
    analysis_id: str
    status: str
    mode: str
    effective_mode: str
    error_code: str | None
    snapshot_id: str | None
    snapshot_hash: str | None
    report_id: str | None
    plan_version: int
    verdict: str | None
    degraded: bool
    degraded_reason: str | None
    summary: str
    artifacts: list[dict[str, Any]]
    nodes: dict[str, str]
    messages: int
    usage: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "analysis_id": self.analysis_id,
            "status": self.status,
            "mode": self.mode,
            "effective_mode": self.effective_mode,
            "error_code": self.error_code,
            "snapshot_id": self.snapshot_id,
            "snapshot_hash": self.snapshot_hash,
            "report_id": self.report_id,
            "plan_version": self.plan_version,
            "verdict": self.verdict,
            "degraded": self.degraded,
            "degraded_reason": self.degraded_reason,
            "summary": self.summary,
            "artifacts": self.artifacts,
            "nodes": self.nodes,
            "messages": self.messages,
            "usage": self.usage,
        }


def evaluate_hard_checks(
    report: dict[str, Any],
    bundle: dict[str, Any],
    proposal: dict[str, Any],
    known_citations: set[str] | None = None,
) -> dict[str, Any]:
    """Deterministic A08 hard checks; model PASS can never override a failure here."""
    issues: list[dict[str, str]] = []

    def add(code: str, message: str) -> None:
        if not any(i["code"] == code for i in issues):
            issues.append({"code": code, "message": message})

    citations = report.get("citations") or []
    if not citations:
        add("CITATION_MISSING", "报告必须包含至少一条可核验引用")
    known = set(known_citations or set())
    for item in bundle.get("items") or []:
        if item.get("citation"):
            known.add(item["citation"])
    for ref in proposal.get("evidence_refs") or []:
        known.add(ref)
    unknown = [c for c in citations if c not in known]
    if unknown:
        add("CITATION_UNGROUNDED", f"引用未出现在证据板/提案引用中: {unknown[:3]}")
    scope = report.get("scope") or {}
    for field_name in ("tenant_id", "env_id", "warehouse_id", "snapshot_id", "policy_version", "as_of"):
        if not scope.get(field_name):
            add("SCOPE_INCOMPLETE", f"报告范围缺少字段: {field_name}")
    if not report.get("limitations"):
        add("MISSING_LIMITATION", "报告必须包含限制说明")
    if not bundle.get("items"):
        add("EVIDENCE_MISSING", "证据包为空")
    if not any(item.get("type") in {"METRIC", "SQL"} for item in bundle.get("items") or []):
        add("EVIDENCE_MISSING", "证据包缺少指标/快照/SQL 证据")
    quality = bundle.get("quality") or {}
    if quality.get("snapshot_id") != scope.get("snapshot_id"):
        add("SNAPSHOT_MISMATCH", "证据包与报告引用的快照不一致")
    if quality.get("snapshot_hash") != proposal.get("snapshot_hash"):
        add("SNAPSHOT_MISMATCH", "提案与证据包引用的快照哈希不一致")

    action = proposal.get("action")
    if action == "replenishment":
        suggestions = (proposal.get("params") or {}).get("suggestions") or []
        expected_findings = sorted(
            (
                str(s.get("sku_id")), str(s.get("classification")), int(s.get("suggested_qty")),
                str(s.get("transport")), int(s.get("est_cost_cents")),
            )
            for s in suggestions
        )
        actual_findings = sorted(
            (
                str(f.get("sku_id")), str(f.get("classification")), int(f.get("suggested_qty")),
                str(f.get("transport")), int(f.get("est_cost_cents")),
            )
            for f in report.get("findings") or []
        )
        if expected_findings != actual_findings:
            add("FINDINGS_MISMATCH", "报告建议行与 ProposalBrief 不一致")
        for finding in report.get("findings") or []:
            if finding.get("citation") not in known:
                add("FINDING_CITATION_UNKNOWN", f"建议行引用未在证据板中: {finding.get('sku_id')}")
        if not str(proposal.get("calc_id") or "").startswith("CALC-"):
            add("PROPOSAL_INVALID", "ProposalBrief 动作或 calc_id 不合法")
    elif action in {"fulfillment", "voc", "contribution", "joint"}:
        if proposal.get("domain") != action and not (action == "joint" and proposal.get("domain") == "joint"):
            add("PROPOSAL_INVALID", "ProposalBrief 领域与动作不一致")
        if not str(proposal.get("calc_id") or "").startswith("CALC-"):
            add("PROPOSAL_INVALID", "ProposalBrief 动作或 calc_id 不合法")
        params = proposal.get("params") or {}
        if params.get("status") not in {"OK", "BLOCKED"} or not isinstance(params.get("facts"), list):
            add("PROPOSAL_INVALID", "ProposalBrief 缺少领域参数")
        if report.get("findings"):
            add("FINDINGS_MISMATCH", "领域分析报告不得携带补货建议行")
    elif action == "product_selection":
        if proposal.get("domain") != "product_selection":
            add("PROPOSAL_INVALID", "ProposalBrief 领域与动作不一致")
        if not str(proposal.get("calc_id") or "").startswith("CALC-"):
            add("PROPOSAL_INVALID", "ProposalBrief 动作或 calc_id 不合法")
        params = proposal.get("params") or {}
        selection = params.get("selection") if isinstance(params.get("selection"), dict) else {}
        if not selection:
            add("PROPOSAL_INVALID", "ProposalBrief 缺少选品参数 selection")
        expected_title = f"{scope.get('warehouse_id') or ''} 选品评估报告（演示市场快照）"
        if report.get("title") != expected_title:
            add("REPORT_TITLE_MISMATCH", "选品评估报告标题不符合固定口径")

        def _norm_score(value: Any) -> Any:
            if value is None:
                return None
            if isinstance(value, int) and not isinstance(value, bool):
                return value
            return str(value)

        def _norm_candidate(item: dict[str, Any]) -> tuple[Any, ...]:
            return (
                str(item.get("offer_id") or ""),
                None if item.get("matched_sku_id") is None else str(item.get("matched_sku_id")),
                str(item.get("recommendation") or ""),
                _norm_score(item.get("score_total")),
            )

        expected_findings = sorted(
            [_norm_candidate(c) for c in (selection.get("candidates") or [])],
            key=lambda x: x[0],
        )
        actual_findings = sorted(
            [_norm_candidate(f) for f in (report.get("findings") or [])],
            key=lambda x: x[0],
        )
        if expected_findings != actual_findings:
            add("FINDINGS_MISMATCH", "报告选品结论行与 ProposalBrief 候选不一致")
        for finding in report.get("findings") or []:
            if finding.get("citation") not in known:
                add("FINDING_CITATION_UNKNOWN", f"选品结论行引用未在证据板中: {finding.get('offer_id')}")

        evidence_market_ids = {
            str((item.get("payload") or {}).get("market_snapshot_id"))
            for item in bundle.get("items") or []
            if isinstance(item.get("payload"), dict) and (item.get("payload") or {}).get("market_snapshot_id")
        }
        proposal_market_id = str(selection.get("market_snapshot_id") or "")
        report_market_id = str(scope.get("market_snapshot_id") or "")
        if (
            len(evidence_market_ids) != 1
            or not proposal_market_id
            or not report_market_id
            or not (next(iter(evidence_market_ids)) == proposal_market_id == report_market_id)
        ):
            add("MARKET_SNAPSHOT_MISMATCH", "证据包/提案/报告的市场快照 ID 不一致或缺失")

        limitations_text = "\n".join(str(x) for x in report.get("limitations") or [])
        required_phrases = ("非真实抓取", "估算", "改价", "上架", "补货", "审批", "执行")
        if any(phrase not in limitations_text for phrase in required_phrases):
            add(
                "SELECTION_LIMITATION_INCOMPLETE",
                "选品评估报告限制说明必须覆盖演示快照非真实抓取、毛利估算与不自动改价/上架/补货/审批/执行",
            )
        bad_selection_key = _find_forbidden_key(proposal, _SELECTION_FORBIDDEN_KEYS)
        if bad_selection_key:
            add("WRITE_IN_PROPOSAL", f"选品提案不得包含写字段: {bad_selection_key}")
        bad_report_key = _find_forbidden_key(report, _SELECTION_FORBIDDEN_KEYS)
        if bad_report_key:
            add("WRITE_IN_PROPOSAL", f"选品报告不得包含写字段: {bad_report_key}")
    elif action == "competitor_diff":
        if proposal.get("domain") != "competitor_diff":
            add("PROPOSAL_INVALID", "ProposalBrief 领域与动作不一致")
        if not str(proposal.get("calc_id") or "").startswith("CALC-"):
            add("PROPOSAL_INVALID", "ProposalBrief 动作或 calc_id 不合法")
        params = proposal.get("params") or {}
        competitor = params.get("competitor") if isinstance(params.get("competitor"), dict) else {}
        if not competitor:
            add("PROPOSAL_INVALID", "ProposalBrief 缺少竞品差异参数 competitor")
        expected_title = f"{scope.get('warehouse_id') or ''} 竞品差异与调整建议报告（演示市场快照）"
        if report.get("title") != expected_title:
            add("REPORT_TITLE_MISMATCH", "竞品差异报告标题不符合固定口径")

        def _norm_competitor_row(item: dict[str, Any]) -> tuple[Any, ...]:
            return (
                str(item.get("sku_id") or ""),
                str(item.get("positioning") or ""),
                tuple(sorted(str(c) for c in (item.get("suggestion_codes") or []))),
            )

        expected_findings = sorted(
            [_norm_competitor_row(r) for r in (competitor.get("rows") or [])],
            key=lambda x: x[0],
        )
        actual_findings = sorted(
            [_norm_competitor_row(f) for f in (report.get("findings") or [])],
            key=lambda x: x[0],
        )
        if expected_findings != actual_findings:
            add("FINDINGS_MISMATCH", "报告竞品差异结论行与 ProposalBrief 不一致")
        for finding in report.get("findings") or []:
            if finding.get("citation") not in known:
                add("FINDING_CITATION_UNKNOWN", f"竞品差异结论行引用未在证据板中: {finding.get('sku_id')}")
        high_priority_count = competitor.get("high_priority_suggestion_count")
        suggestion_codes_total = sum(
            len(r.get("suggestion_codes") or [])
            for r in (competitor.get("rows") or [])
            if isinstance(r, dict)
        )
        if (
            not isinstance(high_priority_count, int)
            or isinstance(high_priority_count, bool)
            or high_priority_count < 0
            or high_priority_count > suggestion_codes_total
        ):
            add("PROPOSAL_INVALID", "ProposalBrief 竞品高优先级建议数量不合法")

        evidence_market_ids = {
            str((item.get("payload") or {}).get("market_snapshot_id"))
            for item in bundle.get("items") or []
            if isinstance(item.get("payload"), dict) and (item.get("payload") or {}).get("market_snapshot_id")
        }
        proposal_market_id = str(competitor.get("market_snapshot_id") or "")
        report_market_id = str(scope.get("market_snapshot_id") or "")
        if (
            len(evidence_market_ids) != 1
            or not proposal_market_id
            or not report_market_id
            or not (next(iter(evidence_market_ids)) == proposal_market_id == report_market_id)
        ):
            add("MARKET_SNAPSHOT_MISMATCH", "证据包/提案/报告的市场快照 ID 不一致或缺失")

        limitations_text = "\n".join(str(x) for x in report.get("limitations") or [])
        required_phrases = ("非真实抓取", "估算", "人工确认", "改价", "上架", "补货", "审批", "执行")
        if any(phrase not in limitations_text for phrase in required_phrases):
            add(
                "COMPETITOR_LIMITATION_INCOMPLETE",
                "竞品差异报告限制说明必须覆盖演示快照非真实抓取、估算口径、人工确认与不自动改价/上架/补货/审批/执行",
            )
        bad_competitor_key = _find_forbidden_key(proposal, _SELECTION_FORBIDDEN_KEYS)
        if bad_competitor_key:
            add("WRITE_IN_PROPOSAL", f"竞品差异提案不得包含写字段: {bad_competitor_key}")
        bad_competitor_report_key = _find_forbidden_key(report, _SELECTION_FORBIDDEN_KEYS)
        if bad_competitor_report_key:
            add("WRITE_IN_PROPOSAL", f"竞品差异报告不得包含写字段: {bad_competitor_report_key}")
    else:
        add("PROPOSAL_INVALID", "ProposalBrief 动作或 calc_id 不合法")
    if any(k in proposal for k in ("staged", "change_id", "applied")):
        add("WRITE_IN_PROPOSAL", "ProposalBrief 不得包含已冻结/已执行写字段")
    if any(k in report for k in ("staged", "change_id", "applied")):
        add("WRITE_IN_PROPOSAL", "报告不得包含已冻结/已执行写字段")
    planning = ((proposal.get("params") or {}).get("planning")) if action == "replenishment" else None
    if isinstance(planning, dict):
        def has_forbidden_key(value: Any) -> str | None:
            if isinstance(value, dict):
                for key, child in value.items():
                    if key in {"staged", "change_id", "applied"}:
                        return key
                    found = has_forbidden_key(child)
                    if found:
                        return found
            elif isinstance(value, list):
                for child in value:
                    found = has_forbidden_key(child)
                    if found:
                        return found
            return None

        bad_key = has_forbidden_key(planning)
        if bad_key:
            add("WRITE_IN_PROPOSAL", f"规划参数不得包含已冻结/已执行写字段: {bad_key}")
        for risk in planning.get("supplier_risks") or []:
            if not isinstance(risk, dict):
                continue
            sample_size = int(risk.get("sample_size") or 0)
            min_sample = int(risk.get("min_sample") or 0)
            scored = risk.get("status") == "SCORED" and sample_size >= min_sample and min_sample > 0
            has_score = risk.get("score") is not None or risk.get("on_time_rate_bps") is not None
            if has_score and (not scored or sample_size < min_sample):
                add(
                    "SUPPLIER_SCORE_FABRICATED",
                    f"供应商样本不足或未评分却输出了评分/准时率: {risk.get('supplier_id')}",
                )
    return {"ok": not issues, "issues": issues}


def combine_review_verdict(
    hard: dict[str, Any], model_verdict: str, model_issues: list[dict[str, Any]],
    *, can_revise: bool = True,
) -> tuple[str, list[dict[str, Any]]]:
    """Combine deterministic hard checks with the model verdict (hard failure always wins)."""
    if not hard.get("ok"):
        verdict = "INSUFFICIENT"
        issues = list(hard.get("issues") or [])
        seen = {i.get("code") for i in issues}
        for issue in model_issues:
            if issue.get("code") not in seen:
                issues.append(issue)
                seen.add(issue.get("code"))
    else:
        verdict = model_verdict
        issues = list(model_issues)
    if verdict == "REVISE" and not can_revise:
        verdict = "INSUFFICIENT"
        issues = list(issues) + [{
            "code": "REVISE_LIMIT_REACHED",
            "message": "A08 最多只能 REVISE 一次，第二次复审仍未通过",
        }]
    return verdict, issues