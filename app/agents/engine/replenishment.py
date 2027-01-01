# -*- coding: utf-8 -*-
"""补货与补货规划场景 mixin（从 engine.py 机械拆出，行为不变）。"""
from __future__ import annotations

import threading
from typing import Any
from app.domain.errors import AppError, ErrorCode
from app.infrastructure.util import canonical_json, make_id, now_db, sha256_hex


class ReplenishmentMixin:
    def _run_replenishment(self, state: dict[str, Any], node_id: str) -> dict[str, Any]:
        request = state["request"]
        analysis_id = state["analysis_id"]
        now = now_db()
        self._start_node(analysis_id, node_id, now)
        self._log_message(
            state, "coordinator", "replenishment", "task_started", {"role": "replenishment"}, now,
        )
        tools = self._tools()
        ctx = self._tool_ctx(state, "A03")
        args: dict[str, Any] = {"warehouse_id": request.warehouse_id}
        if request.sku_ids:
            args["sku_ids"] = list(request.sku_ids)
        res = tools.invoke(ctx, "plan_replenishment", args)
        plan = res.result
        suggestions = [
            {
                "sku_id": s["sku_id"], "classification": s["classification"],
                "suggested_qty": int(s["suggested_qty"]), "transport": s["transport"],
                "est_cost_cents": int(s["est_cost_cents"]),
            }
            for s in plan.get("suggestions") or []
        ]
        payload_hash = sha256_hex(canonical_json({
            "action": "replenishment", "warehouse_id": request.warehouse_id, "suggestions": suggestions,
        }))
        proposal = {
            "action": "replenishment",
            "domain": "supply",
            "target": {"warehouse_id": request.warehouse_id, "sku_ids": [s["sku_id"] for s in suggestions]},
            "params": {
                "suggestions": suggestions,
                "total_cost_cents": int(plan.get("total_cost_cents") or 0),
                "budget_cents": int(plan.get("budget_cents") or 0) or 1,
                "budget_ok": bool(plan.get("budget_ok")),
                "policy_version": str(plan.get("policy_version") or ""),
            },
            "calc_id": str(plan["plan_calc_id"]),
            "policy_version": str(plan.get("policy_version") or ""),
            "snapshot_version": int(state["snapshot"]["version"]),
            "snapshot_hash": str(state["snapshot"]["hash"]),
            "expected_payload_hash": payload_hash,
            "evidence_refs": list(res.citations),
        }
        rec = self._persist_artifact(state, "PROPOSAL_BRIEF", "replenishment", proposal, now)
        ev_items = [{
            "type": "METRIC", "source_id": c, "source_version": proposal["policy_version"] or "v1",
            "citation": c, "summary": "补货计划引用", "payload": {},
        } for c in res.citations]
        ev_map = self._persist_evidence_refs(state, "NODE", node_id, ev_items, now)
        with state.setdefault("state_lock", threading.RLock()):
            state["citation_to_evidence"].update(ev_map)
        replenishment_summary = (
            f"{request.warehouse_id} 共 {len(suggestions)} 个 SKU 建议补货，"
            f"预计成本 {proposal['params']['total_cost_cents']} 分，"
            f"预算上限 {proposal['params']['budget_cents']} 分，"
            + ("预算内。" if proposal["params"]["budget_ok"] else "超出预算，禁止直接执行。")
        )
        if not suggestions:
            replenishment_summary = f"{request.warehouse_id} 当前没有需要补货的 SKU。"
        self._run_domain_insight(
            state, role_code="A03", domain="supply", scene=request.scene,
            base_summary=replenishment_summary,
            rule_result={
                "action": "replenishment",
                "policy_version": proposal["policy_version"],
                "suggestions": suggestions,
                "total_cost_cents": proposal["params"]["total_cost_cents"],
                "budget_cents": proposal["params"]["budget_cents"],
                "budget_ok": proposal["params"]["budget_ok"],
            },
            citations=proposal.get("evidence_refs") or res.citations,
            proposal_artifact_id=rec["artifact_id"],
        )
        self._finish_node(node_id, result_digest=rec["digest"])
        self._log_message(
            state, "replenishment", "synthesis", "proposal_ready",
            {
                "artifact_id": rec["artifact_id"], "calc_id": proposal["calc_id"],
                "suggestion_count": len(suggestions),
                "total_cost_cents": proposal["params"]["total_cost_cents"],
            }, now,
        )
        return rec

    def _run_replenishment_plan(self, state: dict[str, Any], node_id: str) -> dict[str, Any]:
        """A03 read-only planning brief: strict v5 suggestions + procurement risk overlay."""
        request = state["request"]
        analysis_id = state["analysis_id"]
        now = now_db()
        self._start_node(analysis_id, node_id, now)
        self._log_message(
            state, "coordinator", "replenishment", "task_started", {"role": "replenishment"}, now,
        )
        tools = self._tools()
        ctx = self._tool_ctx(state, "A03")
        args: dict[str, Any] = {"warehouse_id": request.warehouse_id}
        if request.sku_ids:
            args["sku_ids"] = list(request.sku_ids)
        workbench_res = tools.invoke(ctx, "replenishment_workbench", args)
        procurement_res = tools.invoke(ctx, "procurement_overview", {"warehouse_id": request.warehouse_id})
        workbench = workbench_res.result
        procurement = procurement_res.result
        if (
            int(workbench.get("snapshot_version") or 0) != int(procurement.get("snapshot_version") or 0)
            or str(workbench.get("snapshot_hash") or "") != str(procurement.get("snapshot_hash") or "")
        ):
            raise AppError(
                ErrorCode.SNAPSHOT_MISMATCH,
                "replenishment_workbench 与 procurement_overview 快照版本/哈希不一致",
            )
        policy_version = str(workbench.get("policy_version") or "")
        suggestions = [{
            "sku_id": str(s["sku_id"]),
            "classification": str(s["classification"]),
            "suggested_qty": int(s["suggested_qty"]),
            "transport": str(s["transport"]),
            "est_cost_cents": int(s["est_cost_cents"]),
        } for s in (workbench.get("suggestions") or []) if int(s.get("suggested_qty") or 0) > 0]
        lines = list(workbench.get("lines") or [])
        blocked_skus = [{
            "sku_id": str(line["sku_id"]),
            "block_reasons": list(line.get("block_reasons") or []),
        } for line in sorted(lines, key=lambda x: str(x.get("sku_id"))) if line.get("supply_blocked")]
        blocked_sku_ids = [b["sku_id"] for b in blocked_skus]
        total_cost_cents = int(workbench.get("total_cost_cents") or 0)
        budget_cents = int(workbench.get("budget_cents") or 0) or 1
        budget_ok = bool(workbench.get("budget_ok"))

        relevant_suppliers = sorted({
            str(sid) for sid in (
                [s.get("supplier_id") for s in (workbench.get("suggestions") or [])]
                + [line.get("supplier_id") for line in lines if line.get("supply_blocked")]
            ) if sid
        })
        scorecards = {str(c.get("supplier_id")): c for c in (procurement.get("suppliers") or [])}
        supplier_risks: list[dict[str, Any]] = []
        risk_notes: list[str] = []
        for blocked in blocked_skus:
            risk_notes.append(
                f"{blocked['sku_id']} 被阻断（{', '.join(blocked['block_reasons'])}），不输出补货建议。"
            )
        for sid in relevant_suppliers:
            card = scorecards.get(sid)
            if card is None:
                entry = {
                    "supplier_id": sid,
                    "supplier_name": sid,
                    "status": "NO_DATA",
                    "score": None,
                    "on_time_rate_bps": None,
                    "sample_size": 0,
                    "min_sample": int(procurement.get("scorecard_min_sample") or 1),
                    "overdue_po_count": 0,
                    "qc_exception_po_count": 0,
                    "qty_discrepancy_po_count": 0,
                    "risk_notes": ["采购履约未返回该供应商评分卡，不推断履约表现。"],
                }
            else:
                status = str(card.get("status") or "")
                sample_size = int(card.get("sample_size") or 0)
                min_sample = int(card.get("min_sample") or 0) or 1
                scored = status == "SCORED" and sample_size >= min_sample
                score = card.get("score") if scored else None
                rate = card.get("on_time_rate_bps") if scored else None
                notes: list[str] = []
                if scored:
                    notes.append(
                        f"近 {int(card.get('window_days') or procurement.get('scorecard_window_days') or 0)} 天"
                        f"准时率 {float(score):.2f}%（样本 {sample_size} 张）。"
                    )
                else:
                    notes.append(
                        f"{card.get('message') or '样本不足，暂不评分'}；已完成采购单 {sample_size} 张，"
                        f"至少需要 {min_sample} 张，不评分。"
                    )
                if int(card.get("overdue_po_count") or 0) > 0:
                    notes.append(f"未到齐逾期采购单 {int(card['overdue_po_count'])} 张。")
                if int(card.get("qc_exception_po_count") or 0) > 0:
                    notes.append(f"质检异常采购单 {int(card['qc_exception_po_count'])} 张。")
                if int(card.get("qty_discrepancy_po_count") or 0) > 0:
                    notes.append(f"数量差异采购单 {int(card['qty_discrepancy_po_count'])} 张。")
                entry = {
                    "supplier_id": sid,
                    "supplier_name": str(card.get("supplier_name") or sid),
                    "status": status,
                    "score": score,
                    "on_time_rate_bps": rate,
                    "sample_size": sample_size,
                    "min_sample": min_sample,
                    "overdue_po_count": int(card.get("overdue_po_count") or 0),
                    "qc_exception_po_count": int(card.get("qc_exception_po_count") or 0),
                    "qty_discrepancy_po_count": int(card.get("qty_discrepancy_po_count") or 0),
                    "risk_notes": notes,
                }
                risk_notes.append(f"供应商 {sid}：{' '.join(notes)}")
            supplier_risks.append(entry)

        recommended_actions: list[str] = []
        if blocked_skus:
            recommended_actions.append(
                "先核对阻断 SKU 的收货与质检差异，解除阻断后再纳入补货审批："
                + ",".join(blocked_sku_ids)
                + "。"
            )
        if not budget_ok:
            recommended_actions.append("基准计划超出预算，禁止直接提交执行，由人工调整需求或预算后重新计算。")
        problematic = [
            r["supplier_id"] for r in supplier_risks
            if r["overdue_po_count"] or r["qc_exception_po_count"] or r["qty_discrepancy_po_count"]
        ]
        if problematic:
            recommended_actions.append(
                "与供应商核实未关闭采购单异常（逾期/质检/数量差异）后再提交人工审批："
                + ",".join(problematic)
                + "。"
            )
        if suggestions:
            recommended_actions.append(
                f"按 {policy_version} 基准建议提交人工审批（{len(suggestions)} 个 SKU，合计 "
                f"{total_cost_cents} 分）；Agent 不改写数量。"
            )
        else:
            recommended_actions.append("当前没有正建议，无需提交补货审批。")

        base_summary = (
            f"{request.warehouse_id} 基于 {policy_version}：{len(lines)} 个 SKU，"
            f"{len(suggestions)} 个正建议，预计成本 {total_cost_cents} 分，"
            f"预算上限 {budget_cents} 分（{'预算内' if budget_ok else '超预算'}）；"
            f"阻断 SKU {len(blocked_sku_ids)} 个，供应商风险 {len(supplier_risks)} 项。"
        )
        planning = {
            "policy_version": policy_version,
            "base_summary": base_summary,
            "blocked_sku_ids": blocked_sku_ids,
            "blocked_skus": blocked_skus,
            "supplier_risks": supplier_risks,
            "risk_notes": risk_notes,
            "recommended_actions": recommended_actions,
            "scope_basis": "V5_WORKBENCH_POSITIVE_SUGGESTIONS",
        }
        params = {
            "suggestions": suggestions,
            "total_cost_cents": total_cost_cents,
            "budget_cents": budget_cents,
            "budget_ok": budget_ok,
            "policy_version": policy_version,
            "planning": planning,
        }
        payload_hash = sha256_hex(canonical_json({
            "action": "replenishment", "warehouse_id": request.warehouse_id, "params": params,
        }))
        evidence_refs = list(dict.fromkeys(
            [str(c) for c in workbench_res.citations] + [str(c) for c in procurement_res.citations]
        ))
        proposal = {
            "action": "replenishment",
            "domain": "supply",
            "target": {"warehouse_id": request.warehouse_id, "sku_ids": [s["sku_id"] for s in suggestions]},
            "params": params,
            "calc_id": str(workbench.get("plan_calc_id") or ""),
            "policy_version": policy_version,
            "snapshot_version": int(state["snapshot"]["version"]),
            "snapshot_hash": str(state["snapshot"]["hash"]),
            "expected_payload_hash": payload_hash,
            "evidence_refs": evidence_refs,
        }
        rec = self._persist_artifact(state, "PROPOSAL_BRIEF", "replenishment", proposal, now)
        ev_items = [{
            "type": "METRIC", "source_id": c, "source_version": policy_version or "v5",
            "citation": c, "summary": "补货规划只读引用", "payload": {},
        } for c in evidence_refs]
        ev_map = self._persist_evidence_refs(state, "NODE", node_id, ev_items, now)
        with state.setdefault("state_lock", threading.RLock()):
            state["citation_to_evidence"].update(ev_map)
        self._run_domain_insight(
            state, role_code="A03", domain="supply", scene=request.scene,
            base_summary=base_summary,
            rule_result={
                "action": "replenishment",
                "policy_version": policy_version,
                "suggestions": suggestions,
                "total_cost_cents": total_cost_cents,
                "budget_cents": budget_cents,
                "budget_ok": budget_ok,
                "blocked_sku_ids": blocked_sku_ids,
                "supplier_risks": supplier_risks,
                "risk_notes": risk_notes[:20],
                "recommended_actions": recommended_actions[:20],
            },
            citations=evidence_refs,
            proposal_artifact_id=rec["artifact_id"],
        )
        self._finish_node(node_id, result_digest=rec["digest"])
        self._log_message(
            state, "replenishment", "synthesis", "proposal_ready",
            {
                "artifact_id": rec["artifact_id"], "calc_id": proposal["calc_id"],
                "suggestion_count": len(suggestions),
                "blocked_sku_count": len(blocked_sku_ids),
                "total_cost_cents": total_cost_cents,
            }, now,
        )
        return rec

    def _run_replenishment_plan_synthesis(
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
        params = proposal.get("params") or {}
        planning = params.get("planning") or {}
        suggestions = list(params.get("suggestions") or [])
        plan_citations = [str(c) for c in (proposal.get("evidence_refs") or [])]
        fallback_citation = (
            next((c for c in plan_citations if c.startswith("snapshot:")), "")
            or next(iter(plan_citations), "")
        )
        if not fallback_citation:
            fallback_citation = next(
                (str(it["citation"]) for it in (bundle.get("items") or []) if it.get("citation")),
                f"snapshot:{snapshot['snapshot_id']}:supply",
            )
        findings = [{
            "sku_id": s["sku_id"],
            "classification": s["classification"],
            "suggested_qty": int(s["suggested_qty"]),
            "transport": s["transport"],
            "est_cost_cents": int(s["est_cost_cents"]),
            "citation": fallback_citation,
        } for s in suggestions]
        citations: list[str] = []
        for citation in (
            [f["citation"] for f in findings]
            + [str(it["citation"]) for it in (bundle.get("items") or []) if it.get("citation")]
            + plan_citations
        ):
            if citation and citation not in citations:
                citations.append(citation)
        policy_version = str(planning.get("policy_version") or proposal.get("policy_version") or "")
        blocked_skus = list(planning.get("blocked_skus") or [])
        supplier_risks = list(planning.get("supplier_risks") or [])
        total_cost_cents = int(params.get("total_cost_cents") or 0)
        budget_cents = int(params.get("budget_cents") or 0)
        budget_ok = bool(params.get("budget_ok"))
        facts: list[str] = [
            f"基准口径：{planning.get('base_summary') or ''}".strip(),
        ]
        for finding in findings:
            facts.append(
                f"{finding['sku_id']} 分类 {finding['classification']}，建议补货 "
                f"{finding['suggested_qty']} 件，运输 {finding['transport']}，预计成本 "
                f"{finding['est_cost_cents']} 分。"
            )
        for blocked in blocked_skus:
            facts.append(
                f"{blocked['sku_id']} 被阻断（{', '.join(blocked.get('block_reasons') or [])}），"
                "不输出补货建议，需先核对收货/质检数据。"
            )
        for risk in supplier_risks:
            sid = risk.get("supplier_id")
            name = risk.get("supplier_name") or sid
            counts = (
                f"逾期 {risk.get('overdue_po_count', 0)} 张、质检异常 "
                f"{risk.get('qc_exception_po_count', 0)} 张、数量差异 "
                f"{risk.get('qty_discrepancy_po_count', 0)} 张"
            )
            if risk.get("status") == "SCORED" and risk.get("score") is not None:
                facts.append(
                    f"供应商 {sid}（{name}）准时率 {float(risk['score']):.2f}%"
                    f"（样本 {risk.get('sample_size', 0)}/{risk.get('min_sample', 0)} 张）；{counts}。"
                )
            else:
                facts.append(
                    f"供应商 {sid}（{name}）状态 {risk.get('status')}，样本 "
                    f"{risk.get('sample_size', 0)}/{risk.get('min_sample', 0)} 张，样本不足或未评分，"
                    f"不输出分数；{counts}。"
                )
        facts.append(
            f"预算结论：合计 {total_cost_cents} 分，预算上限 {budget_cents} 分，"
            + ("预算内。" if budget_ok else "超出预算，禁止直接提交执行。")
        )
        facts.append(f"证据包共 {len(bundle.get('items') or [])} 条可核验证据（快照/知识/SQL）。")
        if suggestions:
            base_summary = (
                f"{request.warehouse_id} 基于 {policy_version}：{len(suggestions)} 个 SKU 正建议，"
                f"预计成本 {total_cost_cents} 分，预算上限 {budget_cents} 分，"
                + ("预算内。" if budget_ok else "超出预算，禁止直接提交执行。")
                + f"阻断 SKU {len(blocked_skus)} 个。"
            )
        else:
            base_summary = (
                f"{request.warehouse_id} 基于 {policy_version}：当前没有正建议，无需提交补货审批；"
                f"阻断 SKU {len(blocked_skus)} 个。"
            )
        if any(risk.get("status") != "SCORED" for risk in supplier_risks):
            base_summary += "部分供应商样本不足或未评分，不输出评分。"
        title = f"{request.warehouse_id} 补货规划报告（v5 规则基准 + 履约风险）"
        hypotheses = [
            "若快照、v5 策略与采购履约事实保持不变，本规划解读在当前策略有效期内成立。",
            "供应商评分与履约异常变化需结合后续观察窗口复核，不代表因果关系。",
        ]
        limitations = [
            "Agent 只做证据整合、风险提示与审批前解读，不改写 v5 数量，不冻结/审批/执行。",
            "仅基于 SP-2027-04-v5 补货工作台与采购履约只读事实，不含外部实时数据；"
            "实际审批与执行仍须走人工门禁。",
        ]
        revision_notes = [str(n.get("message") or n.get("code")) for n in notes]
        if revision:
            base_summary = f"{base_summary}（修订 {revision}：已处理审校意见）"
            limitations.append("已根据 A08 审校意见完成修订并重新校验证据引用。")
        model_context = {
            "analysis_id": analysis_id, "revision": revision,
            "base_summary": base_summary, "warehouse_id": request.warehouse_id,
            "scene": request.scene, "suggestion_count": len(suggestions),
            "blocked_sku_count": len(blocked_skus), "citations": citations[:20],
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
            "findings": findings,
            "citations": citations,
            "planning": planning,
        }
        if state["mode"] == "live":
            insights = self._synthesis_domain_insights(state, request.scene)
            if insights:
                model_context["domain_insights"] = insights
                grounding_sources["domain_insights"] = insights
        summary, interpretation = self._run_synthesis_model(
            state,
            scene=request.scene,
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
            "findings": findings,
            "metrics": [],
            "citations": citations,
            "scope": {
                "tenant_id": request.tenant_id, "env_id": request.env_id,
                "warehouse_id": request.warehouse_id,
                "sku_ids": list(request.sku_ids),
                "snapshot_id": snapshot["snapshot_id"],
                "policy_version": policy_version,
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
                "revision": revision, "findings_count": len(findings),
                "citations_count": len(citations), "scene": request.scene,
            }, now,
        )
        return rec
