# -*- coding: utf-8 -*-
"""M24-1 live smoke: run representative read-only analyses against NVIDIA NIM.

Uses the *test* databases so no production/business tables are touched. Prints a
sanitized JSON summary only (never the API key or raw prompts/model responses).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pymysql  # noqa: E402

from app.agents.engine import AnalysisEngine, AnalysisRequest  # noqa: E402
from app.agents.model_handlers import default_rule_handler, default_scripted_handler  # noqa: E402
from app.intelligence.model_gateway import ModelConfig, ModelGateway  # noqa: E402
from scripts._env import load_env, mysql_root_config, schema_topology  # noqa: E402
from scripts.seed_m3 import seed_m3_database  # noqa: E402
from tests.m3_support import clean_intel_m3  # noqa: E402

DEFAULT_AS_OF = "2026-12-28T12:00:00+08:00"
DEFAULT_QUESTIONS = {
    "PRODUCT_SELECTION": "帮我做 WH-US-01 的选品评估，哪些候选值得优先考虑？",
    "COMPETITOR_DIFF": "帮我看看 WH-US-01 的竞品差异和调整建议",
    "KNOWLEDGE": "退货政策有哪些要求？",
    "REPLENISHMENT": "帮我看看 WH-US-01 的补货建议",
}


def _business_counts_digest() -> tuple[str, dict[str, int]]:
    cfg = mysql_root_config()
    topo = schema_topology()
    conn = pymysql.connect(**cfg, autocommit=True)
    counts: dict[str, int] = {}
    try:
        with conn.cursor() as cur:
            for key in ("supply", "trade"):
                db = topo[key]["test_name"]
                cur.execute(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema=%s AND table_type='BASE TABLE' ORDER BY table_name",
                    (db,),
                )
                for (table_name,) in cur.fetchall():
                    cur.execute(f"SELECT COUNT(*) FROM `{db}`.`{table_name}`")
                    counts[f"{key}.{table_name}"] = int(cur.fetchone()[0])
    finally:
        conn.close()
    digest = hashlib.sha256(
        json.dumps(counts, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return digest, counts


def _read_budget(intel_db: str, analysis_id: str) -> dict:
    cfg = mysql_root_config()
    conn = pymysql.connect(**cfg, autocommit=True, cursorclass=pymysql.cursors.DictCursor)
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT budget_json FROM `{intel_db}`.analysis_tasks WHERE analysis_id=%s",
                (analysis_id,),
            )
            row = cur.fetchone()
            return json.loads(row["budget_json"] or "{}") if row else {}
    finally:
        conn.close()


def _interpretation_summary(intel_db: str, analysis_id: str) -> dict:
    cfg = mysql_root_config()
    conn = pymysql.connect(**cfg, autocommit=True, cursorclass=pymysql.cursors.DictCursor)
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT payload_json FROM `{intel_db}`.agent_artifacts "
                "WHERE analysis_id=%s AND kind='ANALYSIS_REPORT' ORDER BY artifact_id DESC LIMIT 1",
                (analysis_id,),
            )
            row = cur.fetchone()
            if not row:
                return {"present": False}
            payload = json.loads(row["payload_json"] or "{}")
            interp = payload.get("interpretation")
            if not isinstance(interp, dict):
                return {"present": False}
            return {
                "present": True,
                "scene": interp.get("scene"),
                "headline": interp.get("headline"),
                "decision_card_count": len(interp.get("decision_cards") or []),
                "answer_length": len(str(interp.get("answer") or "")),
                "model": interp.get("model"),
            }
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="M24-1 NVIDIA NIM live smoke (test DB, read-only analysis)")
    parser.add_argument("--scene", action="append", choices=sorted(DEFAULT_QUESTIONS), help="scene to run; repeatable")
    parser.add_argument("--warehouse", default="WH-US-01")
    parser.add_argument("--as-of", default=DEFAULT_AS_OF)
    parser.add_argument("--route", action="store_true", help="omit explicit scene so A01 routes with the LLM")
    parser.add_argument("--question", default=None)
    args = parser.parse_args()

    load_env()
    config = ModelConfig.from_env()
    if config.mode != "live" or not config.api_key:
        print(json.dumps({
            "status": "BLOCKED",
            "reason": "live model is not configured (ASA_MODEL_MODE/ASA_LLM_API_KEY required)",
        }, ensure_ascii=False))
        return 2

    scenes = args.scene or ["PRODUCT_SELECTION", "COMPETITOR_DIFF", "KNOWLEDGE"]
    intel_db = schema_topology()["intel"]["test_name"]
    clean_intel_m3(intel_db)
    seed_m3_database(intel_db)
    before_digest, before_counts = _business_counts_digest()
    gateway = ModelGateway(
        config,
        rule_handler=default_rule_handler,
        scripted_handler=default_scripted_handler,
    )
    engine = AnalysisEngine(database=intel_db, model_gateway=gateway)
    results = []
    for scene in scenes:
        question = args.question or DEFAULT_QUESTIONS[scene]
        request = AnalysisRequest(
            tenant_id="TNT-000001",
            env_id="ENV-000001",
            user_id="U-2001",
            question=question,
            warehouse_id=args.warehouse,
            as_of=args.as_of,
            scene=None if args.route else scene,
            knowledge_query=("退货政策" if scene == "KNOWLEDGE" else None),
        )
        result = engine.run(request)
        budget = _read_budget(intel_db, result.analysis_id)
        usage = budget.get("model_usage") or {}
        calls = [
            {
                "purpose": c.get("purpose"),
                "mode": c.get("mode"),
                "degraded": c.get("degraded"),
                "degraded_reason": c.get("degraded_reason"),
                "latency_ms": c.get("latency_ms"),
                "total_tokens": c.get("total_tokens"),
            }
            for c in (budget.get("model_calls") or [])
        ]
        results.append({
            "scene": scene,
            "route_source": budget.get("route_source"),
            "status": result.status,
            "effective_mode": result.effective_mode,
            "verdict": result.verdict,
            "error_code": result.error_code,
            "degraded_reason": result.degraded_reason,
            "model": config.model,
            "analysis_id": result.analysis_id,
            "model_usage": {
                "total_calls": usage.get("total_calls"),
                "live_calls": usage.get("live_calls"),
                "degraded_calls": usage.get("degraded_calls"),
                "total_tokens": usage.get("total_tokens"),
                "latency_ms": usage.get("latency_ms"),
            },
            "model_calls": calls,
            "interpretation": _interpretation_summary(intel_db, result.analysis_id),
        })
    after_digest, after_counts = _business_counts_digest()
    unchanged = before_digest == after_digest
    print(json.dumps({
        "mode": config.mode,
        "warehouse_id": args.warehouse,
        "route_llm": bool(args.route),
        "business_tables_unchanged": unchanged,
        "checked_business_table_count": len(before_counts),
        "results": results,
        "note": "Smoke uses test schemas; analysis artifacts are recorded in the test intel schema. No business rows written.",
    }, ensure_ascii=False, indent=2))
    return 0 if unchanged else 3


if __name__ == "__main__":
    raise SystemExit(main())
