# -*- coding: utf-8 -*-
"""竞品差异场景 mixin（从 engine.py 机械拆出，行为不变）。"""
from __future__ import annotations

import threading
from typing import Any
from app.domain.errors import AppError, ErrorCode
from app.infrastructure.util import canonical_json, make_id, now_db, sha256_hex
from app.agents.engine.display import _competitor_row_display


class CompetitorMixin:
    def _run_competitor_diff(self, state: dict[str, Any], node_id: str) -> dict[str, Any]:
        """A03 read-only competitor diff brief: operations overview + demo competitor snapshot."""
        request = state["request"]
        analysis_id = state["analysis_id"]
        now = now_db()
        self._start_node(analysis_id, node_id, now)
        self._log_message(
            state, "coordinator", "replenishment", "task_started",
            {"role": "replenishment", "scene": "COMPETITOR_DIFF"}, now,
        )
        tools = self._tools()
        ctx = self._tool_ctx(state, "A03")
        args = {"warehouse_id": request.warehouse_id, "window_days": 30}
        overview_res = tools.invoke(ctx, "operations_overview", args)
        diff_res = tools.invoke(ctx, "competitor_diff", args)
        overview = overview_res.result
        diff = diff_res.result
        freshness = diff.get("data_freshness") or {}
        supply_version = int(overview.get("snapshot_version") or 0)
        supply_hash = str(overview.get("snapshot_hash") or "")
        diff_version = int(freshness.get("supply_snapshot_version") or 0)
        diff_hash = str(freshness.get("supply_snapshot_hash") or "")
        if supply_version <= 0 or supply_version != diff_version or not supply_hash or supply_hash != diff_hash:
            raise AppError(
                ErrorCode.SNAPSHOT_MISMATCH,
                "operations_overview 与 competitor_diff 供应快照版本/哈希不一致",
            )
        market_snapshot = dict(diff.get("snapshot") or {})
        market_snapshot_id = str(market_snapshot.get("snapshot_id") or "")
        if not market_snapshot_id:
            raise AppError(ErrorCode.DATA_INCOMPLETE, "competitor_diff 缺少市场快照标识")
        policy_version = str(diff.get("policy_version") or "")
        rows: list[dict[str, Any]] = []
        for row in diff.get("rows") or []:
            price_cmp = row.get("price_comparison") or {}
            rows.append({
                "sku_id": str(row.get("sku_id") or ""),
                "positioning": str(row.get("positioning") or "UNKNOWN"),
                "price_gap_vs_lowest_bps": (
                    None if price_cmp.get("own_vs_lowest_bps") is None
                    else int(price_cmp["own_vs_lowest_bps"])
                ),
                "suggestion_codes": [str(s.get("code") or "") for s in (row.get("suggestions") or [])],
                "pending_match_count": int(row.get("pending_offer_count") or 0),
            })
        summary = dict(diff.get("summary") or {})
        disclaimer = (
            "演示合成市场快照与自有卖点档案（非真实抓取）；低置信度匹配需人工确认；"
            "只做竞品差异对比与调整建议，不自动改价、上架、下架、补货、审批或执行。"
        )
        competitor_block = {
            "snapshot_id": f"SUPPLY-v{supply_version}",
            "market_snapshot_id": market_snapshot_id,
            "market_as_of": str(market_snapshot.get("as_of") or ""),
            "window_days": int(diff.get("window_days") or 30),
            "policy_version": policy_version,
            "match_confidence_threshold": float(diff.get("match_confidence_threshold") or 0.75),
            "high_priority_suggestion_count": int(summary.get("high_priority_suggestion_count") or 0),
            "rows": rows,
            "pending_match_count": int(summary.get("pending_match_offer_count") or 0),
            "unmatched_offer_count": int(summary.get("unmatched_offer_count") or 0),
            "disclaimer": disclaimer,
        }
        params = {"competitor": competitor_block}
        payload_hash = sha256_hex(canonical_json({
            "action": "competitor_diff", "warehouse_id": request.warehouse_id, "params": params,
        }))
        evidence_refs = list(dict.fromkeys(
            [str(c) for c in overview_res.citations] + [str(c) for c in diff_res.citations]
        ))
        proposal = {
            "action": "competitor_diff",
            "domain": "competitor_diff",
            "target": {"warehouse_id": request.warehouse_id, "sku_ids": sorted(r["sku_id"] for r in rows)},
            "params": params,
            "calc_id": f"CALC-M23-{payload_hash[:12]}",
            "policy_version": policy_version,
            "snapshot_version": supply_version,
            "snapshot_hash": supply_hash,
            "expected_payload_hash": payload_hash,
            "evidence_refs": evidence_refs,
        }
        rec = self._persist_artifact(state, "PROPOSAL_BRIEF", "replenishment", proposal, now)
        detail_rows: list[dict[str, Any]] = []
        detail_citations: list[str] = []
        default_refs = [
            c for c in (str(x)[:160] for x in evidence_refs if isinstance(x, str) and x)
            if c.startswith(("market_snapshot:", "own_profile:"))
        ][:2]
        if not default_refs:
            default_refs = [str(x)[:160] for x in evidence_refs if isinstance(x, str) and x][:2]
        if not default_refs:
            default_refs = [f"market_snapshot:{market_snapshot_id}:as_of"[:160]]
        for row in diff.get("rows") or []:
            price_cmp = row.get("price_comparison") or {}
            review_cmp = row.get("review_comparison") or {}
            selling_cmp = row.get("selling_point_comparison") or {}
            suggestions: list[dict[str, Any]] = []
            for s in row.get("suggestions") or []:
                refs = [str(c)[:160] for c in (s.get("evidence_refs") or []) if isinstance(c, str) and c]
                if not refs:
                    refs = list(default_refs)
                for ref in refs:
                    if ref not in detail_citations:
                        detail_citations.append(ref)
                suggestions.append({
                    "code": str(s.get("code") or ""),
                    "priority": str(s.get("priority") or ""),
                    "title": str(s.get("title") or "")[:200],
                    "detail": str(s.get("detail") or "")[:500],
                    "requires_manual_confirmation": bool(s.get("requires_manual_confirmation")),
                    "evidence_refs": refs[:12],
                    "related_offer_ids": [str(o)[:48] for o in (s.get("related_offer_ids") or [])][:12],
                })
            row_citations = [str(c)[:160] for c in (row.get("citations") or []) if isinstance(c, str) and c]
            if not row_citations:
                row_citations = list(default_refs)
            for ref in row_citations:
                if ref not in detail_citations:
                    detail_citations.append(ref)
            common_points = [str(p)[:160] for p in (selling_cmp.get("common_points") or [])][:20]
            unique_to_own = [str(p)[:160] for p in (selling_cmp.get("unique_to_own") or [])][:20]
            own_points = list((selling_cmp.get("own_selling_points") or []))
            if not own_points:
                own_points = list(dict.fromkeys(unique_to_own + common_points))
            detail_rows.append({
                "sku_id": str(row.get("sku_id") or ""),
                "product_title": str(row.get("product_title") or "")[:300],
                "category": str(row.get("category") or "")[:100],
                "own_reference_price_cents": (
                    None if row.get("own_reference_price_cents") is None
                    else int(row["own_reference_price_cents"])
                ),
                "own_reference_price_basis": (
                    None if row.get("own_reference_price_basis") is None
                    else str(row.get("own_reference_price_basis"))[:80]
                ),
                "own_margin_rate_bps": (
                    None if row.get("own_margin_rate_bps") is None
                    else int(row["own_margin_rate_bps"])
                ),
                "positioning": str(row.get("positioning") or "UNKNOWN"),
                "confirmed_offer_count": int(row.get("confirmed_offer_count") or 0),
                "pending_offer_count": int(row.get("pending_offer_count") or 0),
                "confirmed_offer_ids": [str(o)[:48] for o in (row.get("confirmed_offer_ids") or [])][:20],
                "pending_offer_ids": [str(o)[:48] for o in (row.get("pending_offer_ids") or [])][:20],
                "price_comparison": {
                    "status": str(price_cmp.get("status") or ""),
                    "lowest_price_cents": price_cmp.get("lowest_price_cents"),
                    "lowest_price_offer_id": price_cmp.get("lowest_price_offer_id"),
                    "median_price_cents": price_cmp.get("median_price_cents"),
                    "highest_price_cents": price_cmp.get("highest_price_cents"),
                    "own_vs_lowest_bps": price_cmp.get("own_vs_lowest_bps"),
                    "own_vs_median_bps": price_cmp.get("own_vs_median_bps"),
                    "positioning": price_cmp.get("positioning"),
                },
                "review_comparison": {
                    "status": str(review_cmp.get("status") or ""),
                    "max_rating": review_cmp.get("max_rating"),
                    "max_review_count": review_cmp.get("max_review_count"),
                    "total_review_count": review_cmp.get("total_review_count"),
                    "own_rating_available": bool(review_cmp.get("own_rating_available")),
                },
                "selling_point_comparison": {
                    "status": str(selling_cmp.get("status") or ""),
                    "own_selling_points": [str(p)[:160] for p in own_points][:20],
                    "offers_with_points_count": (
                        int(selling_cmp.get("offers_with_points_count") or 0)
                        if selling_cmp.get("offers_with_points_count") is not None
                        else (int(row.get("confirmed_offer_count") or 0) if selling_cmp.get("status") == "OK" else 0)
                    ),
                    "common_points": common_points,
                    "unique_to_own": unique_to_own,
                    "competitor_exclusive_points": [
                        str(p)[:160] for p in (selling_cmp.get("competitor_exclusive_points") or [])
                    ][:20],
                },
                "suggestions": suggestions,
                "data_gaps": [str(g)[:600] for g in (row.get("data_gaps") or [])][:20],
                "citations": row_citations[:40],
            })
        queue_items = []
        for q in diff.get("manual_confirmation_queue") or []:
            queue_items.append({
                "offer_id": str(q.get("offer_id") or "")[:48],
                "title": str(q.get("title") or "")[:300],
                "competitor_name": str(q.get("competitor_name") or "")[:120],
                "platform_label": str(q.get("platform_label") or "")[:80],
                "matched_sku_id": None if q.get("matched_sku_id") is None else str(q.get("matched_sku_id"))[:48],
                "match_confidence": q.get("match_confidence"),
                "threshold": q.get("threshold"),
                "price_cents": q.get("price_cents"),
                "currency": str(q.get("currency") or "")[:8],
                "reason_code": str(q.get("reason_code") or "")[:80],
                "confirmation_required": bool(q.get("confirmation_required")),
            })
        unmatched_items = []
        for u in diff.get("unmatched_offers") or []:
            unmatched_items.append({
                "offer_id": str(u.get("offer_id") or "")[:48],
                "title": str(u.get("title") or "")[:300],
                "competitor_name": str(u.get("competitor_name") or "")[:120],
                "matched_sku_id": None if u.get("matched_sku_id") is None else str(u.get("matched_sku_id"))[:48],
                "price_cents": u.get("price_cents"),
                "reason": str(u.get("reason") or "")[:120],
            })
        for c in [str(x)[:160] for x in (diff_res.citations or []) if isinstance(x, str) and x]:
            if c not in detail_citations:
                detail_citations.append(c)
        for c in [str(x)[:160] for x in (overview_res.citations or []) if isinstance(x, str) and x]:
            if c not in detail_citations:
                detail_citations.append(c)
        detail_payload = {
            "scene": "COMPETITOR_DIFF",
            "warehouse_id": request.warehouse_id,
            "market_snapshot_id": market_snapshot_id,
            "market_as_of": str(market_snapshot.get("as_of") or ""),
            "window_days": int(diff.get("window_days") or 30),
            "policy_version": policy_version,
            "match_confidence_threshold": float(diff.get("match_confidence_threshold") or 0.75),
            "high_priority_suggestion_count": int(summary.get("high_priority_suggestion_count") or 0),
            "pending_match_count": int(summary.get("pending_match_offer_count") or 0),
            "unmatched_offer_count": int(summary.get("unmatched_offer_count") or 0),
            "rows": detail_rows,
            "manual_confirmation_queue": queue_items,
            "unmatched_offers": unmatched_items,
            "citations": detail_citations[:200],
        }
        if state["mode"] == "live":
            self._persist_artifact(state, "ANALYSIS_DETAIL", "replenishment", detail_payload, now)
        ev_items = [{
            "type": "METRIC", "source_id": c, "source_version": policy_version or "v1",
            "citation": c, "summary": "竞品差异只读引用", "payload": {},
        } for c in evidence_refs]
        ev_map = self._persist_evidence_refs(state, "NODE", node_id, ev_items, now)
        with state.setdefault("state_lock", threading.RLock()):
            state["citation_to_evidence"].update(ev_map)
        insight_rows = [{
            "sku_id": row["sku_id"],
            "product_title": row["product_title"][:120],
            "category": row["category"],
            "positioning": row["positioning"],
            "own_reference_price_cents": row["own_reference_price_cents"],
            "own_margin_rate_bps": row["own_margin_rate_bps"],
            "confirmed_offer_count": row["confirmed_offer_count"],
            "pending_offer_count": row["pending_offer_count"],
            "pending_offer_ids": list(row["pending_offer_ids"])[:10],
            "price_comparison": dict(row["price_comparison"]),
            "review_comparison": dict(row["review_comparison"]),
            "selling_point_comparison": dict(row["selling_point_comparison"]),
            "suggestions": [
                {
                    "code": s["code"], "priority": s["priority"], "title": s["title"][:120],
                    "detail": s["detail"][:200], "requires_manual_confirmation": s["requires_manual_confirmation"],
                    "evidence_refs": list(s["evidence_refs"])[:5],
                }
                for s in row["suggestions"]
            ],
            "data_gaps": list(row["data_gaps"])[:5],
        } for row in detail_rows]
        competitor_summary = (
            f"{request.warehouse_id} 竞品差异分析覆盖 {len(detail_rows)} 个 SKU，"
            f"高优先级建议 {detail_payload['high_priority_suggestion_count']} 条，"
            f"待人工确认匹配 {detail_payload['pending_match_count']} 项，"
            f"未匹配 offer {detail_payload['unmatched_offer_count']} 个。"
        )
        self._run_domain_insight(
            state, role_code="A03", domain="competitor_diff", scene=request.scene,
            base_summary=competitor_summary,
            rule_result={
                "action": "competitor_diff",
                "policy_version": policy_version,
                "market_snapshot_id": market_snapshot_id,
                "high_priority_suggestion_count": detail_payload["high_priority_suggestion_count"],
                "pending_match_count": detail_payload["pending_match_count"],
                "unmatched_offer_count": detail_payload["unmatched_offer_count"],
                "rows": insight_rows,
            },
            citations=list(dict.fromkeys([*detail_citations, *[str(c) for c in evidence_refs]])),
            analysis_detail={
                "scene": "COMPETITOR_DIFF",
                "policy_version": policy_version,
                "rows": insight_rows,
                "citations": detail_citations[:20],
            },
            proposal_artifact_id=rec["artifact_id"],
        )
        self._finish_node(node_id, result_digest=rec["digest"])
        self._log_message(
            state, "replenishment", "synthesis", "proposal_ready",
            {
                "artifact_id": rec["artifact_id"], "calc_id": proposal["calc_id"],
                "row_count": len(rows), "market_snapshot_id": market_snapshot_id,
                "pending_match_count": competitor_block["pending_match_count"],
                "policy_version": policy_version,
            }, now,
        )
        return rec

    def _run_competitor_diff_synthesis(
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
        competitor = (proposal.get("params") or {}).get("competitor") or {}
        rows = list(competitor.get("rows") or [])
        market_snapshot_id = str(competitor.get("market_snapshot_id") or "")
        market_as_of = str(competitor.get("market_as_of") or "")
        window_days = int(competitor.get("window_days") or 30)
        policy_version = str(proposal.get("policy_version") or "")
        threshold = float(competitor.get("match_confidence_threshold") or 0.75)
        pending_match_count = int(competitor.get("pending_match_count") or 0)
        unmatched_offer_count = int(competitor.get("unmatched_offer_count") or 0)
        high_priority_suggestion_count = int(competitor.get("high_priority_suggestion_count") or 0)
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
        for row in rows:
            findings.append({
                "sku_id": row["sku_id"],
                "positioning": row["positioning"],
                "suggestion_codes": list(row.get("suggestion_codes") or []),
                "citation": fallback_citation,
            })
        citations: list[str] = []
        for citation in (
            [f["citation"] for f in findings]
            + [str(it["citation"]) for it in (bundle.get("items") or []) if it.get("citation")]
            + plan_citations
        ):
            if citation and citation not in citations:
                citations.append(citation)
        suggestion_total = sum(len(r.get("suggestion_codes") or []) for r in rows)
        facts: list[str] = [
            f"演示市场快照 {market_snapshot_id}（截至 {market_as_of}，合成演示非真实抓取）；"
            f"自动匹配阈值 {threshold:.2f}。",
            f"统计窗口 {window_days} 天，策略 {policy_version}；对比 SKU {len(rows)} 个，"
            f"建议 {suggestion_total} 条（高优先级 {high_priority_suggestion_count} 条），"
            f"低置信度待人工确认 {pending_match_count} 条，未匹配 offer {unmatched_offer_count} 条。",
        ]
        for r in rows:
            codes = "、".join(r.get("suggestion_codes") or []) or "无"
            gap = r.get("price_gap_vs_lowest_bps")
            gap_text = "缺失" if gap is None else f"{gap} bps"
            facts.append((
                f"SKU {r['sku_id']}：价格定位 {r['positioning']}，相对竞品最低价 {gap_text}，"
                f"待确认匹配 {int(r.get('pending_match_count') or 0)} 条，建议 {codes}。"
            )[:400])
        facts.append(f"证据包共 {len(bundle.get('items') or [])} 条可核验证据（供应快照、演示市场快照）。")
        base_summary = (
            f"{request.warehouse_id} 竞品差异与调整建议（演示市场快照 {market_snapshot_id}）："
            f"对比 SKU {len(rows)} 个、建议 {suggestion_total} 条（高优先级 {high_priority_suggestion_count} 条）、"
            f"低置信度匹配待人工确认 {pending_match_count} 条、未匹配 offer {unmatched_offer_count} 条；"
            "仅提供只读建议，不自动改价/上架/补货/审批/执行。"
        )[:1200]
        hypotheses = [
            "若演示市场快照、自有卖点档案与销售窗口数据保持不变，本次差异判断在当前策略版本下成立；"
            "低置信度匹配经人工确认后可能改变对比结论，且不代表真实竞品内部数据或利润保证。",
        ]
        limitations = [
            "演示合成市场快照与自有卖点档案，非真实抓取，不能用于真实市场研判或对外承诺。",
            "低置信度匹配需人工确认后可能改变结论；所有建议均需人工确认后由业务决定是否调整。",
            "毛利为商品成本估算（未含平台费/广告/物流），不等同贡献毛利。",
            "只做竞品差异对比与调整建议，不自动改价、上架、下架、补货、审批或执行。",
        ]
        revision_notes = [str(n.get("message") or n.get("code")) for n in notes]
        if revision:
            base_summary = f"{base_summary}（修订 {revision}：已处理审校意见）"[:1200]
            limitations.append("已根据 A08 审校意见完成修订并重新校验证据引用。")
        title = f"{request.warehouse_id} 竞品差异与调整建议报告（演示市场快照）"
        model_context = {
            "analysis_id": analysis_id, "revision": revision,
            "base_summary": base_summary, "warehouse_id": request.warehouse_id,
            "scene": request.scene, "market_snapshot_id": market_snapshot_id,
            "row_count": len(rows), "pending_match_count": pending_match_count,
            "citations": citations[:20],
        }
        detail = self._latest_detail(state, "COMPETITOR_DIFF")
        detail_rows = list((detail or {}).get("rows") or [])
        if detail_rows:
            rule_context = {
                "scene": "COMPETITOR_DIFF",
                "rows": [{
                    "sku_id": r["sku_id"],
                    "positioning": r.get("positioning"),
                    "pending_offer_count": int(r.get("pending_offer_count") or 0),
                    "suggestions": [{
                        "code": s.get("code"),
                        "priority": s.get("priority"),
                    } for s in (r.get("suggestions") or [])],
                } for r in detail_rows],
            }
            prompt_rows = [{
                **_competitor_row_display(r),
                "sku_id": r["sku_id"],
                "product_title": r.get("product_title") or "",
                "category": r.get("category") or "",
                "own_reference_price_cents": r.get("own_reference_price_cents"),
                "own_reference_price_basis": r.get("own_reference_price_basis"),
                "own_margin_rate_bps": r.get("own_margin_rate_bps"),
                "positioning": r.get("positioning"),
                "confirmed_offer_count": r.get("confirmed_offer_count"),
                "pending_offer_count": r.get("pending_offer_count"),
                "confirmed_offer_ids": list(r.get("confirmed_offer_ids") or []),
                "pending_offer_ids": list(r.get("pending_offer_ids") or []),
                "price_comparison": dict(r.get("price_comparison") or {}),
                "review_comparison": dict(r.get("review_comparison") or {}),
                "selling_point_comparison": dict(r.get("selling_point_comparison") or {}),
                "suggestions": [{
                    "code": s.get("code"),
                    "priority": s.get("priority"),
                    "title": s.get("title"),
                    "detail": s.get("detail"),
                    "requires_manual_confirmation": s.get("requires_manual_confirmation"),
                    "evidence_refs": list(s.get("evidence_refs") or []),
                    "related_offer_ids": list(s.get("related_offer_ids") or []),
                } for s in (r.get("suggestions") or [])],
                "data_gaps": list(r.get("data_gaps") or []),
                "citations": list(r.get("citations") or []),
            } for r in detail_rows][:50]
        else:
            rule_context = {
                "scene": "COMPETITOR_DIFF",
                "rows": [{
                    "sku_id": r["sku_id"],
                    "positioning": r.get("positioning"),
                    "pending_offer_count": int(r.get("pending_match_count") or 0),
                    "suggestions": [{"code": c, "priority": "MEDIUM"} for c in (r.get("suggestion_codes") or [])],
                } for r in rows],
            }
            prompt_rows = []
        allowed_citations = set(citations)
        if detail:
            allowed_citations.update(str(c) for c in detail.get("citations") or [])
        for r in detail_rows:
            allowed_citations.update(str(c) for c in (r.get("citations") or []))
            for s in r.get("suggestions") or []:
                allowed_citations.update(str(c) for c in (s.get("evidence_refs") or []))
        allowed_citations = {c for c in allowed_citations if c}
        live_extra = {
            "policy_version": policy_version,
            "market_as_of": market_as_of,
            "window_days": window_days,
            "match_confidence_threshold": threshold,
            "row_count": len(rows),
            "pending_match_count": pending_match_count,
            "unmatched_offer_count": unmatched_offer_count,
            "high_priority_suggestion_count": high_priority_suggestion_count,
            "revision_notes": revision_notes,
            "review_issues": [
                {"code": str(n.get("code") or "REVIEW_ISSUE"), "message": str(n.get("message") or "")[:300]}
                for n in (notes or [])[:8]
            ],
            "rule_rows": prompt_rows,
            "manual_confirmation_queue": list((detail or {}).get("manual_confirmation_queue") or [])[:30],
            "unmatched_offers": list((detail or {}).get("unmatched_offers") or [])[:30],
            "citations": sorted(allowed_citations)[:60],
        }
        grounding_sources = {"competitor": competitor}
        if detail:
            grounding_sources["ANALYSIS_DETAIL"] = detail
        if prompt_rows:
            grounding_sources["rule_rows"] = prompt_rows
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
