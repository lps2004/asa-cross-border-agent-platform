# -*- coding: utf-8 -*-
"""综合解读与 A08 审校 mixin（从 engine.py 机械拆出，行为不变）。"""
from __future__ import annotations

from typing import Any
from app.agents.contracts import (
    DEFAULT_AS_OF,
    AnalysisRequest,
    AnalysisResult,
    combine_review_verdict,
    evaluate_hard_checks,
)
from app.agents.model_handlers import (
    A02_ALLOWED_TOOLS,
    A02_QUERY_PLAN_SCHEMA,
    AGENT_INSIGHT_RESPONSE_SCHEMA,
    COORDINATOR_REPLAN_RESPONSE_SCHEMA,
    COORDINATOR_RESPONSE_SCHEMA,
    PURPOSE_MODEL_SETTINGS,
    REVIEW_RESPONSE_SCHEMA,
    SUMMARY_RESPONSE_SCHEMA,
    build_model_messages,
    default_rule_handler,
    default_scripted_handler,
    interpretation_response_schema,
)
from app.domain.errors import AppError, ErrorCode
from app.infrastructure.util import canonical_json, make_id, now_db, sha256_hex


class SynthesisReviewMixin:
    def _run_domain_synthesis(
        self, state: dict[str, Any], node_id: str, bundle_rec: dict[str, Any],
        proposal_rec: dict[str, Any], domain_recs: list[dict[str, Any]], *,
        revision: int, notes: list[dict[str, Any]],
    ) -> dict[str, Any]:
        request = state["request"]
        analysis_id = state["analysis_id"]
        snapshot = state["snapshot"]
        now = now_db()
        self._start_node(analysis_id, node_id, now)
        bundle = bundle_rec["payload"]
        proposal = proposal_rec["payload"]
        params = proposal.get("params") or {}
        citations: list[str] = []
        for item in bundle["items"]:
            if item["citation"] not in citations:
                citations.append(item["citation"])
        for c in proposal.get("evidence_refs") or []:
            if c not in citations:
                citations.append(c)
        metrics = list(params.get("metrics") or [])
        facts = list(params.get("facts") or [])
        for m in metrics:
            if m.get("citation") and m["citation"] not in citations:
                citations.append(m["citation"])
        if not citations:
            citations.append(f"snapshot:{snapshot['snapshot_id']}:supply")
        metric_map = {m["metric_key"]: m["value"] for m in metrics}
        scene = request.scene
        if scene == "FULFILLMENT":
            base_summary = (
                f"{request.warehouse_id} 履约风险订单 {metric_map.get('fulfillment_risk_orders', '0')} 单"
                f"（评估 {metric_map.get('fulfillment_evaluated_orders', '0')} 单）。"
            )
            title = f"{request.warehouse_id} 履约风险分析报告"
            domain_label = "履约"
        elif scene == "VOC":
            if params.get("status") == "OK":
                base_summary = (
                    f"{request.warehouse_id} VOC 投诉率 {metric_map.get('voc_complaint_rate', '0')}%"
                    f"（{metric_map.get('voc_complaint_orders', '0')}/{metric_map.get('voc_signed_orders', '0')} 签收订单）。"
                )
            else:
                base_summary = f"{request.warehouse_id} VOC 指标阻断，不输出不可信投诉率。"
            title = f"{request.warehouse_id} VOC 分析报告"
            domain_label = "VOC"
        elif scene == "CONTRIBUTION":
            base_summary = (
                f"{request.warehouse_id} 经营贡献 {metric_map.get('contribution_margin', '0')} USD，"
                f"退款后贡献 {metric_map.get('contribution_after_refund', '0')} USD。"
            )
            title = f"{request.warehouse_id} 经营贡献分析报告"
            domain_label = "经营贡献"
        else:
            replenishment_fact = next((f for f in facts if f.startswith("补货建议")), "补货建议 0 个 SKU")
            base_summary = (
                f"{request.warehouse_id} 联合分析完成：{replenishment_fact}"
                f"履约风险订单 {metric_map.get('fulfillment_risk_orders', '0')} 单，"
                f"VOC 投诉率 {metric_map.get('voc_complaint_rate', '0')}%，"
                f"经营贡献 {metric_map.get('contribution_margin', '0')} USD。"
            )
            title = f"{request.warehouse_id} 联合经营分析报告"
            domain_label = "联合"
        facts = facts + [f"证据包共 {len(bundle['items'])} 条可核验证据（快照/知识/SQL）。"]
        hypotheses = [
            "若输入快照与业务窗口保持不变，本报告结论在策略版本有效期内成立。",
            "领域指标变化需结合后续观察窗口验证，不代表因果。",
        ]
        limitations = [
            "仅基于固定快照与确定性规则基线，不含图投影与外部实时数据。",
            "本报告仅为分析建议，未冻结提案、未经过审批门禁、未执行任何写操作。",
        ]
        if revision:
            base_summary = f"{base_summary}（修订 {revision}：已处理审校意见）"
            limitations.append("已根据 A08 审校意见完成修订并重新校验证据引用。")
        revision_notes = [str(n.get("message") or n.get("code")) for n in notes]
        model_context = {
            "analysis_id": analysis_id, "revision": revision,
            "base_summary": base_summary, "warehouse_id": request.warehouse_id,
            "scene": scene, "citations": citations[:20],
            "revision_notes": revision_notes,
            "review_issues": [
                {"code": str(n.get("code") or "REVIEW_ISSUE"), "message": str(n.get("message") or "")[:300]}
                for n in (notes or [])[:8]
            ],
        }
        grounding_sources = {
            "model_context": model_context,
            "base_summary": base_summary,
            "facts": facts,
            "metrics": metrics,
            "citations": citations,
        }
        if state["mode"] == "live":
            insights = self._synthesis_domain_insights(state, scene)
            if insights:
                model_context["domain_insights"] = insights
                grounding_sources["domain_insights"] = insights
        summary, interpretation = self._run_synthesis_model(
            state,
            scene=scene,
            base_summary=base_summary,
            model_context=model_context,
            grounding_sources=grounding_sources,
            allowed_citations=set(citations),
            revision=revision,
        )
        report_payload = {
            "title": title,
            "summary": summary,
            "facts": facts,
            "hypotheses": hypotheses,
            "limitations": limitations,
            "findings": [],
            "metrics": metrics,
            "citations": citations,
            "scope": {
                "tenant_id": request.tenant_id, "env_id": request.env_id,
                "warehouse_id": request.warehouse_id,
                "sku_ids": list(request.sku_ids),
                "snapshot_id": snapshot["snapshot_id"],
                "policy_version": proposal["policy_version"],
                "as_of": request.as_of,
            },
            "evidence_bundle_artifact_id": bundle_rec["artifact_id"],
            "proposal_brief_artifact_id": proposal_rec["artifact_id"],
            "revision": revision,
            "revision_notes": revision_notes,
        }
        if interpretation is not None:
            report_payload["interpretation"] = interpretation
        rec = self._persist_artifact(state, "ANALYSIS_REPORT", "synthesis", report_payload, now)
        report_id = self._upsert_report(state, report_payload, snapshot["snapshot_id"], now)
        self._finish_node(node_id, result_digest=rec["digest"])
        msg_type = "revision_submitted" if revision > 0 else "review_request"
        self._log_message(
            state, "synthesis", "review", msg_type,
            {
                "artifact_id": rec["artifact_id"], "report_id": report_id,
                "revision": revision, "findings_count": 0,
                "citations_count": len(citations), "scene": scene,
            }, now,
        )
        return rec

    def _run_synthesis(
        self, state: dict[str, Any], node_id: str, bundle_rec: dict[str, Any],
        proposal_rec: dict[str, Any], *, revision: int, notes: list[dict[str, Any]],
    ) -> dict[str, Any]:
        request = state["request"]
        analysis_id = state["analysis_id"]
        snapshot = state["snapshot"]
        now = now_db()
        self._start_node(analysis_id, node_id, now)
        bundle = bundle_rec["payload"]
        proposal = proposal_rec["payload"]
        suggestions = proposal["params"]["suggestions"]
        plan_citations = list(proposal.get("evidence_refs") or [])
        primary_plan_citation = next(iter(plan_citations), "")
        findings: list[dict[str, Any]] = []
        for s in suggestions:
            citation = f"sku:{s['sku_id']}:classification"
            if citation not in plan_citations and primary_plan_citation:
                citation = primary_plan_citation
            findings.append({
                "sku_id": s["sku_id"], "classification": s["classification"],
                "suggested_qty": int(s["suggested_qty"]), "transport": s["transport"],
                "est_cost_cents": int(s["est_cost_cents"]), "citation": citation,
            })
        citations: list[str] = []
        for f in findings:
            if f["citation"] and f["citation"] not in citations:
                citations.append(f["citation"])
        for item in bundle["items"]:
            if item["citation"] not in citations:
                citations.append(item["citation"])
        for c in plan_citations:
            if c not in citations:
                citations.append(c)
        metrics: list[dict[str, Any]] = []
        for item in bundle["items"]:
            if item["type"] == "SQL":
                for row in (item.get("payload") or {}).get("rows") or []:
                    metrics.append({
                        "metric_key": "inventory_available_total",
                        "value": str(row.get("value")),
                        "unit": str(row.get("unit") or "qty"),
                        "citation": item["citation"],
                    })
        facts = [
            f"{f['sku_id']} 分类 {f['classification']}，建议补货 {f['suggested_qty']} 件，"
            f"运输 {f['transport']}，预计成本 {f['est_cost_cents']} 分。"
            for f in findings
        ]
        facts.extend(f"{m['metric_key']}={m['value']} {m['unit']}。" for m in metrics)
        if not facts:
            facts.append(f"{request.warehouse_id} 快照读取成功，未发现需要补货的 SKU。")
        hypotheses = [
            f"若促销节奏与到货假设保持不变，建议数量在 {proposal['policy_version']} 窗口内有效。",
        ]
        limitations = [
            "仅基于截至 as_of 的固定快照与规则基线，不含图投影与外部实时数据。",
            "本报告仅为分析建议，未冻结提案、未经过审批门禁、未执行任何写操作。",
        ]
        base_summary = (
            f"{request.warehouse_id} 共 {len(suggestions)} 个 SKU 建议补货，"
            f"预计成本 {proposal['params']['total_cost_cents']} 分，"
            f"预算上限 {proposal['params']['budget_cents']} 分，"
            + ("预算内。" if proposal["params"]["budget_ok"] else "超出预算，禁止直接执行。")
        )
        if not suggestions:
            base_summary = f"{request.warehouse_id} 当前没有需要补货的 SKU。"
        title = f"{request.warehouse_id} 补货分析报告"
        fact_citations: list[str] = []
        knowledge_fact_citations: list[str] = []
        if request.scene == "KNOWLEDGE":
            knowledge_items = [it for it in bundle["items"] if it.get("type") == "KNOWLEDGE"]
            knowledge_fact_citations = [str(it["citation"]) for it in knowledge_items]
            knowledge_facts = [
                str(it.get("summary") or "").strip()
                for it in knowledge_items if str(it.get("summary") or "").strip()
            ]
            facts = knowledge_facts or ["知识库未检索到可用片段。"]
            metrics = []
            findings = []
            citations = knowledge_fact_citations or citations
            hypotheses = ["回答仅适用于当前已授权知识库中的有效版本，政策更新后需重新检索。"]
            limitations = [
                "仅基于已授权且有效的知识库片段，不包含外部实时数据或未授权文档。",
                "若知识库未命中或版本过期，系统会明确披露证据不足，不编造政策结论。",
            ]
            base_summary = (
                f"知识库命中 {len(knowledge_items)} 条有效片段：{knowledge_facts[0]}"
                if knowledge_facts else "知识库未检索到可用片段，无法给出有依据的回答。"
            )
            title = f"{request.warehouse_id} 知识问答报告"
        if request.scene == "GRAPH":
            graph_items = [it for it in bundle["items"] if it.get("type") == "GRAPH"]
            fact_citations = [it["citation"] for it in graph_items]
            fact_citations = [it["citation"] for it in graph_items]
            graph_facts = [
                f"图路径 {it['citation']}：{it.get('summary') or ''}（来源表："
                f"{', '.join(str(n.get('source', {}).get('table')) for n in ((it.get('payload') or {}).get('path') or {}).get('nodes', []))}）。"
                for it in graph_items
            ]
            facts = graph_facts or ["图查询未返回可用路径。"]
            hypotheses = ["若同一快照的派生图投影未变化，图路径与来源引用保持有效。"]
            limitations = [
                "仅基于同一 READY 快照的派生 Neo4j 图投影，图结果不是独立事实源。",
                "只读图查询，不执行任何写入、审批或外部平台操作。",
            ]
            base_summary = (
                f"{request.warehouse_id} 图关系查询返回 {len(graph_items)} 条来源路径，"
                f"路径均带快照与来源表引用。"
            )
            title = f"{request.warehouse_id} 图关系分析报告"
        revision_notes = [str(n.get("message") or n.get("code")) for n in notes]
        revision_issues = [
            {"code": str(n.get("code") or "REVIEW_ISSUE"), "message": str(n.get("message") or "")[:300]}
            for n in (notes or [])[:8]
        ]
        if revision:
            base_summary = f"{base_summary}（修订 {revision}：已处理审校意见）"
            limitations.append("已根据 A08 审校意见完成修订并重新校验证据引用。")
        live_context = {
            "analysis_id": analysis_id, "revision": revision,
            "base_summary": base_summary, "warehouse_id": request.warehouse_id,
            "revision_notes": revision_notes,
            "review_issues": revision_issues,
            "suggestion_count": len(suggestions),
            "total_cost_cents": proposal["params"]["total_cost_cents"],
            "citations": citations[:20],
            "question": request.question,
            "facts": facts[:20],
            "metrics": metrics[:20],
            "findings": findings[:20],
            "hypotheses": hypotheses,
            "limitations": limitations,
            "policy_version": proposal["policy_version"],
            "as_of": request.as_of,
            "snapshot_id": snapshot["snapshot_id"],
            "evidence_items": [
                {"type": it.get("type"), "citation": it.get("citation"), "summary": it.get("summary")}
                for it in (bundle.get("items") or [])[:20]
            ],
        }
        knowledge_has_evidence: bool | None = None
        allowed_citations = set(citations)
        if request.scene == "KNOWLEDGE":
            knowledge_items = [it for it in bundle["items"] if it.get("type") == "KNOWLEDGE"]
            knowledge_has_evidence = bool(knowledge_items)
            allowed_citations = set(knowledge_fact_citations)
            live_context["citations"] = knowledge_fact_citations[:20]
            live_context["knowledge_items"] = [
                {"citation": it["citation"], "summary": str(it.get("summary") or "")}
                for it in knowledge_items[:20]
            ]
            live_context["knowledge_has_evidence"] = knowledge_has_evidence
        grounding_sources = {
            "model_context": live_context,
            "base_summary": base_summary,
            "facts": facts,
            "metrics": metrics,
            "findings": findings,
            "hypotheses": hypotheses,
            "limitations": limitations,
            "citations": list(citations),
            "scope": {
                "warehouse_id": request.warehouse_id,
                "snapshot_id": snapshot["snapshot_id"],
                "policy_version": proposal["policy_version"],
                "as_of": request.as_of,
            },
        }
        if state["mode"] == "live":
            insights = self._synthesis_domain_insights(state, request.scene)
            if insights:
                live_context["domain_insights"] = insights
                grounding_sources["domain_insights"] = insights
        summary, interpretation = self._run_synthesis_model(
            state,
            scene=request.scene,
            base_summary=base_summary,
            model_context=live_context,
            grounding_sources=grounding_sources,
            allowed_citations=allowed_citations,
            knowledge_has_evidence=knowledge_has_evidence,
            revision=revision,
        )
        report_payload = {
            "title": title,
            "summary": summary,
            "facts": facts,
            "hypotheses": hypotheses,
            "limitations": limitations,
            "findings": findings,
            "metrics": metrics,
            "citations": citations,
            "scope": {
                "tenant_id": request.tenant_id, "env_id": request.env_id,
                "warehouse_id": request.warehouse_id,
                "sku_ids": list(request.sku_ids),
                "snapshot_id": snapshot["snapshot_id"],
                "policy_version": proposal["policy_version"],
                "as_of": request.as_of,
            },
            "evidence_bundle_artifact_id": bundle_rec["artifact_id"],
            "proposal_brief_artifact_id": proposal_rec["artifact_id"],
            "revision": revision,
            "revision_notes": revision_notes,
        }
        if interpretation is not None:
            report_payload["interpretation"] = interpretation
        rec = self._persist_artifact(state, "ANALYSIS_REPORT", "synthesis", report_payload, now)
        report_id = self._upsert_report(
            state, report_payload, snapshot["snapshot_id"], now,
            graph_fact_citations=fact_citations if request.scene == "GRAPH" else None,
            knowledge_fact_citations=(
                knowledge_fact_citations if request.scene == "KNOWLEDGE" else None
            ),
        )
        self._finish_node(node_id, result_digest=rec["digest"])
        msg_type = "revision_submitted" if revision > 0 else "review_request"
        self._log_message(
            state, "synthesis", "review", msg_type,
            {
                "artifact_id": rec["artifact_id"], "report_id": report_id,
                "revision": revision, "findings_count": len(findings),
                "citations_count": len(citations),
            }, now,
        )
        return rec

    def _run_review(
        self, state: dict[str, Any], node_id: str, report_rec: dict[str, Any],
        bundle_rec: dict[str, Any], proposal_rec: dict[str, Any], *,
        revision: int, can_revise: bool,
    ) -> tuple[dict[str, Any], str]:
        request = state["request"]
        analysis_id = state["analysis_id"]
        now = now_db()
        self._start_node(analysis_id, node_id, now)
        report = report_rec["payload"]
        import app.agents.engine as engine_pkg

        hard = engine_pkg.evaluate_hard_checks(report, bundle_rec["payload"], proposal_rec["payload"])
        model_context = {
            "analysis_id": analysis_id, "revision": revision,
            "hard_checks": hard,
            "report_artifact_id": report_rec["artifact_id"],
            "report_summary": report.get("summary"),
            "summary": report["summary"],
            "scene": request.scene,
            "can_revise": bool(can_revise),
            "interpretation": report.get("interpretation"),
            "citations": list(report.get("citations") or [])[:20],
            "citations_count": len(report["citations"]),
            "findings_count": len(report["findings"]),
        }
        try:
            response = self._call_model(
                state, "A08", "a08_review", build_model_messages("a08_review", model_context),
                response_schema=REVIEW_RESPONSE_SCHEMA,
            )
            model_verdict = response.structured["verdict"] if response.structured else (
                "PASS" if hard["ok"] else "INSUFFICIENT"
            )
            model_issues = list(response.structured["issues"]) if response.structured else []
        except AppError as exc:
            if exc.code == ErrorCode.BUDGET_EXHAUSTED:
                raise
            state["degraded"] = True
            state["degraded_reason"] = exc.code.value
            model_verdict = "PASS" if hard["ok"] else "INSUFFICIENT"
            model_issues = []
        verdict, issues = combine_review_verdict(
            hard, model_verdict, model_issues, can_revise=can_revise,
        )
        verdict_payload = {
            "verdict": verdict, "issues": issues, "hard_checks": hard,
            "reviewed_artifact_id": report_rec["artifact_id"],
        }
        rec = self._persist_artifact(state, "REVIEW_VERDICT", "review", verdict_payload, now)
        if verdict in {"PASS", "INSUFFICIENT"}:
            self._finish_node(node_id, result_digest=rec["digest"])
            self._log_message(
                state, "review", "coordinator", "review_result",
                {"verdict": verdict, "issues": issues, "artifact_id": rec["artifact_id"]}, now,
            )
        return rec, verdict
