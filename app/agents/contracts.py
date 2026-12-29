# -*- coding: utf-8 -*-
"""Typed request/result contracts and deterministic review helpers for the analysis engine."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.infrastructure.budget import RunBudget

DEFAULT_AS_OF = "2026-12-28T12:00:00+08:00"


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
    else:
        add("PROPOSAL_INVALID", "ProposalBrief 动作或 calc_id 不合法")
    if any(k in proposal for k in ("staged", "change_id", "applied")):
        add("WRITE_IN_PROPOSAL", "ProposalBrief 不得包含已冻结/已执行写字段")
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