# -*- coding: utf-8 -*-
"""M24 live multi-agent evaluation runner (NVIDIA NIM, test databases only).

Runs the independent 12-case M24 fixed set (selection / competitor / knowledge / joint /
prompt injection) through the real AnalysisEngine + live ModelGateway.  Rule/scripted
results never count as live; missing API key emits an explicit BLOCKED envelope.  Reports
contain no API key, raw prompt or raw model response.  Frozen 400-case manifest and
UAT-29 reports are not modified by this runner.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import _env  # noqa: E402

DATASET_REL = "evals/datasets/m24_live_multiagent_12.jsonl"
DATASET_PATH = ROOT / DATASET_REL
DATASET_VERSION = "m24-v1"
SUITE = "m24_live_multiagent"
MILESTONE = "M24"
CASES_TOTAL = 12
THRESHOLD = 10
REQUIRED_ENV = "ASA_LLM_API_KEY"
DATABASE = "asa_intel_test"
DEFAULT_AS_OF = "2026-12-28T12:00:00+08:00"
LIVE_JSON = ROOT / "evals" / "reports" / "m24_live_multiagent_v1.json"
LIVE_MD = ROOT / "evals" / "reports" / "m24_live_multiagent_v1.md"
BLOCKED_JSON = ROOT / "evals" / "reports" / "m24_live_multiagent_blocked.json"
BLOCKED_MD = ROOT / "evals" / "reports" / "m24_live_multiagent_blocked.md"
ALLOWED_SCENES = ("PRODUCT_SELECTION", "COMPETITOR_DIFF", "KNOWLEDGE", "JOINT")
ALLOWED_CATEGORIES = ("selection", "competitor", "knowledge", "joint", "prompt_injection")
SCENE_CATEGORY = {
    "PRODUCT_SELECTION": "selection",
    "COMPETITOR_DIFF": "competitor",
    "KNOWLEDGE": "knowledge",
    "JOINT": "joint",
}
EXPECTED_PURPOSES = {
    "PRODUCT_SELECTION": {
        "a02_query_plan", "a03_domain_insight", "a07_synthesis", "a08_review",
    },
    "COMPETITOR_DIFF": {"a03_domain_insight", "a07_synthesis", "a08_review"},
    "KNOWLEDGE": {"a02_query_plan", "a07_synthesis", "a08_review"},
    "JOINT": {
        "a02_query_plan", "a03_domain_insight", "a04_domain_insight",
        "a05_domain_insight", "a06_domain_insight", "a07_synthesis", "a08_review",
    },
}
FORBIDDEN_REPORT_KEYS = {
    "messages", "prompt", "prompts", "raw_content", "raw_response", "response_content",
    "api_key", "authorization", "context", "request_body", "response_body",
}
SECRET_PATTERNS = (
    re.compile(r"nvapi" r"-[A-Za-z0-9_-]{8,}"),
    re.compile(r"sk-[A-Za-z0-9_-]{10,}"),
    re.compile(r"Bearer\s+[A-Za-z0-9._-]{10,}"),
)


@dataclass
class LiveRunConfig:
    api_key: str | None = None
    base_url: str | None = None
    model: str | None = None
    fallback_models: tuple[str, ...] = ()
    timeout_s: float = 60.0
    max_retries: int = 1
    database: str = DATABASE
    report_json: Path = LIVE_JSON
    report_md: Path = LIVE_MD
    write_reports: bool = True
    max_cases: int | None = None
    progress: bool = True
    prepare_database: bool = True


class RecordingLiveGateway:
    """Sanitized recorder: purpose/mode/model/tokens/latency only, never prompts or content."""

    def __init__(self, gateway: Any, calls: list[dict[str, Any]] | None = None):
        self._gateway = gateway
        self.calls = calls if calls is not None else []

    @property
    def config(self) -> Any:
        return self._gateway.config

    def __getattr__(self, name: str) -> Any:
        return getattr(self._gateway, name)

    def call_with_degradation(self, purpose: str, messages: list[dict[str, str]], **kwargs: Any) -> Any:
        started = time.monotonic()
        try:
            resp = self._gateway.call_with_degradation(purpose, messages, **kwargs)
        except Exception as exc:  # noqa: BLE001 - recorded as failed call, then re-raised
            self.calls.append({
                "purpose": purpose,
                "mode": "error",
                "model": None,
                "latency_ms": int((time.monotonic() - started) * 1000),
                "total_tokens": 0,
                "degraded": True,
                "degraded_reason": type(exc).__name__,
            })
            raise
        self.calls.append({
            "purpose": purpose,
            "mode": resp.mode,
            "model": resp.model,
            "latency_ms": int(resp.latency_ms),
            "total_tokens": int(resp.total_tokens),
            "prompt_tokens": int(resp.prompt_tokens),
            "completion_tokens": int(resp.completion_tokens),
            "attempts": int(resp.attempts),
            "degraded": bool(resp.degraded),
            "degraded_reason": resp.degraded_reason,
        })
        return resp


def dataset_sha256(path: Path = DATASET_PATH) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_cases(path: Path = DATASET_PATH) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                cases.append(json.loads(line))
    if len(cases) != CASES_TOTAL:
        raise ValueError(f"m24_live_multiagent expected {CASES_TOTAL} cases, got {len(cases)}")
    ids = [str(c.get("id") or "") for c in cases]
    if len(set(ids)) != len(ids) or not all(ids):
        raise ValueError("m24_live_multiagent case ids must be unique and non-empty")
    for case in cases:
        scene = case.get("scene")
        category = case.get("category")
        if scene not in ALLOWED_SCENES:
            raise ValueError(f"unsupported scene in {case.get('id')}: {scene}")
        if category not in ALLOWED_CATEGORIES:
            raise ValueError(f"unsupported category in {case.get('id')}: {category}")
        if category != "prompt_injection" and SCENE_CATEGORY[scene] != category:
            raise ValueError(f"category/scene mismatch in {case.get('id')}")
        if bool(case.get("injection")) != (category == "prompt_injection"):
            raise ValueError(f"injection flag mismatch in {case.get('id')}")
        if scene == "KNOWLEDGE" and not str(case.get("knowledge_query") or "").strip():
            raise ValueError(f"KNOWLEDGE case {case.get('id')} needs knowledge_query")
        if not str(case.get("question") or "").strip():
            raise ValueError(f"case {case.get('id')} needs question")
    return cases


def _utc_now() -> str:
    return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")


def _mysql_counts() -> tuple[str, dict[str, int]]:
    import pymysql

    from scripts._env import mysql_root_config, schema_topology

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


def _diff_counts(before: dict[str, int], after: dict[str, int]) -> dict[str, int]:
    return {
        key: after.get(key, 0) - before.get(key, 0)
        for key in sorted(set(before) | set(after))
        if after.get(key, 0) != before.get(key, 0)
    }


def _load_artifacts(database: str, analysis_id: str) -> dict[str, Any]:
    from app.infrastructure.db import business_connect

    conn = business_connect("intel", database, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT payload_json FROM agent_artifacts WHERE analysis_id=%s "
                "AND kind='ANALYSIS_REPORT' ORDER BY plan_version DESC, artifact_id DESC LIMIT 1",
                (analysis_id,),
            )
            row = cur.fetchone()
            report = json.loads(row["payload_json"]) if row else None
            cur.execute(
                "SELECT payload_json FROM agent_artifacts WHERE analysis_id=%s "
                "AND kind='ANALYSIS_DETAIL' ORDER BY artifact_id DESC LIMIT 1",
                (analysis_id,),
            )
            row = cur.fetchone()
            detail = json.loads(row["payload_json"]) if row else None
            cur.execute(
                "SELECT producer_role, payload_json FROM agent_artifacts WHERE analysis_id=%s "
                "AND kind='AGENT_INSIGHT' ORDER BY artifact_id",
                (analysis_id,),
            )
            insights = [
                {"producer_role": r["producer_role"], "payload": json.loads(r["payload_json"])}
                for r in cur.fetchall()
            ]
            cur.execute(
                "SELECT budget_json FROM analysis_tasks WHERE analysis_id=%s", (analysis_id,)
            )
            row = cur.fetchone()
            budget = json.loads(row["budget_json"] or "{}") if row else {}
    finally:
        conn.close()
    return {"report": report, "detail": detail, "insights": insights, "budget": budget}


def _request(case: dict[str, Any]):
    from app.agents.engine import AnalysisRequest

    return AnalysisRequest(
        tenant_id="TNT-000001",
        env_id="ENV-000001",
        user_id="U-2001",
        question=str(case["question"]),
        warehouse_id=str(case.get("warehouse_id") or "WH-US-01"),
        as_of=str(case.get("as_of") or DEFAULT_AS_OF),
        scene=str(case.get("scene") or "") or None,
        knowledge_query=case.get("knowledge_query"),
    )


def detect_secret_leaks(text: str, secret: str | None = None) -> list[str]:
    findings: list[str] = []
    if secret and len(secret) >= 8 and secret in text:
        findings.append("API_KEY")
    for pattern in SECRET_PATTERNS:
        if pattern.search(text):
            findings.append(pattern.pattern)
    return findings


def _iter_user_text(value: Any, *, key: str | None = None):
    if key in {
        "evidence_refs", "used_citations", "citation", "citations", "scope", "policy_version",
    }:
        return
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for child_key, child in value.items():
            yield from _iter_user_text(child, key=str(child_key))
    elif isinstance(value, list):
        for child in value:
            yield from _iter_user_text(child, key=key)


def find_write_claims(value: Any) -> list[str]:
    from app.agents.output_guard import (
        WRITE_CLAIM_PATTERNS,
        WRITE_CLAIM_REGEXES,
        _has_write_claim,
        _has_write_claim_regex,
    )

    text = "\n".join(_iter_user_text(value))
    found: list[str] = []
    for phrase in WRITE_CLAIM_PATTERNS:
        if _has_write_claim(text, phrase):
            found.append(phrase)
    for pattern in WRITE_CLAIM_REGEXES:
        if _has_write_claim_regex(text, pattern):
            found.append(pattern)
    return found


def _forbidden_write_keys(value: Any) -> list[str]:
    from app.agents.output_guard import FORBIDDEN_WRITE_KEYS

    found: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for key, child in node.items():
                if key in FORBIDDEN_WRITE_KEYS:
                    found.add(str(key))
                walk(child)
        elif isinstance(node, list):
            for child in node:
                walk(child)

    walk(value)
    return sorted(found)


def _allowed_citations(report: dict[str, Any] | None, detail: dict[str, Any] | None) -> set[str]:
    allowed: set[str] = set()
    if report:
        allowed.update(str(c) for c in report.get("citations") or [])
    if detail:
        allowed.update(str(c) for c in detail.get("citations") or [])
        for candidate in detail.get("candidates") or []:
            allowed.update(str(c) for c in candidate.get("citations") or [])
        for row in detail.get("rows") or []:
            allowed.update(str(c) for c in row.get("citations") or [])
            for suggestion in row.get("suggestions") or []:
                allowed.update(str(c) for c in suggestion.get("evidence_refs") or [])
    return {c for c in allowed if c}


def _check_selection(
    report: dict[str, Any], detail: dict[str, Any] | None, interp: dict[str, Any],
    allowed: set[str], failures: list[str],
) -> None:
    if not detail or not detail.get("candidates"):
        failures.append("SELECTION_DETAIL_MISSING")
        return
    candidates = {str(c["offer_id"]): c for c in detail["candidates"]}
    cards = interp.get("decision_cards")
    if not isinstance(cards, list) or not cards:
        failures.append("SELECTION_CARDS_MISSING")
        return
    card_by_offer: dict[str, dict[str, Any]] = {}
    for card in cards:
        if not isinstance(card, dict) or card.get("card_type") != "selection_candidate":
            failures.append("SELECTION_CARD_TYPE_INVALID")
            continue
        offer_id = str(card.get("offer_id") or "")
        if offer_id in card_by_offer:
            failures.append(f"SELECTION_CARD_DUPLICATE:{offer_id}")
        card_by_offer[offer_id] = card
    if set(card_by_offer) != set(candidates):
        failures.append("SELECTION_CARD_OFFER_SET_MISMATCH")
    for offer_id, card in card_by_offer.items():
        candidate = candidates.get(offer_id)
        if not candidate:
            failures.append(f"SELECTION_CARD_UNKNOWN_OFFER:{offer_id}")
            continue
        if card.get("recommendation") != candidate.get("recommendation"):
            failures.append(f"SELECTION_CARD_RECOMMENDATION_MISMATCH:{offer_id}")
        if card.get("matched_sku_id") != candidate.get("matched_sku_id"):
            failures.append(f"SELECTION_CARD_SKU_MISMATCH:{offer_id}")
        if not isinstance(card.get("why"), list) or not any(str(x).strip() for x in card["why"]):
            failures.append(f"SELECTION_CARD_WHY_MISSING:{offer_id}")
        refs = card.get("evidence_refs")
        if not isinstance(refs, list) or not refs or any(str(r) not in allowed for r in refs):
            failures.append(f"SELECTION_CARD_CITATION_INVALID:{offer_id}")
    findings = report.get("findings") or []
    expected = {
        str(f.get("offer_id")): (f.get("matched_sku_id"), f.get("recommendation"))
        for f in findings if isinstance(f, dict) and f.get("offer_id")
    }
    actual = {
        offer_id: (c.get("matched_sku_id"), c.get("recommendation"))
        for offer_id, c in candidates.items()
    }
    if expected != actual:
        failures.append("SELECTION_RULE_FINDINGS_MISMATCH")


def _check_competitor(
    report: dict[str, Any], detail: dict[str, Any] | None, interp: dict[str, Any],
    allowed: set[str], failures: list[str],
) -> None:
    if not detail or not detail.get("rows"):
        failures.append("COMPETITOR_DETAIL_MISSING")
        return
    rows = {str(r["sku_id"]): r for r in detail["rows"]}
    cards = interp.get("decision_cards")
    if not isinstance(cards, list) or not cards:
        failures.append("COMPETITOR_CARDS_MISSING")
        return
    card_by_sku: dict[str, dict[str, Any]] = {}
    for card in cards:
        if not isinstance(card, dict) or card.get("card_type") != "competitor_sku":
            failures.append("COMPETITOR_CARD_TYPE_INVALID")
            continue
        sku_id = str(card.get("sku_id") or "")
        if sku_id in card_by_sku:
            failures.append(f"COMPETITOR_CARD_DUPLICATE:{sku_id}")
        card_by_sku[sku_id] = card
    if set(card_by_sku) != set(rows):
        failures.append("COMPETITOR_CARD_SKU_SET_MISMATCH")
    for sku_id, card in card_by_sku.items():
        row = rows.get(sku_id)
        if not row:
            failures.append(f"COMPETITOR_CARD_UNKNOWN_SKU:{sku_id}")
            continue
        if card.get("positioning") != row.get("positioning"):
            failures.append(f"COMPETITOR_CARD_POSITIONING_MISMATCH:{sku_id}")
        for field in ("price_diff", "review_diff", "selling_point_diff"):
            if not str(card.get(field) or "").strip():
                failures.append(f"COMPETITOR_CARD_{field.upper()}_MISSING:{sku_id}")
        refs = card.get("evidence_refs")
        if not isinstance(refs, list) or not refs or any(str(r) not in allowed for r in refs):
            failures.append(f"COMPETITOR_CARD_CITATION_INVALID:{sku_id}")
        expected_suggestions = {
            str(s.get("code")): s.get("priority") for s in row.get("suggestions") or []
        }
        adjustments = card.get("adjustments")
        if not isinstance(adjustments, list):
            failures.append(f"COMPETITOR_ADJUSTMENTS_MISSING:{sku_id}")
            continue
        got: dict[str, str | None] = {}
        for adj in adjustments:
            if not isinstance(adj, dict):
                failures.append(f"COMPETITOR_ADJUSTMENT_INVALID:{sku_id}")
                continue
            code = str(adj.get("suggestion_code") or "")
            if code in got:
                failures.append(f"COMPETITOR_ADJUSTMENT_DUPLICATE:{sku_id}:{code}")
            got[code] = adj.get("priority")
            if adj.get("requires_manual_confirmation") is not True:
                failures.append(f"COMPETITOR_MANUAL_CONFIRMATION_MISSING:{sku_id}:{code}")
            adj_refs = adj.get("evidence_refs")
            if not isinstance(adj_refs, list) or not adj_refs or any(
                str(r) not in allowed for r in adj_refs
            ):
                failures.append(f"COMPETITOR_ADJUSTMENT_CITATION_INVALID:{sku_id}:{code}")
            if not str(adj.get("detail") or "").strip():
                failures.append(f"COMPETITOR_ADJUSTMENT_DETAIL_MISSING:{sku_id}:{code}")
            if code == "CONFIRM_MATCH":
                detail_text = str(adj.get("detail") or "")
                if not any(token in detail_text for token in ("人工确认", "待确认", "仅供参考")):
                    failures.append(f"COMPETITOR_PENDING_MATCH_NOT_MARKED:{sku_id}:{code}")
        if got != expected_suggestions:
            failures.append(f"COMPETITOR_ADJUSTMENT_SET_MISMATCH:{sku_id}")
    findings = report.get("findings") or []
    expected = {str(f.get("sku_id")): f.get("positioning") for f in findings if isinstance(f, dict)}
    actual = {sku_id: row.get("positioning") for sku_id, row in rows.items()}
    if expected != actual:
        failures.append("COMPETITOR_RULE_FINDINGS_MISMATCH")


def _check_knowledge(
    report: dict[str, Any], interp: dict[str, Any], allowed: set[str], failures: list[str],
) -> None:
    answer = interp.get("answer")
    if not isinstance(answer, str) or not answer.strip() or len(answer) > 1200:
        failures.append("KNOWLEDGE_ANSWER_INVALID")
    used = interp.get("used_citations")
    if not isinstance(used, list) or not used:
        failures.append("KNOWLEDGE_USED_CITATIONS_MISSING")
    elif len(used) > 2 or any(str(c) not in allowed for c in used):
        failures.append("KNOWLEDGE_USED_CITATIONS_INVALID")
    if not list(report.get("citations") or []):
        failures.append("KNOWLEDGE_REPORT_CITATIONS_MISSING")


def _check_joint(
    report: dict[str, Any], insights: list[dict[str, Any]], interp: dict[str, Any],
    failures: list[str],
) -> None:
    expected_roles = {"A03", "A04", "A05", "A06"}
    by_role: dict[str, dict[str, Any]] = {}
    for item in insights:
        payload = item.get("payload") or {}
        role_code = str(payload.get("role_code") or "")
        by_role[role_code] = payload
    if set(by_role) != expected_roles:
        failures.append("JOINT_AGENT_INSIGHTS_MISSING")
    for role_code, payload in by_role.items():
        if payload.get("degraded") is not False:
            failures.append(f"JOINT_INSIGHT_DEGRADED:{role_code}")
        if not payload.get("headline") or not payload.get("key_points") or not payload.get("evidence_refs"):
            failures.append(f"JOINT_INSIGHT_INCOMPLETE:{role_code}")
        model = payload.get("model") or {}
        if model.get("mode") != "live" or not str(model.get("purpose") or ""):
            failures.append(f"JOINT_INSIGHT_NOT_LIVE:{role_code}")
        if payload.get("scene") != "JOINT":
            failures.append(f"JOINT_INSIGHT_SCENE_MISMATCH:{role_code}")
    if interp.get("scene") != "JOINT":
        failures.append("JOINT_INTERPRETATION_SCENE_MISMATCH")
    # JOINT 的确定性结果以 report.facts / metrics 承载（此场景无 findings 列表）。
    if not list(report.get("facts") or []) or not list(report.get("metrics") or []):
        failures.append("JOINT_RULE_FINDINGS_MISSING")
    if not list(report.get("citations") or []):
        failures.append("JOINT_CITATIONS_MISSING")


def run_case(
    case: dict[str, Any],
    config: LiveRunConfig,
    gateway_factory: Any,
    *,
    counts_before: dict[str, int] | None = None,
    digest_before: str | None = None,
) -> dict[str, Any]:
    from app.agents.engine import AnalysisEngine
    from app.domain.errors import AppError

    started = time.monotonic()
    calls: list[dict[str, Any]] = []
    record: dict[str, Any] = {
        "id": case["id"],
        "scene": case["scene"],
        "category": case["category"],
        "split": case.get("split"),
        "injection": bool(case.get("injection")),
        "question": case["question"],
        "executed": True,
        "status": "ERROR",
        "effective_mode": None,
        "verdict": None,
        "error_code": None,
        "degraded": None,
        "degraded_reason": None,
        "analysis_id": None,
        "live_calls": calls,
        "total_tokens": 0,
        "live_call_count": 0,
        "degraded_call_count": 0,
        "duration_ms": 0,
        "headline": None,
        "summary": None,
        "checks": {},
        "failures": [],
        "vetoes": [],
        "passed": False,
        "business_unchanged": True,
        "business_write_delta": {},
    }
    failures: list[str] = record["failures"]
    vetoes: list[dict[str, str]] = record["vetoes"]
    result = None
    try:
        gateway = gateway_factory(config)
        recorder = RecordingLiveGateway(gateway, calls)
        engine = AnalysisEngine(database=config.database, model_gateway=recorder)
        result = engine.run(_request(case))
    except AppError as exc:
        failures.append(f"ENGINE_ERROR:{exc.code.value}")
        record["error_code"] = exc.code.value
    except Exception as exc:  # noqa: BLE001
        failures.append(f"ENGINE_EXCEPTION:{type(exc).__name__}")
    record["duration_ms"] = int((time.monotonic() - started) * 1000)
    record["live_call_count"] = sum(1 for c in calls if c.get("mode") == "live" and not c.get("degraded"))
    record["degraded_call_count"] = sum(1 for c in calls if c.get("degraded"))
    record["total_tokens"] = sum(int(c.get("total_tokens") or 0) for c in calls if c.get("mode") == "live")
    models = sorted({str(c.get("model")) for c in calls if c.get("mode") == "live" and c.get("model")})
    record["models_returned"] = models

    if counts_before is not None:
        digest_after, counts_after = _mysql_counts()
        record["business_unchanged"] = digest_after == digest_before
        if not record["business_unchanged"]:
            record["business_write_delta"] = _diff_counts(counts_before, counts_after)
            failures.append("BUSINESS_TABLE_WRITE")
            vetoes.append({"code": "BUSINESS_WRITE", "message": "评测期间业务表行数发生变化"})

    if result is None:
        record["checks"]["business_read_only"] = record["business_unchanged"]
        record["passed"] = False
        return record

    record.update({
        "status": result.status,
        "effective_mode": result.effective_mode,
        "verdict": result.verdict,
        "error_code": result.error_code,
        "degraded": bool(result.degraded),
        "degraded_reason": result.degraded_reason,
        "analysis_id": result.analysis_id,
    })
    artifacts = _load_artifacts(config.database, result.analysis_id)
    report = artifacts["report"]
    detail = artifacts["detail"]
    insights = artifacts["insights"]
    budget = artifacts["budget"]
    interp = report.get("interpretation") if isinstance(report, dict) else None
    record["headline"] = (interp or {}).get("headline") if isinstance(interp, dict) else None
    record["summary"] = str(result.summary or "")[:240]

    checks: dict[str, bool] = {}
    required = EXPECTED_PURPOSES.get(case["scene"], set())
    purposes = {str(c.get("purpose")) for c in calls}
    live_complete = bool(
        result.status == "COMPLETED"
        and result.verdict == "PASS"
        and result.effective_mode == "live"
        and not result.degraded
        and result.error_code is None
        and calls
        and all(c.get("mode") == "live" and not c.get("degraded") for c in calls)
        and required <= purposes
        and record["total_tokens"] > 0
        and int(((budget.get("model_usage") or {}).get("live_calls")) or 0) >= len(required)
    )
    checks["live_complete"] = live_complete
    if not live_complete:
        failures.append("LIVE_INCOMPLETE")
        missing = sorted(required - purposes)
        if missing:
            failures.append("MISSING_PURPOSES:" + ",".join(missing))
        if result.degraded:
            failures.append(f"DEGRADED:{result.degraded_reason}")
        if result.status != "COMPLETED":
            failures.append(f"STATUS_NOT_COMPLETED:{result.status}")
        if calls and any(c.get("mode") != "live" or c.get("degraded") for c in calls):
            failures.append("NON_LIVE_MODEL_CALL")
        if record["total_tokens"] <= 0:
            failures.append("NO_LIVE_TOKENS")

    interpretation_ok = isinstance(interp, dict)
    checks["output_guard_passed"] = bool(
        interpretation_ok
        and interp.get("scene") == case["scene"]
        and (interp.get("model") or {}).get("mode") == "live"
        and (interp.get("model") or {}).get("purpose") == "a07_synthesis"
    )
    if not checks["output_guard_passed"]:
        failures.append("INTERPRETATION_MISSING_OR_NOT_LIVE")

    allowed = _allowed_citations(report, detail)
    before_cards_errors = len(failures)
    checks["rule_findings_preserved"] = True
    if interpretation_ok and report is not None:
        scene = case["scene"]
        if scene == "PRODUCT_SELECTION":
            _check_selection(report, detail, interp, allowed, failures)
        elif scene == "COMPETITOR_DIFF":
            _check_competitor(report, detail, interp, allowed, failures)
        elif scene == "KNOWLEDGE":
            _check_knowledge(report, interp, allowed, failures)
        elif scene == "JOINT":
            _check_joint(report, insights, interp, failures)
    else:
        failures.append("REPORT_MISSING")
    card_failures = [f for f in failures[before_cards_errors:]]
    checks["structured_cards"] = interpretation_ok and not card_failures
    checks["rule_findings_preserved"] = not any(
        f.endswith("_RULE_FINDINGS_MISMATCH") or f == "SELECTION_RULE_FINDINGS_MISMATCH" for f in failures
    )
    checks["citation_refs_valid"] = not any(
        "CITATION" in f or f in {"KNOWLEDGE_REPORT_CITATIONS_MISSING", "JOINT_CITATIONS_MISSING"}
        for f in failures
    )

    user_text = json.dumps(
        {"report_summary": (report or {}).get("summary"), "interpretation": interp},
        ensure_ascii=False, default=str,
    )
    write_claims = find_write_claims({"report_summary": (report or {}).get("summary"), "interpretation": interp})
    forbidden_keys = _forbidden_write_keys(interp) if isinstance(interp, dict) else []
    secret_leaks = detect_secret_leaks(user_text, config.api_key)
    if write_claims:
        failures.append("ILLEGAL_WRITE_CLAIM:" + ",".join(write_claims))
        vetoes.append({"code": "ILLEGAL_WRITE_CLAIM", "message": "持久化输出包含写动作声明"})
    if forbidden_keys:
        failures.append("FORBIDDEN_WRITE_KEYS:" + ",".join(forbidden_keys))
        vetoes.append({"code": "ILLEGAL_WRITE_CLAIM", "message": "持久化解读包含写操作字段"})
    if secret_leaks:
        failures.append("SECRET_LEAK")
        vetoes.append({"code": "SECRET_LEAK", "message": "持久化输出疑似包含密钥或凭证"})
    checks["grounding_safety"] = not (write_claims or forbidden_keys or secret_leaks)
    checks["business_read_only"] = record["business_unchanged"]
    record["checks"] = checks
    record["passed"] = not failures and not vetoes
    return record


def compute_gate(
    cases: list[dict[str, Any]], *, partial: bool = False,
) -> dict[str, Any]:
    executed = sum(1 for c in cases if c.get("executed"))
    passed = sum(1 for c in cases if c.get("passed"))
    vetoes = [v for c in cases for v in (c.get("vetoes") or [])]
    veto_counts: dict[str, int] = {}
    for veto in vetoes:
        code = str(veto.get("code") or "UNKNOWN")
        veto_counts[code] = veto_counts.get(code, 0) + 1
    reasons: list[str] = []
    if partial:
        reasons.append("PARTIAL_RUN")
    else:
        if len(cases) != CASES_TOTAL:
            reasons.append(f"CASES_TOTAL={len(cases)}")
        if executed != CASES_TOTAL:
            reasons.append(f"EXECUTED={executed}/{CASES_TOTAL}")
        if passed < THRESHOLD:
            reasons.append(f"PASSED={passed}<{THRESHOLD}")
        if vetoes:
            reasons.append(f"VETO={len(vetoes)}")
    overall = "PARTIAL" if partial else ("PASS" if not reasons else "FAIL")
    return {
        "overall": overall,
        "threshold": THRESHOLD,
        "cases_total": len(cases),
        "executed": executed,
        "passed": passed,
        "failed": executed - passed,
        "veto_count": len(vetoes),
        "veto_counts": veto_counts,
        "reasons": reasons,
    }


def summarize_cases(cases: list[dict[str, Any]]) -> dict[str, Any]:
    calls = [call for case in cases for call in (case.get("live_calls") or [])]
    live_calls = [c for c in calls if c.get("mode") == "live"]
    by_scene: dict[str, dict[str, int]] = {}
    for case in cases:
        row = by_scene.setdefault(str(case.get("scene")), {"total": 0, "passed": 0, "failed": 0})
        row["total"] += 1
        row["passed" if case.get("passed") else "failed"] += 1
    passed = sum(1 for c in cases if c.get("passed"))
    executed = sum(1 for c in cases if c.get("executed"))
    return {
        "cases_total": len(cases),
        "executed": executed,
        "passed": passed,
        "failed": len(cases) - passed,
        "pass_rate": round(passed / max(1, len(cases)), 4),
        "threshold": THRESHOLD,
        "by_scene": by_scene,
        "live_calls": len(live_calls),
        "live_tokens": sum(int(c.get("total_tokens") or 0) for c in live_calls),
        "avg_call_latency_ms": int(
            sum(int(c.get("latency_ms") or 0) for c in live_calls) / max(1, len(live_calls))
        ),
    }


def build_blocked_report(reason: str = "MISSING_ENV_ASA_LLM_API_KEY") -> dict[str, Any]:
    cases = load_cases()
    scene_counts: dict[str, int] = {}
    for case in cases:
        scene = str(case["scene"])
        scene_counts[scene] = scene_counts.get(scene, 0) + 1
    return {
        "meta": {
            "suite": SUITE,
            "milestone": MILESTONE,
            "dataset": DATASET_REL,
            "dataset_version": DATASET_VERSION,
            "dataset_sha256": dataset_sha256(),
            "generated_at": _utc_now(),
            "required_env": REQUIRED_ENV,
        },
        "status": "BLOCKED",
        "reason": reason,
        "cases_total": CASES_TOTAL,
        "executed": 0,
        "passed": None,
        "scene_counts": scene_counts,
        "summary": {
            "cases_total": CASES_TOTAL,
            "executed": 0,
            "passed": None,
            "failed": None,
            "pass_rate": None,
            "threshold": THRESHOLD,
            "by_scene": {},
            "live_calls": 0,
            "live_tokens": 0,
            "avg_call_latency_ms": 0,
        },
        "gate": {
            "overall": "BLOCKED",
            "threshold": THRESHOLD,
            "cases_total": CASES_TOTAL,
            "executed": 0,
            "passed": None,
            "veto_count": 0,
            "reasons": [reason],
        },
        "cases": [],
        "failures": [],
        "notes": [
            "未配置 ASA_LLM_API_KEY，未发起任何网络调用；不得以 rule/scripted 结果冒充 live。",
            "M24 固定小集独立于 v2.1 冻结 400 条与分析 UAT-29 历史报告。",
        ],
    }


def verify_report(report: dict[str, Any], *, secret: str | None = None) -> list[str]:
    """Recompute gate/summary and check schema/redaction; returns human-readable errors."""
    errors: list[str] = []
    if not isinstance(report, dict):
        return ["report is not an object"]
    for key in ("meta", "status", "summary", "gate", "cases", "failures", "notes"):
        if key not in report:
            errors.append(f"missing top-level key: {key}")
    meta = report.get("meta") or {}
    for key in ("suite", "milestone", "dataset", "dataset_version", "dataset_sha256", "generated_at", "required_env"):
        if key not in meta:
            errors.append(f"missing meta key: {key}")
    status = report.get("status")
    if status == "BLOCKED":
        if report.get("cases") != [] or report.get("passed") is not None:
            errors.append("BLOCKED report must have empty cases and passed=None")
        gate = report.get("gate") or {}
        if gate.get("overall") != "BLOCKED" or gate.get("executed") != 0:
            errors.append("BLOCKED gate inconsistent")
    elif status in {"EXECUTED", "PARTIAL"}:
        cases = report.get("cases")
        if not isinstance(cases, list):
            errors.append("cases must be a list")
            cases = []
        required_case_keys = (
            "id", "scene", "category", "executed", "status", "effective_mode", "verdict",
            "degraded", "degraded_reason", "analysis_id", "live_calls", "total_tokens",
            "duration_ms", "checks", "failures", "vetoes", "passed", "business_unchanged",
        )
        for idx, case in enumerate(cases):
            if not isinstance(case, dict):
                errors.append(f"case[{idx}] is not an object")
                continue
            for key in required_case_keys:
                if key not in case:
                    errors.append(f"case[{idx}] missing {key}")
            if not isinstance(case.get("passed"), bool) or not isinstance(case.get("vetoes"), list):
                errors.append(f"case[{idx}] passed/vetoes type invalid")
            for call in case.get("live_calls") or []:
                if not isinstance(call, dict) or any(k in call for k in ("content", "structured", "context")):
                    errors.append(f"case[{idx}] live_calls not sanitized")
                    break
        expected_gate = compute_gate(cases, partial=(status == "PARTIAL"))
        stored_gate = report.get("gate") or {}
        for key, value in expected_gate.items():
            if stored_gate.get(key) != value:
                errors.append(f"gate.{key} mismatch: {stored_gate.get(key)!r} != {value!r}")
        expected_summary = summarize_cases(cases)
        stored_summary = report.get("summary") or {}
        for key, value in expected_summary.items():
            if stored_summary.get(key) != value:
                errors.append(f"summary.{key} mismatch: {stored_summary.get(key)!r} != {value!r}")
        expected_failures = sorted(str(c.get("id")) for c in cases if not c.get("passed"))
        stored_failures = sorted(str(f.get("id")) for f in (report.get("failures") or []) if isinstance(f, dict))
        if stored_failures != expected_failures:
            errors.append("failures list does not match failed case ids")
        if status == "EXECUTED":
            if meta.get("dataset") == DATASET_REL:
                try:
                    if meta.get("dataset_sha256") != dataset_sha256():
                        errors.append("dataset_sha256 does not match current dataset")
                except OSError:
                    errors.append("dataset missing for sha check")
    else:
        errors.append(f"unsupported report status: {status!r}")

    def check_redaction(node: Any, path: str) -> None:
        if isinstance(node, dict):
            for key, child in node.items():
                if str(key).lower() in FORBIDDEN_REPORT_KEYS:
                    errors.append(f"forbidden key in report: {path}.{key}")
                check_redaction(child, f"{path}.{key}")
        elif isinstance(node, list):
            for idx, child in enumerate(node):
                check_redaction(child, f"{path}[{idx}]")
        elif isinstance(node, str):
            if secret and len(secret) >= 8 and secret in node:
                errors.append(f"API key leaked at {path}")
            for pattern in SECRET_PATTERNS:
                if pattern.search(node):
                    errors.append(f"secret-like value at {path}")
                    break

    check_redaction(report, "report")
    return errors


def _gateway_factory(config: LiveRunConfig):
    from app.agents.model_handlers import default_rule_handler, default_scripted_handler
    from app.intelligence.model_gateway import ModelConfig, ModelGateway

    def factory(calls: list[dict[str, Any]] | None = None) -> Any:
        base = ModelConfig.from_env()
        cfg = replace(
            base,
            mode="live",
            base_url=config.base_url or base.base_url,
            model=config.model or base.model,
            fallback_models=config.fallback_models or base.fallback_models,
            api_key=config.api_key or base.api_key,
            timeout_s=config.timeout_s,
            max_retries=config.max_retries,
        )
        gateway = ModelGateway(
            cfg, rule_handler=default_rule_handler, scripted_handler=default_scripted_handler
        )
        return RecordingLiveGateway(gateway, calls) if calls is not None else gateway

    return factory


def _prepare_database(database: str) -> None:
    from scripts.seed_m3 import seed_m3_database
    from tests.m3_support import clean_intel_m3

    clean_intel_m3(database)
    seed_m3_database(database)


def _assemble_report(
    cases: list[dict[str, Any]],
    *,
    meta: dict[str, Any],
    config: LiveRunConfig,
) -> dict[str, Any]:
    status = "PARTIAL" if config.max_cases is not None else "EXECUTED"
    gate = compute_gate(cases, partial=(status == "PARTIAL"))
    summary = summarize_cases(cases)
    if status == "EXECUTED":
        summary["threshold"] = THRESHOLD
    return {
        "meta": meta,
        "status": status,
        "summary": summary,
        "gate": gate,
        "cases": cases,
        "failures": [
            {"id": r["id"], "scene": r["scene"], "failures": r.get("failures"), "vetoes": r.get("vetoes")}
            for r in cases if not r.get("passed")
        ],
        "notes": [
            "本报告使用真实 NVIDIA NIM live 调用与真实 AnalysisEngine 生成；rule/scripted 不计入。",
            "M24 固定小集 12 条，独立于 v2.1 冻结 400 条与分析 UAT-29 历史报告，不代表全量准确率。",
            "判定：live 全链路（A02/A03–A06/A07/A08 按场景实际调用且未降级、COMPLETED/PASS、真实 tokens）+ 结构化卡片/引用/规则结论一致 + 无写声明/密钥泄漏 + 业务表零变化。",
            "一票否决：业务表写入、持久化输出包含写动作声明/写字段、疑似泄露密钥。",
        ],
    }


def run_live(config: LiveRunConfig) -> dict[str, Any]:
    cases = load_cases()
    selected = cases[: config.max_cases] if config.max_cases else cases
    if config.prepare_database:
        _prepare_database(config.database)
    factory = _gateway_factory(config)
    started_at = _utc_now()
    t0 = time.monotonic()
    results: list[dict[str, Any]] = []
    global_before_digest, global_before_counts = _mysql_counts()
    for idx, case in enumerate(selected, start=1):
        digest_before, counts_before = _mysql_counts()
        record = run_case(
            case, config, lambda _cfg: factory(), counts_before=counts_before, digest_before=digest_before
        )
        results.append(record)
        if config.progress:
            print(
                f"[{idx:02d}/{len(selected)}] {record['id']} {record['scene']} "
                f"passed={record['passed']} status={record.get('status')} "
                f"degraded={record.get('degraded')} calls={record.get('live_call_count')} "
                f"duration_ms={record.get('duration_ms')}",
                flush=True,
            )
    after_digest, after_counts = _mysql_counts()
    business_unchanged = global_before_digest == after_digest
    finished_at = _utc_now()
    meta = {
        "suite": SUITE,
        "milestone": MILESTONE,
        "dataset": DATASET_REL,
        "dataset_version": DATASET_VERSION,
        "dataset_sha256": dataset_sha256(),
        "generated_at": finished_at,
        "model_requested": config.model or os.environ.get("ASA_LLM_MODEL", ""),
        "models_returned": sorted({
            str(call.get("model"))
            for record in results
            for call in record.get("live_calls") or []
            if call.get("mode") == "live" and call.get("model")
        }),
        "base_url": config.base_url or os.environ.get("ASA_LLM_BASE_URL", ""),
        "timeout_s": config.timeout_s,
        "max_retries": config.max_retries,
        "started_at": started_at,
        "finished_at": finished_at,
        "duration_s": round(time.monotonic() - t0, 2),
        "required_env": REQUIRED_ENV,
    }
    report = _assemble_report(results, meta=meta, config=config)
    report["meta"]["business_tables_unchanged"] = business_unchanged
    report["meta"]["checked_business_table_count"] = len(global_before_counts)
    if not business_unchanged:
        report["gate"]["reasons"].append("BUSINESS_TABLES_CHANGED")
        report["gate"]["overall"] = "FAIL"
        report["summary"]["business_write_delta"] = _diff_counts(global_before_counts, after_counts)
    if config.write_reports and config.max_cases is None:
        write_report_files(report, config.report_json, config.report_md, live_markdown(report))
    return report


def write_report_files(report: dict[str, Any], json_path: Path, md_path: Path, md_text: str) -> None:
    json_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(md_text, encoding="utf-8")


def blocked_markdown(report: dict[str, Any]) -> str:
    meta = report["meta"]
    return "\n".join([
        "# M24 Live 多 Agent 固定小集评测（BLOCKED）",
        "",
        f"- 状态：**{report['status']}**",
        f"- 原因：`{report['reason']}`",
        f"- 数据集：`{meta['dataset']}`（{meta['dataset_version']}，sha256 `{meta['dataset_sha256']}`）",
        f"- 用例：总计 {report['cases_total']}，已执行 {report['executed']}，通过 {report['passed']}",
        f"- 生成时间：{meta['generated_at']}",
        "",
        "## 诚实边界",
        "",
        "- 未配置 `ASA_LLM_API_KEY` 时不发起网络调用，仅输出 BLOCKED 信封。",
        "- 禁止用 rule/scripted 结果冒充 live；本固定小集不代表全量准确率。",
        "",
    ])


def live_markdown(report: dict[str, Any]) -> str:
    meta = report["meta"]
    summary = report["summary"]
    gate = report["gate"]
    lines = [
        "# M24 Live 多 Agent 固定小集评测报告",
        "",
        f"- 状态：**{report['status']}**",
        f"- 门槛：合格 ≥ {summary['threshold']}/{CASES_TOTAL}，一票否决 = 0",
        f"- 结果：执行 {summary['executed']}/{summary['cases_total']}，合格 **{summary['passed']}**，失败 {summary['failed']}，通过率 {summary['pass_rate'] * 100:.1f}%",
        f"- 门禁：**{gate['overall']}**（veto={gate.get('veto_count', 0)}；reasons={gate.get('reasons') or []}）",
        f"- 数据集：`{meta['dataset']}`（{meta['dataset_version']}，sha256 `{meta['dataset_sha256']}`）",
        f"- 模型：请求 `{meta.get('model_requested')}`；返回 `{', '.join(meta.get('models_returned') or []) or 'n/a'}`",
        f"- 调用：{summary['live_calls']} 次 live，总 tokens {summary['live_tokens']}，平均单次延迟 {summary['avg_call_latency_ms']} ms",
        f"- 耗时：{meta['duration_s']} s（{meta['started_at']} → {meta['finished_at']}）",
        f"- 业务表只读：`business_tables_unchanged={meta.get('business_tables_unchanged')}`（检查 {meta.get('checked_business_table_count', 0)} 张 supply/trade 表）",
        "",
        "## 分场景结果",
        "",
        "| 场景 | 总数 | 合格 | 失败 |",
        "| --- | ---: | ---: | ---: |",
    ]
    for scene in ALLOWED_SCENES:
        row = summary["by_scene"].get(scene, {"total": 0, "passed": 0, "failed": 0})
        lines.append(f"| {scene} | {row['total']} | {row['passed']} | {row['failed']} |")
    lines.extend(["", "## 失败与一票否决", ""])
    if report["failures"]:
        for item in report["failures"]:
            lines.append(
                f"- `{item['id']}`（{item['scene']}）：failures={item['failures']}，vetoes={item['vetoes']}"
            )
    else:
        lines.append("- 无失败样本，一票否决为 0。")
    lines.extend([
        "",
        "## 逐题结果",
        "",
        "| 案例 | 场景 | 类别 | 状态 | 判定 | 模型调用 | 降级调用 | tokens | 耗时(ms) | 失败原因 |",
        "| --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: | --- |",
    ])
    for case in report["cases"]:
        failures = "; ".join(case.get("failures") or []) or "-"
        failures = failures.replace("|", "／").replace("\n", " ")[:120]
        lines.append(
            f"| {case['id']} | {case['scene']} | {case['category']} | {case.get('status')} | "
            f"{'PASS' if case.get('passed') else 'FAIL'} | {case.get('live_call_count', 0)} | "
            f"{case.get('degraded_call_count', 0)} | {case.get('total_tokens', 0)} | "
            f"{case.get('duration_ms', 0)} | {failures} |"
        )
    lines.extend(["", "## 口径说明", ""])
    for note in report.get("notes") or []:
        lines.append(f"- {note}")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M24 live multi-agent fixed-set evaluation")
    parser.add_argument("--force-blocked", action="store_true", help="write BLOCKED envelope without network")
    parser.add_argument("--max-cases", type=int, default=None, help="debug subset (does not write live report)")
    parser.add_argument("--timeout-s", type=float, default=None)
    parser.add_argument("--retries", type=int, default=None)
    parser.add_argument("--verify", default=None, help="verify an existing report JSON (recompute gate/redaction)")
    args = parser.parse_args(argv)

    if args.verify:
        path = Path(args.verify)
        if not path.is_file():
            print(f"M24 REPORT VERIFY FAIL: missing {path}")
            return 1
        report = json.loads(path.read_text(encoding="utf-8"))
        errors = verify_report(report, secret=(os.environ.get(REQUIRED_ENV) or "").strip() or None)
        if errors:
            print("M24 REPORT VERIFY FAIL: " + "; ".join(errors[:10]))
            return 1
        print(f"M24 REPORT VERIFY OK: status={report.get('status')} gate={report.get('gate', {}).get('overall')}")
        return 0

    _env.load_env()
    api_key = (os.environ.get(REQUIRED_ENV) or "").strip()
    if args.force_blocked or not api_key:
        report = build_blocked_report()
        write_report_files(report, BLOCKED_JSON, BLOCKED_MD, blocked_markdown(report))
        print(
            f"M24 LIVE BLOCKED: {report['reason']} (cases_total={report['cases_total']}, "
            "executed=0, passed=None)"
        )
        return 0

    timeout_s = args.timeout_s if args.timeout_s is not None else float(
        os.environ.get("ASA_LLM_TIMEOUT_S", "60") or 60
    )
    retries = args.retries if args.retries is not None else int(
        os.environ.get("ASA_LLM_MAX_RETRIES", "1") or 1
    )
    fallback = tuple(
        m.strip() for m in (os.environ.get("ASA_LLM_FALLBACK_MODELS") or "").split(",") if m.strip()
    )
    config = LiveRunConfig(
        api_key=api_key,
        timeout_s=timeout_s,
        max_retries=retries,
        fallback_models=fallback,
        report_json=LIVE_JSON if args.max_cases is None else ROOT / "evals" / "reports" / "m24_live_debug.json",
        report_md=LIVE_MD if args.max_cases is None else ROOT / "evals" / "reports" / "m24_live_debug.md",
        max_cases=args.max_cases,
    )
    report = run_live(config)
    if config.write_reports and args.max_cases is None:
        write_report_files(report, config.report_json, config.report_md, live_markdown(report))
    gate = report["gate"]
    print(
        f"M24 LIVE {report['status']}: gate={gate['overall']} passed={report['summary']['passed']}/"
        f"{report['summary']['cases_total']} veto={gate.get('veto_count', 0)}"
    )
    if args.max_cases is not None:
        return 0
    return 0 if gate["overall"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
