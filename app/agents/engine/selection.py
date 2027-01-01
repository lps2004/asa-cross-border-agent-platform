# -*- coding: utf-8 -*-
"""选品评估场景 mixin（从 engine.py 机械拆出，行为不变）。"""
from __future__ import annotations

import threading
from typing import Any
from app.domain.errors import AppError, ErrorCode
from app.infrastructure.util import canonical_json, make_id, now_db, sha256_hex


class SelectionMixin:
    def _run_product_selection(self, state: dict[str, Any], node_id: str) -> dict[str, Any]:
        """A03 read-only selection brief: operations overview + demo market snapshot candidates."""
        request = state["request"]
        analysis_id = state["analysis_id"]
        now = now_db()
        self._start_node(analysis_id, node_id, now)
        self._log_message(
            state, "coordinator", "replenishment", "task_started",
            {"role": "replenishment", "scene": "PRODUCT_SELECTION"}, now,
        )
        tools = self._tools()
        ctx = self._tool_ctx(state, "A03")
        args = {"warehouse_id": request.warehouse_id, "window_days": 30}
        overview_res = tools.invoke(ctx, "operations_overview", args)
        selection_res = tools.invoke(ctx, "selection_candidates", args)
        overview = overview_res.result
        selection = selection_res.result
        freshness = selection.get("data_freshness") or {}
        supply_version = int(overview.get("snapshot_version") or 0)
        supply_hash = str(overview.get("snapshot_hash") or "")
        sel_version = int(freshness.get("supply_snapshot_version") or 0)
        sel_hash = str(freshness.get("supply_snapshot_hash") or "")
        if supply_version <= 0 or supply_version != sel_version or not supply_hash or supply_hash != sel_hash:
            raise AppError(
                ErrorCode.SNAPSHOT_MISMATCH,
                "operations_overview 与 selection_candidates 供应快照版本/哈希不一致",
            )
        market_snapshot = dict(selection.get("snapshot") or {})
        market_snapshot_id = str(market_snapshot.get("snapshot_id") or "")
        if not market_snapshot_id:
            raise AppError(ErrorCode.DATA_INCOMPLETE, "selection_candidates 缺少市场快照标识")
        policy_version = str(selection.get("policy_version") or "")
        weights = {str(k): int(v) for k, v in (selection.get("weights") or {}).items()}
        candidates: list[dict[str, Any]] = []
        for c in selection.get("candidates") or []:
            breakdown = {
                str(k): (None if v is None else int(v))
                for k, v in (c.get("score_breakdown") or {}).items()
            }
            candidates.append({
                "offer_id": str(c.get("offer_id") or ""),
                "matched_sku_id": None if c.get("matched_sku_id") is None else str(c.get("matched_sku_id")),
                "recommendation": str(c.get("recommendation") or ""),
                "score_total": None if c.get("score_total") is None else int(c.get("score_total")),
                "score_breakdown": breakdown,
                "missing_dimensions": [str(d) for d in (c.get("missing_dimensions") or [])],
            })
        matched_sku_ids = sorted({
            c["matched_sku_id"] for c in candidates if c["matched_sku_id"]
        })
        disclaimer = (
            "演示合成市场快照（非真实抓取）；评分为确定性规则辅助排序，毛利为商品成本估算；"
            "只做选品建议，不自动改价、上架、下架、补货、审批或执行。"
        )
        selection_block = {
            "snapshot_id": f"SUPPLY-v{supply_version}",
            "market_snapshot_id": market_snapshot_id,
            "market_as_of": str(market_snapshot.get("as_of") or ""),
            "window_days": int(selection.get("window_days") or 30),
            "weights": weights,
            "candidates": candidates,
            "disclaimer": disclaimer,
        }
        params = {"selection": selection_block}
        payload_hash = sha256_hex(canonical_json({
            "action": "product_selection", "warehouse_id": request.warehouse_id, "params": params,
        }))
        evidence_refs = list(dict.fromkeys(
            [str(c) for c in overview_res.citations] + [str(c) for c in selection_res.citations]
        ))
        proposal = {
            "action": "product_selection",
            "domain": "product_selection",
            "target": {"warehouse_id": request.warehouse_id, "sku_ids": matched_sku_ids},
            "params": params,
            "calc_id": f"CALC-M22-{payload_hash[:12]}",
            "policy_version": policy_version,
            "snapshot_version": supply_version,
            "snapshot_hash": supply_hash,
            "expected_payload_hash": payload_hash,
            "evidence_refs": evidence_refs,
        }
        rec = self._persist_artifact(state, "PROPOSAL_BRIEF", "replenishment", proposal, now)
        detail_candidates: list[dict[str, Any]] = []
        detail_citations: list[str] = []
        for c in selection.get("candidates") or []:
            raw_breakdown = c.get("score_breakdown") or {}
            breakdown = {
                dim: (None if raw_breakdown.get(dim) is None else int(raw_breakdown[dim]))
                for dim in ("demand", "competition", "margin", "supply", "risk")
            }
            rating = c.get("rating")
            if isinstance(rating, bool) or not isinstance(rating, (int, float)):
                rating = None
            review_count = c.get("review_count")
            if isinstance(review_count, bool) or not isinstance(review_count, int):
                review_count = None
            candidate_citations = [str(x)[:160] for x in (c.get("citations") or []) if isinstance(x, str) and x]
            for ref in candidate_citations:
                if ref not in detail_citations:
                    detail_citations.append(ref)
            detail_candidates.append({
                "offer_id": str(c.get("offer_id") or ""),
                "matched_sku_id": None if c.get("matched_sku_id") is None else str(c.get("matched_sku_id")),
                "title": str(c.get("title") or "")[:300],
                "category": str(c.get("category") or "")[:100],
                "platform_label": str(c.get("platform_label") or "")[:80],
                "competitor_name": str(c.get("competitor_name") or "")[:120],
                "price_cents": int(c.get("price_cents") or 0),
                "currency": str(c.get("currency") or "")[:8],
                "rating": rating,
                "review_count": review_count,
                "recommendation": str(c.get("recommendation") or ""),
                "score_total": None if c.get("score_total") is None else int(c.get("score_total")),
                "score_breakdown": breakdown,
                "missing_dimensions": [
                    str(d) for d in (c.get("missing_dimensions") or [])
                    if str(d) in ("demand", "competition", "margin", "supply", "risk")
                ][:5],
                "margin_rate_bps": None if c.get("margin_rate_bps") is None else int(c.get("margin_rate_bps")),
                "data_gaps": [str(g)[:600] for g in (c.get("data_gaps") or [])][:20],
                "reasons": [str(r)[:600] for r in (c.get("reasons") or [])][:20],
                "citations": candidate_citations[:40],
                "source_ref": str(c.get("source_ref") or "")[:300],
                "data_origin": str(c.get("data_origin") or "")[:80],
                "collected_at": str(c.get("collected_at") or "")[:40],
            })
        for ref in [str(x)[:160] for x in (selection_res.citations or []) if isinstance(x, str) and x]:
            if ref not in detail_citations:
                detail_citations.append(ref)
        for ref in [str(x)[:160] for x in (overview_res.citations or []) if isinstance(x, str) and x]:
            if ref not in detail_citations:
                detail_citations.append(ref)
        detail_payload = {
            "scene": "PRODUCT_SELECTION",
            "warehouse_id": request.warehouse_id,
            "market_snapshot_id": market_snapshot_id,
            "market_as_of": str(market_snapshot.get("as_of") or ""),
            "window_days": int(selection.get("window_days") or 30),
            "policy_version": policy_version,
            "candidates": detail_candidates,
            "citations": detail_citations[:100],
        }
        if state["mode"] == "live":
            self._persist_artifact(state, "ANALYSIS_DETAIL", "replenishment", detail_payload, now)
        ev_items = [{
            "type": "METRIC", "source_id": c, "source_version": policy_version or "v1",
            "citation": c, "summary": "选品评估只读引用", "payload": {},
        } for c in evidence_refs]
        ev_map = self._persist_evidence_refs(state, "NODE", node_id, ev_items, now)
        with state.setdefault("state_lock", threading.RLock()):
            state["citation_to_evidence"].update(ev_map)
        recommendation_counts: dict[str, int] = {}
        for candidate in detail_candidates:
            rec_label = str(candidate.get("recommendation") or "")
            recommendation_counts[rec_label] = recommendation_counts.get(rec_label, 0) + 1
        insight_candidates = [{
            "offer_id": c["offer_id"],
            "matched_sku_id": c["matched_sku_id"],
            "title": c["title"][:120],
            "category": c["category"][:60],
            "platform_label": c["platform_label"][:60],
            "competitor_name": c["competitor_name"][:60],
            "price_cents": c["price_cents"],
            "currency": c["currency"],
            "rating": c["rating"],
            "review_count": c["review_count"],
            "recommendation": c["recommendation"],
            "score_total": c["score_total"],
            "score_breakdown": dict(c["score_breakdown"]),
            "missing_dimensions": list(c["missing_dimensions"]),
            "margin_rate_bps": c["margin_rate_bps"],
            "data_gaps": list(c["data_gaps"])[:5],
            "reasons": list(c["reasons"])[:5],
            "citations": list(c["citations"])[:10],
        } for c in detail_candidates]
        selection_summary = (
            f"{request.warehouse_id} 选品评估共 {len(detail_candidates)} 个候选，"
            + "，".join(f"{label} {count} 个" for label, count in sorted(recommendation_counts.items()))
            + f"；评估窗口 {detail_payload['window_days']} 天，策略版本 {policy_version}。"
        )
        self._run_domain_insight(
            state, role_code="A03", domain="product_selection", scene=request.scene,
            base_summary=selection_summary,
            rule_result={
                "action": "product_selection",
                "policy_version": policy_version,
                "window_days": detail_payload["window_days"],
                "candidate_count": len(detail_candidates),
                "recommendation_counts": recommendation_counts,
            },
            citations=list(dict.fromkeys([*detail_citations, *[str(c) for c in evidence_refs]])),
            analysis_detail={
                "scene": "PRODUCT_SELECTION",
                "policy_version": policy_version,
                "candidates": insight_candidates,
                "citations": detail_citations[:20],
            },
            proposal_artifact_id=rec["artifact_id"],
        )
        self._finish_node(node_id, result_digest=rec["digest"])
        self._log_message(
            state, "replenishment", "synthesis", "proposal_ready",
            {
                "artifact_id": rec["artifact_id"], "calc_id": proposal["calc_id"],
                "candidate_count": len(candidates),
                "market_snapshot_id": market_snapshot_id,
                "policy_version": policy_version,
            }, now,
        )
        return rec

    def _run_product_selection_synthesis(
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
        selection = (proposal.get("params") or {}).get("selection") or {}
        candidates = list(selection.get("candidates") or [])
        market_snapshot_id = str(selection.get("market_snapshot_id") or "")
        market_as_of = str(selection.get("market_as_of") or "")
        window_days = int(selection.get("window_days") or 30)
        policy_version = str(proposal.get("policy_version") or "")
        weights = dict(selection.get("weights") or {})
        plan_citations = [str(c) for c in (proposal.get("evidence_refs") or [])]
        fallback_citation = (
            next((c for c in plan_citations if c.startswith("market_snapshot:")), "")
            or next(iter(plan_citations), "")
            or next(
                (str(it["citation"]) for it in (bundle.get("items") or []) if it.get("citation")),
                f"snapshot:{snapshot['snapshot_id']}:supply",
            )
        )
        findings: list[dict[str, Any]] = []
        for c in candidates:
            specific = f"market:{market_snapshot_id}:{c['offer_id']}"
            citation = specific if specific in plan_citations else fallback_citation
            findings.append({
                "offer_id": c["offer_id"],
                "matched_sku_id": c["matched_sku_id"],
                "recommendation": c["recommendation"],
                "score_total": c["score_total"],
                "citation": citation,
            })
        citations: list[str] = []
        for citation in (
            [f["citation"] for f in findings]
            + [str(it["citation"]) for it in (bundle.get("items") or []) if it.get("citation")]
            + plan_citations
        ):
            if citation and citation not in citations:
                citations.append(citation)
        counts = {r: 0 for r in ("PRIORITIZE", "TEST", "WATCH", "AVOID", "INCOMPLETE")}
        for c in candidates:
            rec_key = str(c.get("recommendation") or "")
            counts[rec_key] = counts.get(rec_key, 0) + 1
        low_data_count = sum(
            1 for c in candidates
            if c.get("score_total") is None or bool(c.get("missing_dimensions"))
        )
        counts_text = "、".join(f"{k} {v}" for k, v in counts.items() if v > 0) or "无"
        facts: list[str] = [
            f"演示市场快照 {market_snapshot_id}（截至 {market_as_of}，合成演示非真实抓取）。",
            f"统计窗口 {window_days} 天，策略 {policy_version}，权重 {weights}；"
            f"候选 {len(candidates)} 个，档位分布：{counts_text}；低数据候选 {low_data_count} 个。",
        ]
        for c in candidates:
            score_text = "—" if c.get("score_total") is None else str(c["score_total"])
            missing = ",".join(c.get("missing_dimensions") or []) or "无"
            facts.append(
                f"候选 {c['offer_id']}：匹配 {c.get('matched_sku_id') or '未匹配'}，"
                f"档位 {c['recommendation']}，总分 {score_text}，缺失维度 {missing}。"
            )
        facts.append(f"证据包共 {len(bundle.get('items') or [])} 条可核验证据（快照/知识/SQL/演示市场）。")
        if candidates:
            base_summary = (
                f"{request.warehouse_id} 选品评估（演示市场快照 {market_snapshot_id}）："
                f"候选 {len(candidates)} 个（{counts_text}），低数据候选 {low_data_count} 个；"
                "仅提供选品辅助排序，不自动改价/上架/补货/审批/执行。"
            )
        else:
            base_summary = (
                f"{request.warehouse_id} 选品评估（演示市场快照 {market_snapshot_id}）："
                "当前演示市场快照无候选，不生成评分；不自动改价/上架/补货/审批/执行。"
            )
        hypotheses = [
            "若演示市场快照与销售窗口数据保持不变，本次辅助排序在当前策略版本下成立；"
            "不代表真实销量、利润保证或竞品实际经营数据。",
        ]
        limitations = [
            "演示合成市场快照，非真实抓取，不能用于真实市场研判或对外承诺。",
            "毛利为商品成本估算（未含平台费/广告/物流），不等同贡献毛利；毛利缺失或维度缺失时按规则置 INCOMPLETE 或按可用权重归一化，不填补分数。",
            "只做选品辅助排序与建议，不自动改价、上架、下架、补货、审批或执行。",
        ]
        revision_notes = [str(n.get("message") or n.get("code")) for n in notes]
        if revision:
            base_summary = f"{base_summary}（修订 {revision}：已处理审校意见）"
            limitations.append("已根据 A08 审校意见完成修订并重新校验证据引用。")
        title = f"{request.warehouse_id} 选品评估报告（演示市场快照）"
        model_context = {
            "analysis_id": analysis_id, "revision": revision,
            "base_summary": base_summary, "warehouse_id": request.warehouse_id,
            "scene": request.scene, "market_snapshot_id": market_snapshot_id,
            "candidate_count": len(candidates), "citations": citations[:20],
        }
        detail = self._latest_detail(state, "PRODUCT_SELECTION")
        detail_candidates = list((detail or {}).get("candidates") or [])
        if detail_candidates:
            rule_candidates = [{
                "offer_id": c["offer_id"],
                "matched_sku_id": c.get("matched_sku_id"),
                "recommendation": c["recommendation"],
                "title": c.get("title") or "",
                "category": c.get("category") or "",
                "platform_label": c.get("platform_label") or "",
                "competitor_name": c.get("competitor_name") or "",
                "price_cents": c.get("price_cents"),
                "currency": c.get("currency") or "",
                "rating": c.get("rating"),
                "review_count": c.get("review_count"),
                "score_total": c.get("score_total"),
                "score_breakdown": c.get("score_breakdown") or {},
                "missing_dimensions": list(c.get("missing_dimensions") or []),
                "margin_rate_bps": c.get("margin_rate_bps"),
                "data_gaps": list(c.get("data_gaps") or []),
                "reasons": list(c.get("reasons") or []),
                "citations": list(c.get("citations") or []),
                "source_ref": c.get("source_ref") or "",
                "data_origin": c.get("data_origin") or "",
                "collected_at": c.get("collected_at") or "",
            } for c in detail_candidates]
        else:
            rule_candidates = [{
                "offer_id": c["offer_id"],
                "matched_sku_id": c.get("matched_sku_id"),
                "recommendation": c["recommendation"],
                "score_total": c.get("score_total"),
                "score_breakdown": c.get("score_breakdown") or {},
                "missing_dimensions": list(c.get("missing_dimensions") or []),
            } for c in candidates]
        rule_context = {
            "scene": "PRODUCT_SELECTION",
            "candidates": [{
                "offer_id": c["offer_id"],
                "matched_sku_id": c.get("matched_sku_id"),
                "recommendation": c["recommendation"],
            } for c in rule_candidates],
        }
        allowed_citations = set(citations)
        if detail:
            allowed_citations.update(str(c) for c in detail.get("citations") or [])
        for c in rule_candidates:
            allowed_citations.update(str(x) for x in (c.get("citations") or []))
        allowed_citations = {c for c in allowed_citations if c}
        live_extra = {
            "policy_version": policy_version,
            "market_as_of": market_as_of,
            "window_days": window_days,
            "weights": weights,
            "revision_notes": revision_notes,
            "review_issues": [
                {"code": str(n.get("code") or "REVIEW_ISSUE"), "message": str(n.get("message") or "")[:300]}
                for n in (notes or [])[:8]
            ],
            "rule_candidates": rule_candidates[:50],
            "citations": sorted(allowed_citations)[:60],
        }
        grounding_sources = {"selection": selection}
        if detail:
            grounding_sources["ANALYSIS_DETAIL"] = detail
        if state["mode"] == "live":
            insights = self._synthesis_domain_insights(state, request.scene)
            if insights:
                live_extra["domain_insights"] = insights
                grounding_sources["domain_insights"] = insights
        summary, interpretation = self._run_synthesis_model(
            state,
            scene=request.scene,
            base_summary=base_summary,
            model_context=model_context,
            live_extra=live_extra,
            grounding_sources=grounding_sources,
            allowed_citations=allowed_citations,
            rule_context=rule_context,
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
                "market_snapshot_id": market_snapshot_id,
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
