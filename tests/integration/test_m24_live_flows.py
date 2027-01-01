# -*- coding: utf-8 -*-
"""M24-1 Task 7: end-to-end live flow against a local fake OpenAI-compatible HTTP server."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.agents.engine import AnalysisEngine, AnalysisRequest
from app.agents.model_handlers import default_rule_handler
from app.infrastructure.db import business_connect
from app.intelligence.model_gateway import ModelConfig, ModelGateway

AS_OF = "2026-12-28T12:00:00+08:00"


def _json(value):
    return json.loads(value) if isinstance(value, str) else value


def _query(db: str, sql: str, params=()):
    conn = business_connect("intel", db, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return list(cur.fetchall())
    finally:
        conn.close()


def _selection_cards(ctx):
    refs = list(ctx.get("citations") or [])
    cards = []
    for c in ctx.get("rule_candidates") or []:
        card_refs = list(c.get("citations") or refs)[:1] or refs[:1]
        reason = (c.get("reasons") or ["规则评分给出该推荐档位"])[0][:200]
        cards.append({
            "card_type": "selection_candidate",
            "offer_id": c["offer_id"],
            "matched_sku_id": c.get("matched_sku_id"),
            "recommendation": c["recommendation"],
            "why": [f"规则档位 {c['recommendation']}：{reason}"[:300]],
            "risks": [str(g)[:200] for g in (c.get("data_gaps") or [])[:1]],
            "next_steps": ["由业务人员人工复核后再决定是否推进。"],
            "evidence_refs": card_refs,
        })
    return cards


def _competitor_cards(ctx):
    refs = list(ctx.get("citations") or [])
    cards = []
    for row in ctx.get("rule_rows") or []:
        row_refs = list(row.get("citations") or refs)[:1] or refs[:1]
        adjustments = []
        for s in row.get("suggestions") or []:
            detail = str(s.get("detail") or "该建议需要人工确认后由业务决定是否采纳。")
            if s.get("code") == "CONFIRM_MATCH":
                detail = "低置信度匹配待人工确认，仅供参考，不计入已确认竞品差异。"
            adjustments.append({
                "suggestion_code": s["code"],
                "priority": s["priority"],
                "title": str(s.get("title") or "调整建议")[:200],
                "detail": detail[:400],
                "requires_manual_confirmation": True,
                "evidence_refs": list(s.get("evidence_refs") or row_refs)[:1] or refs[:1],
            })
        review_cmp = row.get("review_comparison") or {}
        review_text = (
            "我方缺少同口径口碑评分与评论数据，仅参考竞品基线。"
            if review_cmp.get("own_rating_available") is False
            else "按规则评论基线解释口碑差异。"
        )
        cards.append({
            "card_type": "competitor_sku",
            "sku_id": row["sku_id"],
            "positioning": row["positioning"],
            "headline": f"{row['sku_id']} 竞品差异与调整建议",
            "price_diff": "规则显示当前价格定位，具体价差与价格带见规则明细。",
            "review_diff": review_text,
            "selling_point_diff": "按规则结果解释共同卖点、我方独有卖点与竞品侧重卖点。",
            "adjustments": adjustments,
            "evidence_refs": row_refs,
        })
    return cards


def _fake_model_response(system: str, ctx: dict) -> dict:
    if "A02" in system:
        refs = list(ctx.get("citations") or [])
        return {
            "subquestions": list(ctx.get("task_subquestions") or []),
            "queries": [str(ctx.get("base_query") or "补货策略")[:200]],
            "tools": ["agentic_retrieve"],
        }
    if "A03" in system:
        refs = list(ctx.get("citations") or [])[:1]
        base = str(ctx.get("base_summary") or "")[:300]
        return {
            "headline": "本域专域洞察（只读）",
            "key_points": [{"text": base, "evidence_refs": refs}],
            "risks": [],
            "recommendations": [],
            "evidence_refs": refs,
        }
    if "A01" in system:
        scene = "PRODUCT_SELECTION" if "选品" in ctx.get("question", "") else (
            "COMPETITOR_DIFF" if "竞品" in ctx.get("question", "") else "KNOWLEDGE"
        )
        return {
            "scene": scene, "confidence": 0.96, "rationale": "本地 fake 路由：按问题关键词选择场景。",
            "focus": "只读分析并输出可核验决策解读", "subquestions": [], "assignments": [],
        }
    if "A07" in system:
        base = str(ctx.get("base_summary") or "")[:1200]
        refs = list(ctx.get("citations") or [])
        scene = ctx.get("scene")
        if scene == "PRODUCT_SELECTION":
            return {
                "headline": "选品评估解读（只读）", "summary": base,
                "key_points": [{"text": base[:300], "evidence_refs": refs[:1]}],
                "recommendations": [{"text": "请人工复核高优先级候选与数据缺口。", "evidence_refs": refs[:1]}],
                "decision_cards": _selection_cards(ctx),
                "caveats": ["仅基于演示市场快照，不自动改价/上架/补货/审批/执行。"],
            }
        if scene == "COMPETITOR_DIFF":
            return {
                "headline": "竞品差异解读（只读）", "summary": base,
                "key_points": [{"text": base[:300], "evidence_refs": refs[:1]}],
                "recommendations": [{"text": "所有调整建议均需人工确认后再由业务决定是否采纳。", "evidence_refs": refs[:1]}],
                "decision_cards": _competitor_cards(ctx),
                "caveats": ["演示合成快照，非真实抓取；不自动改价/上架/补货/审批/执行。"],
            }
        if scene == "KNOWLEDGE":
            return {
                "headline": "知识库回答（只读）", "summary": base,
                "key_points": [{"text": base[:300], "evidence_refs": refs[:1]}],
                "decision_cards": [], "caveats": ["仅基于当前有效知识库片段。"],
                "answer": base, "used_citations": refs[:1],
            }
        raise AssertionError(f"unexpected scene {scene}")
    if "A08" in system:
        assert ctx["hard_checks"]["ok"] is True
        assert ctx.get("interpretation")
        return {"verdict": "PASS", "issues": []}
    raise AssertionError(system)


@pytest.fixture()
def fake_model_server():
    calls: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            if self.path != "/v1/chat/completions":
                self.send_response(404)
                self.end_headers()
                return
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            system = body["messages"][0]["content"]
            ctx = json.loads(body["messages"][-1]["content"])
            if "A02" in system:
                calls.append("a02_query_plan")
            elif "A03" in system:
                calls.append("a03_domain_insight")
            elif "A01" in system:
                calls.append("a01_coordination")
            elif "A07" in system:
                calls.append("a07_synthesis")
            elif "A08" in system:
                calls.append("a08_review")
            else:
                raise AssertionError(system)
            content = _fake_model_response(system, ctx)
            response = {
                "model": "nvidia/test-model",
                "choices": [{"message": {"content": json.dumps(content, ensure_ascii=False)}}],
                "usage": {"prompt_tokens": 110, "completion_tokens": 70, "total_tokens": 180},
            }
            payload = json.dumps(response, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):  # silence test server logs
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1", calls
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _gateway(base_url: str) -> ModelGateway:
    return ModelGateway(
        ModelConfig(mode="live", api_key="test-key", base_url=base_url, model="nvidia/test-model", max_retries=0),
        rule_handler=default_rule_handler,
    )


def _request(**overrides):
    base = dict(
        tenant_id="TNT-000001", env_id="ENV-000001", user_id="U-2001",
        question="请做 WH-US-01 的选品评估", warehouse_id="WH-US-01", as_of=AS_OF,
    )
    base.update(overrides)
    return AnalysisRequest(**base)


def _report_and_budget(db: str, analysis_id: str):
    rows = _query(
        db,
        "SELECT a.payload_json, t.budget_json, t.status FROM analysis_tasks t "
        "JOIN agent_artifacts a ON a.analysis_id=t.analysis_id AND a.kind='ANALYSIS_REPORT' "
        "WHERE t.analysis_id=%s ORDER BY a.artifact_id DESC LIMIT 1",
        (analysis_id,),
    )
    row = rows[0]
    return _json(row["payload_json"]), _json(row["budget_json"]), row["status"]


def test_fake_http_live_selection_flow_with_llm_route(m3_db, fake_model_server):
    base_url, calls = fake_model_server
    res = AnalysisEngine(database=m3_db, model_gateway=_gateway(base_url)).run(
        _request(question="帮我做 WH-US-01 的选品评估，哪些候选值得优先考虑？")
    )
    assert res.status == "COMPLETED", res.error_code
    assert res.effective_mode == "live" and res.degraded is False
    assert calls == [
        "a01_coordination", "a02_query_plan", "a03_domain_insight", "a07_synthesis", "a08_review",
    ]
    report, budget, status = _report_and_budget(m3_db, res.analysis_id)
    assert status == "COMPLETED"
    assert budget["route_source"] == "llm"
    assert [c["purpose"] for c in budget["model_calls"]] == calls
    assert budget["model_usage"]["live_calls"] == 5
    assert budget["model_usage"]["degraded_calls"] == 0
    assert budget["model_usage"]["total_tokens"] == 900
    interp = report["interpretation"]
    assert interp["scene"] == "PRODUCT_SELECTION"
    assert interp["decision_cards"]
    assert all(c["card_type"] == "selection_candidate" for c in interp["decision_cards"])
    insight_rows = _query(
        m3_db, "SELECT payload_json FROM agent_artifacts WHERE analysis_id=%s AND kind='AGENT_INSIGHT'",
        (res.analysis_id,),
    )
    assert len(insight_rows) == 1
    assert _json(insight_rows[0]["payload_json"])["role_code"] == "A03"
    detail_rows = _query(
        m3_db, "SELECT payload_json FROM agent_artifacts WHERE analysis_id=%s AND kind='ANALYSIS_DETAIL'",
        (res.analysis_id,),
    )
    assert len(detail_rows) == 1
    assert _json(detail_rows[0]["payload_json"])["scene"] == "PRODUCT_SELECTION"


def test_fake_http_live_competitor_flow_with_llm_route(m3_db, fake_model_server):
    base_url, calls = fake_model_server
    res = AnalysisEngine(database=m3_db, model_gateway=_gateway(base_url)).run(
        _request(question="帮我看看 WH-US-01 的竞品差异和调整建议")
    )
    assert res.status == "COMPLETED", res.error_code
    assert res.effective_mode == "live"
    assert calls == ["a01_coordination", "a03_domain_insight", "a07_synthesis", "a08_review"]
    report, budget, status = _report_and_budget(m3_db, res.analysis_id)
    assert status == "COMPLETED"
    assert budget["route_source"] == "llm"
    assert budget["model_usage"]["live_calls"] == 4
    assert budget["model_usage"]["total_tokens"] == 720
    interp = report["interpretation"]
    assert interp["scene"] == "COMPETITOR_DIFF"
    assert interp["decision_cards"]
    for card in interp["decision_cards"]:
        assert card["card_type"] == "competitor_sku"
        assert card["adjustments"]
        assert all(a["requires_manual_confirmation"] is True for a in card["adjustments"])
    detail_rows = _query(
        m3_db, "SELECT payload_json FROM agent_artifacts WHERE analysis_id=%s AND kind='ANALYSIS_DETAIL'",
        (res.analysis_id,),
    )
    assert len(detail_rows) == 1
    assert _json(detail_rows[0]["payload_json"])["scene"] == "COMPETITOR_DIFF"


def test_fake_http_live_knowledge_flow_with_llm_route(m3_db, fake_model_server):
    base_url, calls = fake_model_server
    res = AnalysisEngine(database=m3_db, model_gateway=_gateway(base_url)).run(
        _request(question="退货政策有哪些要求？", scene=None, knowledge_query="退货政策")
    )
    assert res.status == "COMPLETED", res.error_code
    assert res.effective_mode == "live"
    assert calls == ["a01_coordination", "a02_query_plan", "a07_synthesis", "a08_review"]
    report, budget, status = _report_and_budget(m3_db, res.analysis_id)
    assert status == "COMPLETED"
    assert budget["route_source"] == "llm"
    interp = report["interpretation"]
    assert interp["scene"] == "KNOWLEDGE"
    assert interp["answer"]
    assert interp["used_citations"]
    assert budget["model_usage"]["live_calls"] == 4
    assert budget["model_usage"]["total_tokens"] == 720
