# -*- coding: utf-8 -*-
"""A02 证据收集阶段 mixin（从 engine.py 机械拆出，行为不变）。"""
from __future__ import annotations

from typing import Any
from app.infrastructure.util import canonical_json, make_id, now_db, sha256_hex


class EvidenceMixin:
    def _run_evidence(self, state: dict[str, Any], node_id: str, *,
                      knowledge_query_override: str | None = None,
                      query_plan_override: dict[str, Any] | None = None) -> dict[str, Any]:
        request = state["request"]
        snapshot = state["snapshot"]
        analysis_id = state["analysis_id"]
        now = now_db()
        self._start_node(analysis_id, node_id, now)
        self._log_message(
            state, "coordinator", "evidence", "task_started",
            {"role": "evidence", "scene": request.scene}, now,
        )
        tools = self._tools()
        ctx = self._tool_ctx(state, "A02")
        items: list[dict[str, Any]] = []
        gaps: list[str] = []
        snap_args: dict[str, Any] = {"warehouse_id": request.warehouse_id}
        if request.sku_ids:
            snap_args["sku_ids"] = list(request.sku_ids)
        snap_res = tools.invoke(ctx, "get_supply_snapshot", snap_args)
        snap_result = snap_res.result
        items.append({
            "type": "METRIC",
            "source_id": f"snapshot:{snapshot['snapshot_id']}",
            "source_version": f"v{snapshot['version']}",
            "citation": f"snapshot:{snapshot['snapshot_id']}:supply",
            "summary": f"{request.warehouse_id} 快照 v{snap_result.get('snapshot_version', snapshot['version'])} 读取成功",
            "payload": {
                "snapshot_version": snap_result.get("snapshot_version"),
                "snapshot_hash": snap_result.get("snapshot_hash"),
                "item_count": len(snap_result.get("items") or []),
                "policy_version": snap_result.get("policy_version"),
                "tool_citations": list(snap_res.citations),
            },
        })
        knowledge_query = (
            knowledge_query_override
            or request.knowledge_query
            or (request.question if request.scene == "GRAPH"
                else f"补货策略 安全库存 提前期 预算 {request.warehouse_id}")
        )
        kb_enabled = (
            request.scene != "COMPETITOR_DIFF"
            or bool(knowledge_query_override or request.knowledge_query)
        )
        query_plan: dict[str, Any] | None = None
        knowledge_queries: list[str] = [str(knowledge_query)]
        if kb_enabled:
            if query_plan_override is not None:
                plan = query_plan_override
                queries = self._clean_queries(plan.get("queries"))
                subquestions = self._clean_subquestions(plan.get("subquestions"))
                planned_tools = self._clean_tools(plan.get("tools"))
                if queries is not None and subquestions is not None and planned_tools is not None:
                    query_plan = {
                        "stage": "replan" if plan.get("stage") != "initial" else "initial",
                        "source": str(plan.get("source") or "replan_rule_fallback"),
                        "subquestions": subquestions,
                        "queries": queries,
                        "tools": planned_tools,
                    }
                    knowledge_queries = queries
            elif state["mode"] == "live" and knowledge_query_override is None:
                query_plan = self._plan_evidence_queries(state, request, str(knowledge_query))
                knowledge_queries = list(query_plan["queries"])
            hits: list[dict[str, Any]] = []
            seen_hits: set[str] = set()
            for planned_query in knowledge_queries[:3]:
                kb_res = tools.invoke(
                    ctx, "agentic_retrieve",
                    {"query": planned_query, "max_rounds": 2, "top_k": 3},
                )
                for hit in kb_res.result.get("hits") or []:
                    hit_key = str(hit.get("chunk_id") or hit.get("citation") or hit.get("text"))
                    if hit_key in seen_hits:
                        continue
                    seen_hits.add(hit_key)
                    hits.append(hit)
            if not hits and request.scene != "GRAPH":
                gaps.append("KNOWLEDGE_NO_HIT")
            for hit in hits[:3]:
                items.append({
                    "type": "KNOWLEDGE",
                    "source_id": str(hit["chunk_id"]),
                    "source_version": f"v{hit['version']}",
                    "citation": str(hit["citation"]),
                    "summary": str(hit["text"])[:200],
                    "payload": {"doc_id": hit["doc_id"], "version": int(hit["version"]), "score": hit.get("score")},
                })
        if request.scene != "COMPETITOR_DIFF":
            sql_res = tools.invoke(ctx, "nl2sql", {"question": "查询 inventory_available_total"})
            sql_data = sql_res.result
            rows = sql_data.get("rows") or []
            sql_citation = (sql_res.citations or ("sql:lineage:inventory_available_total",))[0]
            if not rows:
                gaps.append("METRIC_NO_ROWS")
            items.append({
                "type": "SQL",
                "source_id": "nl2sql:inventory_available_total",
                "source_version": "v1",
                "citation": sql_citation,
                "summary": f"库存可用总数指标查询返回 {len(rows)} 行",
                "payload": {"rows": rows, "lineage": sql_data.get("lineage") or {}},
            })
        if request.scene in {"PRODUCT_SELECTION", "COMPETITOR_DIFF"}:
            market_tool = "competitor_diff" if request.scene == "COMPETITOR_DIFF" else "selection_candidates"
            market_res = tools.invoke(
                ctx, market_tool,
                {"warehouse_id": request.warehouse_id, "window_days": 30},
            )
            market_data = market_res.result
            market_snapshot = market_data.get("snapshot") or {}
            market_id = str(market_snapshot.get("snapshot_id") or "")
            market_citation = f"market_snapshot:{market_id}:as_of"
            if market_citation not in market_res.citations:
                market_citation = next(iter(market_res.citations), market_citation)
            market_payload = {
                "market_snapshot_id": market_id,
                "market_as_of": market_snapshot.get("as_of"),
                "source_type": market_snapshot.get("source_type"),
                "is_demo": bool(market_snapshot.get("is_demo")),
                "tool_citations": list(market_res.citations),
            }
            if request.scene == "COMPETITOR_DIFF":
                market_payload["own_profile_snapshot_id"] = market_snapshot.get("own_profile_snapshot_id")
                market_payload["own_profile_as_of"] = market_snapshot.get("own_profile_as_of")
            items.append({
                "type": "METRIC",
                "source_id": f"market:{market_id}"[:120],
                "source_version": str(market_snapshot.get("as_of") or "v1")[:64],
                "citation": str(market_citation)[:160],
                "summary": (
                    f"演示市场快照 {market_id}，截至 {market_snapshot.get('as_of')}，"
                    + ("合成演示竞品/卖点非真实抓取" if request.scene == "COMPETITOR_DIFF" else "合成演示非真实抓取")
                )[:500],
                "payload": market_payload,
            })
        if request.scene == "GRAPH":
            graph_res = tools.invoke(ctx, "nl2cypher", {"question": request.question})
            graph_data = graph_res.result
            for path in graph_data.get("paths") or []:
                ids = " -> ".join(str(n.get("id")) for n in path.get("nodes") or [])
                items.append({
                    "type": "GRAPH",
                    "source_id": str(path["citation"]),
                    "source_version": f"v{snapshot['version']}",
                    "citation": str(path["citation"]),
                    "summary": f"图路径（{path.get('hops', 0)} 跳）：{ids}"[:500],
                    "payload": {
                        "path": path, "plan": graph_data.get("plan"),
                        "lineage": graph_data.get("lineage") or {},
                        "tool_citations": list(graph_res.citations),
                    },
                })
        bundle = {
            "items": items,
            "gaps": gaps,
            "quality": {
                "snapshot_id": snapshot["snapshot_id"],
                "snapshot_hash": (
                    str(snap_result.get("snapshot_hash") or snapshot["hash"])
                    if request.scene in {"PRODUCT_SELECTION", "COMPETITOR_DIFF"} else snapshot["hash"]
                ),
                "status": "READY",
            },
        }
        if query_plan is not None and state["mode"] == "live":
            bundle["query_plan"] = query_plan
        rec = self._persist_artifact(state, "EVIDENCE_BUNDLE", "evidence", bundle, now)
        ev_map = self._persist_evidence_refs(state, "NODE", node_id, items, now)
        state["citation_to_evidence"].update(ev_map)
        self._finish_node(node_id, result_digest=rec["digest"])
        self._log_message(
            state, "evidence", "synthesis", "evidence_ready",
            {"artifact_id": rec["artifact_id"], "evidence_count": len(items), "gaps": gaps}, now,
        )
        return rec
