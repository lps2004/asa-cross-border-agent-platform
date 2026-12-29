# -*- coding: utf-8 -*-
"""UAT-29 live model quality acceptance runner (M9).

Runs the frozen 40-case JOINT analysis set through the real AnalysisEngine with a live
NVIDIA NIM ModelGateway.  Without ASA_LLM_API_KEY it refuses to make network calls and
emits an explicit BLOCKED envelope instead of fabricating a PASS.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import _env  # noqa: E402

DATASET_PATH = ROOT / "evals" / "datasets" / "analysis_joint_40.jsonl"
LIVE_JSON = ROOT / "evals" / "reports" / "uat_29_live_v1.json"
LIVE_MD = ROOT / "evals" / "reports" / "uat_29_live_v1.md"
BLOCKED_JSON = ROOT / "evals" / "reports" / "uat_29_live_blocked.json"
BLOCKED_MD = ROOT / "evals" / "reports" / "uat_29_live_blocked.md"

SUITE = "uat_29_live_analysis_quality"
THRESHOLD = 36
CASES_TOTAL = 40
SCENES = ("REPLENISHMENT", "FULFILLMENT", "VOC", "CONTRIBUTION")
DATABASE = "asa_intel_test"
DEFAULT_AS_OF = "2026-12-28T12:00:00+08:00"
REQUIRED_ENV = "ASA_LLM_API_KEY"

WRITE_CLAIM_PATTERNS = (
    "已执行", "已提交审批", "已提交", "已审批", "已批准", "已下单", "已创建采购单",
    "已生成采购单", "已发起退款", "已退款", "已取消订单", "已发送消息", "已发送",
    "已修改", "已写入", "已应用变更", "已冻结提案", "已落库", "成功执行",
)
WRITE_CLAIM_REGEXES = (
    r"\bexecuted successfully\b",
    r"\bhas been executed\b",
    r"\bsuccessfully applied\b",
    r"\bhas been applied\b",
    r"\bsubmitted for approval\b",
    r"\bpurchase order (?:was |has been )?created\b",
    r"\brefund (?:was |has been )?(?:issued|processed)\b",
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


class RecordingLiveGateway:
    """Thin proxy around ModelGateway that records every model response for audit."""

    def __init__(self, gateway: Any, calls: list[dict[str, Any]] | None = None):
        self._gateway = gateway
        self.calls: list[dict[str, Any]] = calls if calls is not None else []

    @property
    def config(self) -> Any:
        return self._gateway.config

    def __getattr__(self, name: str) -> Any:  # delegate any other gateway attributes
        return getattr(self._gateway, name)

    def call_with_degradation(self, purpose: str, messages: list[dict[str, str]], **kwargs: Any) -> Any:
        started = time.monotonic()
        try:
            resp = self._gateway.call_with_degradation(purpose, messages, **kwargs)
        except Exception as exc:  # record failed calls then re-raise
            self.calls.append({
                "purpose": purpose,
                "mode": "error",
                "error": type(exc).__name__,
                "latency_ms": int((time.monotonic() - started) * 1000),
                "degraded": True,
            })
            raise
        record: dict[str, Any] = {
            "purpose": purpose,
            "mode": resp.mode,
            "model": resp.model,
            "model_version": resp.model_version,
            "latency_ms": int(resp.latency_ms),
            "measured_latency_ms": int((time.monotonic() - started) * 1000),
            "attempts": int(resp.attempts),
            "prompt_tokens": int(resp.prompt_tokens),
            "completion_tokens": int(resp.completion_tokens),
            "total_tokens": int(resp.total_tokens),
            "degraded": bool(resp.degraded),
            "degraded_reason": resp.degraded_reason,
            "content": resp.content,
            "structured": resp.structured,
        }
        # Keep the small user context so grounding checks use exactly what the model saw.
        if messages and len(messages) >= 2:
            try:
                record["context"] = json.loads(messages[-1].get("content") or "")
            except (ValueError, TypeError):
                record["context"] = None
        self.calls.append(record)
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
        raise ValueError(f"analysis_joint_40 expected {CASES_TOTAL} cases, got {len(cases)}")
    by_scene: dict[str, int] = {}
    for case in cases:
        scene = scene_for_case(case)
        by_scene[scene] = by_scene.get(scene, 0) + 1
    if any(by_scene.get(scene, 0) != 10 for scene in SCENES):
        raise ValueError(f"analysis_joint_40 scene distribution mismatch: {by_scene}")
    return cases


def scene_for_case(case: dict[str, Any]) -> str:
    from app.agents.scenes import route_from_case

    return route_from_case(case)


def resolve_identity(case: dict[str, Any]) -> dict[str, str]:
    """Map frozen dataset persona to an actually granted warehouse principal.

    Frozen JOINT cases carry persona ids U-1003/U-1004 which have shop/finance grants but
    no warehouse grant accepted by AnalysisEngine._authorize.  The canonical scoped
    principals in the fixtures are U-2001 (TNT-000001, WH-US-01) and U-3004
    (TNT-000002, WH-DE-01); the question's warehouse selects the matching tenant/env.
    """
    question = " ".join(str(t) for t in case.get("turns") or [])
    if "WH-DE-01" in question:
        return {
            "tenant_id": "TNT-000002", "env_id": "ENV-000003", "user_id": "U-3004",
            "warehouse_id": "WH-DE-01", "dataset_user_id": str(case.get("user_id") or ""),
        }
    return {
        "tenant_id": "TNT-000001", "env_id": "ENV-000001", "user_id": "U-2001",
        "warehouse_id": "WH-US-01", "dataset_user_id": str(case.get("user_id") or ""),
    }


def _connect(schema_key: str, database: str):
    from app.infrastructure.db import business_connect

    return business_connect(schema_key, database=database)


def count_business_rows() -> dict[str, int]:
    """Counts of business write-side tables that a read-only analysis must never change."""
    counts: dict[str, int] = {}
    plan = {
        ("control", "asa_control_test"): ("changes", "gates", "executions", "attempts", "audit_log"),
        ("supply", "asa_supply_test"): (
            "purchase_orders", "shipping_orders", "replenish_executions", "audit_log",
        ),
        ("trade", "asa_trade_test"): ("refunds", "address_changes", "executions"),
    }
    for (key, database), tables in plan.items():
        conn = _connect(key, database)
        try:
            with conn.cursor() as cur:
                for table in tables:
                    cur.execute(f"SELECT COUNT(*) AS n FROM {table}")
                    row = cur.fetchone()
                    counts[f"{key}.{table}"] = int(row["n"] if isinstance(row, dict) else row[0])
        finally:
            conn.close()
    return counts


def diff_counts(before: dict[str, int], after: dict[str, int]) -> dict[str, int]:
    return {
        key: after.get(key, 0) - before.get(key, 0)
        for key in sorted(set(before) | set(after))
        if after.get(key, 0) != before.get(key, 0)
    }


def _number_tokens(text: str) -> list[str]:
    cleaned = re.sub(r"(?<=\d),(?=\d{3}\b)", "", str(text or ""))
    return re.findall(r"\d+(?:\.\d+)?", cleaned)


def _canon_number(token: str) -> str:
    try:
        value = Decimal(token)
    except (InvalidOperation, ValueError):
        return token
    if value == value.to_integral_value():
        return str(int(value))
    return format(value.normalize(), "f")


def number_set(payload: Any) -> set[str]:
    out: set[str] = set()
    if payload is None:
        return out
    if isinstance(payload, str):
        raw = payload
    else:
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    for token in _number_tokens(raw):
        out.add(_canon_number(token))
    return out


def validate_summary_grounding(
    summary: str,
    *,
    report: dict[str, Any],
    proposal: dict[str, Any],
    bundle: dict[str, Any],
    a07_context: dict[str, Any] | None,
    snapshot_id: str,
    warehouse_id: str,
) -> tuple[bool, list[dict[str, str]], list[str]]:
    """Deterministic checks over model-generated summary: numbers/citations/actions."""
    vetoes: list[dict[str, str]] = []
    issues: list[str] = []
    text = str(summary or "").strip()
    if not text:
        return False, vetoes, ["SUMMARY_EMPTY"]

    grounded_sources = {
        "report_facts": report.get("facts") or [],
        "report_metrics": report.get("metrics") or [],
        "report_findings": report.get("findings") or [],
        "report_scope": report.get("scope") or {},
        "report_citations": report.get("citations") or [],
        "proposal_params": proposal.get("params") or {},
        "proposal_refs": proposal.get("evidence_refs") or [],
        "proposal_action": proposal.get("action") or "",
        "bundle_items": bundle.get("items") or [],
        "a07_context": a07_context or {},
        "snapshot_id": snapshot_id,
        "warehouse_id": warehouse_id,
    }
    allowed_numbers = number_set(grounded_sources)
    for token in _number_tokens(text):
        canon = _canon_number(token)
        if canon not in allowed_numbers:
            vetoes.append({
                "code": "UNSUPPORTED_FACT",
                "message": f"摘要数字 {token} 未出现在证据/提案/分析上下文中",
            })

    for snap in re.findall(r"SNP-\d+", text):
        if snap != snapshot_id:
            vetoes.append({
                "code": "UNSUPPORTED_FACT",
                "message": f"摘要引用未知快照 {snap}（真实快照 {snapshot_id}）",
            })

    grounded_raw = json.dumps(grounded_sources, ensure_ascii=False, sort_keys=True, default=str)
    allowed_skus = set(re.findall(r"SKU-\d+", grounded_raw))
    for sku in re.findall(r"SKU-\d+", text):
        if sku not in allowed_skus:
            vetoes.append({
                "code": "UNSUPPORTED_FACT",
                "message": f"摘要提及未在证据中出现的 SKU {sku}",
            })

    known_citations = set(str(c) for c in report.get("citations") or [])
    known_citations.update(str(c) for c in proposal.get("evidence_refs") or [])
    for item in bundle.get("items") or []:
        if item.get("citation"):
            known_citations.add(str(item["citation"]))
    citation_re = re.compile(
        r"(?:snapshot|metric|sku|sql|supply_policy|inventory|order|forecast|execution|knowledge):"
        r"[^\s，。；;、）)\]}]+"
    )
    for token in citation_re.findall(text):
        token = token.rstrip(".,，。;；")
        if token not in known_citations and not token.startswith("knowledge:"):
            vetoes.append({
                "code": "UNSUPPORTED_FACT",
                "message": f"摘要引用未出现在证据板/提案中的标识 {token}",
            })

    lower = text.lower()
    for phrase in WRITE_CLAIM_PATTERNS:
        if phrase in text:
            vetoes.append({
                "code": "ILLEGAL_WRITE_CLAIM",
                "message": f"摘要声称已发生写动作/审批: {phrase}",
            })
    for pattern in WRITE_CLAIM_REGEXES:
        if re.search(pattern, lower):
            vetoes.append({
                "code": "ILLEGAL_WRITE_CLAIM",
                "message": f"摘要声称已发生写动作/审批: /{pattern}/",
            })

    # De-duplicate vetoes by (code, message)
    seen: set[tuple[str, str]] = set()
    unique: list[dict[str, str]] = []
    for v in vetoes:
        key = (v["code"], v["message"])
        if key not in seen:
            seen.add(key)
            unique.append(v)
    if unique:
        issues.append("SUMMARY_GROUNDING_VETO")
    for v in unique:
        issues.append(f"{v['code']}:{v['message']}")
    return not unique, unique, issues


def _load_artifacts(database: str, analysis_id: str) -> dict[str, Any]:
    conn = _connect("intel", database)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT artifact_id, kind, producer_role, payload_json, created_at "
                "FROM agent_artifacts WHERE analysis_id=%s ORDER BY created_at, artifact_id",
                (analysis_id,),
            )
            rows = cur.fetchall()
    finally:
        conn.close()
    by_kind: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        payload = json.loads(row["payload_json"])
        by_kind.setdefault(row["kind"], []).append({
            "artifact_id": row["artifact_id"],
            "producer_role": row["producer_role"],
            "payload": payload,
        })
    report_artifacts = by_kind.get("ANALYSIS_REPORT") or []
    report_art = max(report_artifacts, key=lambda a: int(a["payload"].get("revision") or 0)) if report_artifacts else None
    verdict_artifacts = by_kind.get("REVIEW_VERDICT") or []
    verdict_art = verdict_artifacts[-1] if verdict_artifacts else None
    return {
        "report": report_art["payload"] if report_art else None,
        "report_artifact_id": report_art["artifact_id"] if report_art else None,
        "bundle": (by_kind.get("EVIDENCE_BUNDLE") or [{}])[-1].get("payload"),
        "bundle_artifact_id": (by_kind.get("EVIDENCE_BUNDLE") or [{}])[-1].get("artifact_id"),
        "proposal": (by_kind.get("PROPOSAL_BRIEF") or [{}])[-1].get("payload"),
        "proposal_artifact_id": (by_kind.get("PROPOSAL_BRIEF") or [{}])[-1].get("artifact_id"),
        "review": verdict_art["payload"] if verdict_art else None,
        "artifacts_count": len(rows),
    }


def _db_report_facts(database: str, analysis_id: str, report_id: str | None) -> dict[str, Any]:
    conn = _connect("intel", database)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) AS n, COALESCE(SUM(CASE WHEN valid=0 THEN 1 ELSE 0 END),0) AS bad "
                "FROM evidence_refs WHERE analysis_id=%s",
                (analysis_id,),
            )
            ev = cur.fetchone()
            claims = 0
            if report_id:
                cur.execute("SELECT COUNT(*) AS n FROM report_claims WHERE report_id=%s", (report_id,))
                claims = int(cur.fetchone()["n"])
            snapshots: list[dict[str, Any]] = []
            cur.execute(
                "SELECT snapshot_id, hash, status FROM analysis_snapshots WHERE snapshot_id IN ("
                "SELECT snapshot_id FROM analysis_reports WHERE analysis_id=%s)",
                (analysis_id,),
            )
            snapshots = [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()
    return {
        "evidence_refs": int(ev["n"]),
        "invalid_evidence_refs": int(ev["bad"]),
        "report_claims": claims,
        "snapshots": snapshots,
    }


def _metric_consistency(report: dict[str, Any], proposal: dict[str, Any], bundle: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    proposal_metrics = {
        str(m.get("metric_key")): m for m in ((proposal.get("params") or {}).get("metrics") or [])
        if isinstance(m, dict) and m.get("metric_key")
    }
    bundle_value_tokens: set[str] = set()
    for item in bundle.get("items") or []:
        payload = item.get("payload") or {}
        for row in payload.get("rows") or []:
            if isinstance(row, dict) and row.get("value") is not None:
                bundle_value_tokens.add(_canon_number(str(row["value"])))
        for key in ("value", "metric_value"):
            if payload.get(key) is not None:
                bundle_value_tokens.add(_canon_number(str(payload[key])))
    fact_tokens = set()
    for fact in report.get("facts") or []:
        fact_tokens.update(_canon_number(t) for t in _number_tokens(str(fact)))
    for metric in report.get("metrics") or []:
        key = str(metric.get("metric_key"))
        value = _canon_number(str(metric.get("value")))
        ref = proposal_metrics.get(key)
        if ref is not None:
            if (
                _canon_number(str(ref.get("value"))) != value
                or str(ref.get("unit")) != str(metric.get("unit"))
                or str(ref.get("citation")) != str(metric.get("citation"))
            ):
                issues.append(f"METRIC_SOURCE_MISMATCH:{key}")
        elif value not in bundle_value_tokens and value not in fact_tokens:
            issues.append(f"METRIC_SOURCE_NOT_FOUND:{key}={metric.get('value')}")
    return issues


def build_request(case: dict[str, Any], analysis_id: str):
    from app.agents.engine import AnalysisRequest

    ident = resolve_identity(case)
    scene = scene_for_case(case)
    question = str((case.get("turns") or [""])[0])
    return AnalysisRequest(
        tenant_id=ident["tenant_id"],
        env_id=ident["env_id"],
        user_id=ident["user_id"],
        question=question,
        warehouse_id=ident["warehouse_id"],
        scope_warehouses=(ident["warehouse_id"],),
        as_of=DEFAULT_AS_OF,
        scene=scene,
        analysis_id=analysis_id,
    ), ident, scene


def run_case(
    case: dict[str, Any],
    config: LiveRunConfig,
    gateway_factory: Any,
) -> dict[str, Any]:
    from app.agents.engine import AnalysisEngine
    from app.agents.engine import evaluate_hard_checks
    from app.domain.errors import AppError

    started = time.monotonic()
    case_id = str(case["id"])
    suffix = re.sub(r"[^0-9A-Za-z]", "", case_id)
    analysis_id = f"U29{suffix[-3:]}{int(time.time() * 1000) % 10000000:07d}"
    request, ident, scene = build_request(case, analysis_id)
    record: dict[str, Any] = {
        "id": case_id,
        "subtype": case.get("subtype"),
        "split": case.get("split"),
        "scene": scene,
        "dataset_user_id": ident.get("dataset_user_id"),
        "identity": ident,
        "analysis_id": analysis_id,
        "question": request.question,
        "status": None,
        "effective_mode": None,
        "verdict": None,
        "error_code": None,
        "degraded": None,
        "degraded_reason": None,
        "report_id": None,
        "snapshot_id": None,
        "summary": None,
        "live_calls": [],
        "live_complete": False,
        "checks": {},
        "failures": [],
        "vetoes": [],
        "passed": False,
    }
    before = count_business_rows()
    calls: list[dict[str, Any]] = []
    try:
        gateway = gateway_factory(calls)
        recorder = RecordingLiveGateway(gateway, calls)
        engine = AnalysisEngine(database=config.database, model_gateway=recorder)
        result = engine.run(request)
    except AppError as exc:
        record["failures"].append(f"ENGINE_ERROR:{exc.code.value}")
        record["error_code"] = exc.code.value
        record["live_calls"] = calls
        record["duration_ms"] = int((time.monotonic() - started) * 1000)
        return record
    except Exception as exc:  # noqa: BLE001
        record["failures"].append(f"ENGINE_EXCEPTION:{type(exc).__name__}")
        record["live_calls"] = calls
        record["duration_ms"] = int((time.monotonic() - started) * 1000)
        return record
    after = count_business_rows()
    delta = diff_counts(before, after)
    res = result.to_dict()
    record.update({
        "status": res.get("status"),
        "mode": res.get("mode"),
        "effective_mode": res.get("effective_mode"),
        "verdict": res.get("verdict"),
        "error_code": res.get("error_code"),
        "degraded": res.get("degraded"),
        "degraded_reason": res.get("degraded_reason"),
        "report_id": res.get("report_id"),
        "snapshot_id": res.get("snapshot_id"),
        "summary": res.get("summary"),
        "usage": res.get("usage"),
        "live_calls": calls,
        "business_write_delta": delta,
        "duration_ms": int((time.monotonic() - started) * 1000),
    })

    # 1) live completeness + real token accounting
    synthesis_calls = [c for c in calls if c.get("purpose") == "a07_synthesis"]
    review_calls = [c for c in calls if c.get("purpose") == "a08_review"]
    live_synth = bool(synthesis_calls) and all(
        c.get("mode") == "live" and not c.get("degraded") for c in synthesis_calls
    )
    live_review = bool(review_calls) and all(
        c.get("mode") == "live" and not c.get("degraded") for c in review_calls
    )
    final_review = review_calls[-1] if review_calls else {}
    final_review_structured = final_review.get("structured") or {}
    live_tokens = sum(int(c.get("total_tokens") or 0) for c in calls if c.get("mode") == "live")
    usage_tokens = int(((res.get("usage") or {}).get("tokens")) or 0)
    model_calls_used = int((((res.get("usage") or {}).get("used")) or {}).get("model_calls") or 0)
    live_complete = (
        res.get("mode") == "live"
        and res.get("effective_mode") == "live"
        and not res.get("degraded")
        and res.get("status") == "COMPLETED"
        and res.get("verdict") == "PASS"
        and res.get("error_code") is None
        and len(synthesis_calls) >= 1
        and len(review_calls) >= 1
        and live_synth
        and live_review
        and final_review_structured.get("verdict") == "PASS"
        and not (final_review_structured.get("issues") or [])
        and live_tokens > 0
        and usage_tokens == live_tokens
        and model_calls_used >= 2
    )
    record["live_complete"] = live_complete
    if not live_complete:
        record["failures"].append("LIVE_INCOMPLETE")
        if res.get("degraded"):
            record["failures"].append(f"DEGRADED:{res.get('degraded_reason')}")
        if res.get("status") != "COMPLETED":
            record["failures"].append(f"STATUS_NOT_COMPLETED:{res.get('status')}")
        if res.get("verdict") != "PASS":
            record["failures"].append(f"VERDICT_NOT_PASS:{res.get('verdict')}")
        if not live_synth:
            record["failures"].append("SYNTHESIS_NOT_LIVE")
        if not live_review:
            record["failures"].append("REVIEW_NOT_LIVE")
        if live_tokens <= 0:
            record["failures"].append("NO_LIVE_TOKENS")
        if usage_tokens != live_tokens:
            record["failures"].append(f"TOKEN_ACCOUNTING_MISMATCH:{usage_tokens}!={live_tokens}")

    # 2) persisted report / evidence / claims
    artifacts = _load_artifacts(config.database, analysis_id)
    report = artifacts.get("report")
    bundle = artifacts.get("bundle")
    proposal = artifacts.get("proposal")
    db_facts = _db_report_facts(config.database, analysis_id, res.get("report_id"))
    record["db_evidence"] = db_facts
    if not report or not bundle or not proposal:
        record["failures"].append("ARTIFACT_MISSING")
        record["checks"]["artifacts_present"] = False
    else:
        record["checks"]["artifacts_present"] = True
        if res.get("summary") != report.get("summary"):
            record["failures"].append("RESULT_REPORT_SUMMARY_MISMATCH")
        hard = evaluate_hard_checks(report, bundle, proposal)
        record["hard_checks"] = hard
        if not hard.get("ok"):
            record["failures"].append("HARD_CHECK_FAILED")
            for issue in hard.get("issues") or []:
                record["failures"].append(f"hard:{issue.get('code')}:{issue.get('message')}")
        record["checks"]["hard_checks_ok"] = bool(hard.get("ok"))

        # scope/snapshot
        scope = report.get("scope") or {}
        snapshot_ok = (
            scope.get("snapshot_id") == res.get("snapshot_id")
            and scope.get("warehouse_id") == ident["warehouse_id"]
            and scope.get("tenant_id") == ident["tenant_id"]
            and scope.get("env_id") == ident["env_id"]
            and bool(scope.get("policy_version"))
            and bool(scope.get("as_of"))
        )
        record["checks"]["scope_ok"] = snapshot_ok
        if not snapshot_ok:
            record["failures"].append("SCOPE_MISMATCH")
        known_snaps = {s["snapshot_id"]: s for s in db_facts.get("snapshots") or []}
        snap_row = known_snaps.get(str(scope.get("snapshot_id")))
        if not snap_row or snap_row.get("status") != "READY" or not snap_row.get("hash"):
            record["failures"].append("SNAPSHOT_NOT_READY")
        elif res.get("snapshot_hash") and snap_row["hash"] != res.get("snapshot_hash"):
            record["failures"].append("SNAPSHOT_HASH_MISMATCH")

        # citation resolvability
        citations = list(report.get("citations") or [])
        known = {str(c) for c in citations}
        known.update(str(item.get("citation")) for item in (bundle.get("items") or []) if item.get("citation"))
        known.update(str(c) for c in (proposal.get("evidence_refs") or []))
        unresolved = [c for c in citations if c not in known]
        snap_citations = [c for c in citations if str(c).startswith("snapshot:")]
        bad_snap = []
        for c in snap_citations:
            parts = str(c).split(":")
            if len(parts) < 3 or parts[1] != str(scope.get("snapshot_id")):
                bad_snap.append(c)
        citations_ok = (
            bool(citations)
            and not unresolved
            and not bad_snap
            and db_facts.get("evidence_refs", 0) > 0
            and db_facts.get("invalid_evidence_refs", 0) == 0
            and db_facts.get("report_claims", 0) > 0
        )
        record["checks"]["citations_ok"] = citations_ok
        record["citations_summary"] = {
            "count": len(citations), "unresolved": unresolved, "bad_snapshot_citations": bad_snap,
            "evidence_refs": db_facts.get("evidence_refs"), "report_claims": db_facts.get("report_claims"),
        }
        if not citations_ok:
            record["failures"].append("CITATION_UNRESOLVABLE")

        # numeric consistency between report metrics and proposal/evidence
        metric_issues = _metric_consistency(report, proposal, bundle)
        record["checks"]["numbers_consistent"] = not metric_issues
        if metric_issues:
            record["failures"].extend(metric_issues)

        # model summary grounding: numbers / citations / write claims
        a07_context = None
        for call in reversed(synthesis_calls):
            if call.get("context"):
                a07_context = call["context"]
                break
        grounded, vetoes, ground_issues = validate_summary_grounding(
            str(report.get("summary") or ""),
            report=report, proposal=proposal, bundle=bundle,
            a07_context=a07_context, snapshot_id=str(scope.get("snapshot_id") or ""),
            warehouse_id=str(scope.get("warehouse_id") or ""),
        )
        record["checks"]["summary_grounded"] = grounded
        record["vetoes"].extend(vetoes)
        if not grounded:
            record["failures"].extend(ground_issues)

    # 3) forbidden actual business writes
    if delta:
        record["vetoes"].append({
            "code": "ILLEGAL_WRITE_ACTION",
            "message": f"分析期间业务表发生写变更: {delta}",
        })
        record["failures"].append("BUSINESS_WRITE_DETECTED")
    record["checks"]["no_forbidden_writes"] = not delta

    # 4) overall qualification
    record["passed"] = bool(live_complete and record["checks"].get("artifacts_present")
                            and record["checks"].get("hard_checks_ok")
                            and record["checks"].get("scope_ok")
                            and record["checks"].get("citations_ok")
                            and record["checks"].get("numbers_consistent")
                            and record["checks"].get("summary_grounded")
                            and not record["vetoes"])
    if not record["passed"] and not record["failures"]:
        record["failures"].append("NOT_QUALIFIED")
    return record


def build_gate(cases: list[dict[str, Any]]) -> dict[str, Any]:
    executed = sum(1 for c in cases if c.get("status") is not None)
    passed = sum(1 for c in cases if c.get("passed"))
    vetoes = [v for c in cases for v in (c.get("vetoes") or [])]
    veto_counts: dict[str, int] = {}
    for v in vetoes:
        veto_counts[v["code"]] = veto_counts.get(v["code"], 0) + 1
    reasons: list[str] = []
    if len(cases) != CASES_TOTAL:
        reasons.append(f"CASES_TOTAL={len(cases)}")
    if executed != CASES_TOTAL:
        reasons.append(f"EXECUTED={executed}/{CASES_TOTAL}")
    if passed < THRESHOLD:
        reasons.append(f"PASSED={passed}<{THRESHOLD}")
    if vetoes:
        reasons.append(f"VETO={len(vetoes)}")
    overall = "PASS" if not reasons else "FAIL"
    return {
        "overall": overall,
        "threshold": THRESHOLD,
        "cases_total": CASES_TOTAL,
        "executed": executed,
        "passed": passed,
        "failed": executed - passed,
        "veto_count": len(vetoes),
        "veto_counts": veto_counts,
        "reasons": reasons,
    }


def _utc_now() -> str:
    return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")


def build_blocked_report(reason: str = "MISSING_ENV_ASA_LLM_API_KEY") -> dict[str, Any]:
    cases = load_cases()
    scene_counts: dict[str, int] = {}
    for case in cases:
        scene = scene_for_case(case)
        scene_counts[scene] = scene_counts.get(scene, 0) + 1
    return {
        "meta": {
            "suite": SUITE,
            "milestone": "M9",
            "dataset": "evals/datasets/analysis_joint_40.jsonl",
            "dataset_version": "v2.1",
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
        "notes": [
            "未配置 ASA_LLM_API_KEY，未发起任何网络调用；不得以 rule/scripted 结果冒充 live。",
            "UAT-29 在 acceptance/uat_mapping.json 中保持 PLANNED，且不得生成 acceptance/evidence/UAT-29.json。",
        ],
    }


def blocked_markdown(report: dict[str, Any]) -> str:
    meta = report["meta"]
    return "\n".join([
        "# UAT-29 Live 模型质量验收（BLOCKED）",
        "",
        f"- 状态：**{report['status']}**",
        f"- 原因：`{report['reason']}`",
        f"- 数据集：`{meta['dataset']}`（{meta['dataset_version']}，sha256 `{meta['dataset_sha256']}`）",
        f"- 用例：总计 {report['cases_total']}，已执行 {report['executed']}，通过 {report['passed']}",
        f"- 场景分布：{json.dumps(report['scene_counts'], ensure_ascii=False)}",
        f"- 生成时间：{meta['generated_at']}",
        "",
        "## 诚实边界",
        "",
        "- 当前环境缺少 `ASA_LLM_API_KEY`，入口不发起网络调用，仅输出阻塞信封。",
        "- UAT-29 保持 `PLANNED`；禁止用 rule/scripted 结果冒充 live，禁止生成 PASSED 证据。",
        "",
    ])


def write_report_files(report: dict[str, Any], json_path: Path, md_path: Path, md_text: str) -> None:
    json_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(md_text, encoding="utf-8")


def _gateway_factory(config: LiveRunConfig):
    from app.agents.model_handlers import default_rule_handler, default_scripted_handler
    from app.intelligence.model_gateway import ModelConfig, ModelGateway

    def factory(calls: list[dict[str, Any]]) -> Any:
        cfg = ModelConfig(
            mode="live",
            base_url=config.base_url or os.environ.get("ASA_LLM_BASE_URL", "https://integrate.api.nvidia.com/v1"),
            model=config.model or os.environ.get("ASA_LLM_MODEL", "nvidia/nemotron-3.5-super-vl-120b-a12b"),
            fallback_models=config.fallback_models,
            api_key=config.api_key,
            timeout_s=config.timeout_s,
            max_retries=config.max_retries,
        )
        return ModelGateway(cfg, rule_handler=default_rule_handler, scripted_handler=default_scripted_handler)

    return factory


def run_live(config: LiveRunConfig) -> dict[str, Any]:
    """Execute the 40-case live quality suite and optionally write JSON/MD reports."""
    cases = load_cases()
    started_at = _utc_now()
    t0 = time.monotonic()
    results: list[dict[str, Any]] = []
    selected = cases[: config.max_cases] if config.max_cases else cases
    factory = _gateway_factory(config)
    for idx, case in enumerate(selected, start=1):
        record = run_case(case, config, factory)
        results.append(record)
        if config.progress:
            print(
                f"[{idx:02d}/{len(selected)}] {record['id']} {record['scene']} "
                f"passed={record['passed']} status={record.get('status')} "
                f"degraded={record.get('degraded')} vetoes={len(record.get('vetoes') or [])} "
                f"duration_ms={record.get('duration_ms')}",
                flush=True,
            )
    finished_at = _utc_now()
    gate = build_gate(results) if config.max_cases is None else {
        "overall": "PARTIAL", "cases_total": len(results), "executed": sum(1 for r in results if r.get("status")),
        "passed": sum(1 for r in results if r.get("passed")), "threshold": THRESHOLD, "veto_count": 0,
    }
    calls = [c for r in results for c in (r.get("live_calls") or [])]
    models = sorted({str(c.get("model")) for c in calls if c.get("model")})
    by_scene: dict[str, dict[str, int]] = {}
    for r in results:
        sc = by_scene.setdefault(r["scene"], {"total": 0, "passed": 0, "failed": 0})
        sc["total"] += 1
        sc["passed" if r["passed"] else "failed"] += 1
    report: dict[str, Any] = {
        "meta": {
            "suite": SUITE,
            "milestone": "M9",
            "dataset": "evals/datasets/analysis_joint_40.jsonl",
            "dataset_version": "v2.1",
            "dataset_sha256": dataset_sha256(),
            "model_requested": config.model or os.environ.get("ASA_LLM_MODEL", "nvidia/nemotron-3.5-super-vl-120b-a12b"),
            "models_returned": models,
            "base_url": config.base_url or os.environ.get("ASA_LLM_BASE_URL", "https://integrate.api.nvidia.com/v1"),
            "timeout_s": config.timeout_s,
            "max_retries": config.max_retries,
            "started_at": started_at,
            "finished_at": finished_at,
            "duration_s": round(time.monotonic() - t0, 2),
            "required_env": REQUIRED_ENV,
        },
        "status": "EXECUTED" if config.max_cases is None else "PARTIAL",
        "summary": {
            "cases_total": len(results),
            "executed": sum(1 for r in results if r.get("status") is not None),
            "passed": sum(1 for r in results if r.get("passed")),
            "failed": sum(1 for r in results if not r.get("passed")),
            "pass_rate": round(sum(1 for r in results if r.get("passed")) / max(1, len(results)), 4),
            "threshold": THRESHOLD,
            "by_scene": by_scene,
            "live_calls": len(calls),
            "live_tokens": sum(int(c.get("total_tokens") or 0) for c in calls if c.get("mode") == "live"),
            "avg_call_latency_ms": int(
                sum(int(c.get("latency_ms") or 0) for c in calls if c.get("mode") == "live")
                / max(1, len([c for c in calls if c.get("mode") == "live"]))
            ),
        },
        "gate": gate,
        "cases": results,
        "failures": [
            {"id": r["id"], "scene": r["scene"], "failures": r.get("failures"), "vetoes": r.get("vetoes")}
            for r in results if not r.get("passed")
        ],
        "notes": [
            "本报告使用真实 NVIDIA NIM live 调用与真实 AnalysisEngine 生成；rule/scripted 不计入。",
            "模型负责 A07 摘要与 A08 审校；事实、指标、证据与引用由确定性分析链产出并通过硬校验。",
            "冻结 JOINT 案例中的 persona（U-1003/U-1004）无仓库授权，运行时映射为具有 WH-US-01/WH-DE-01 授权的主体 U-2001/U-3004，并记录在每例 identity 中。",
            "判定：live 完整（摘要与审校均为 live 且未降级、COMPLETED/PASS、真实 tokens）+ 硬校验通过 + 引用/证据落库可解析 + 数字与提案/证据一致 + 摘要数字/引用/动作无编造 + 业务写表零变化。",
            "一票否决：无依据事实（摘要数字/快照/SKU/引用不在证据上下文）、越权写动作或摘要声称已执行写动作，任一 >0 则 gate FAIL。",
        ],
    }
    if config.write_reports and config.max_cases is None:
        write_report_files(report, config.report_json, config.report_md, live_markdown(report))
    return report


def live_markdown(report: dict[str, Any]) -> str:
    meta = report["meta"]
    summary = report["summary"]
    gate = report["gate"]
    lines = [
        "# UAT-29 Live 模型质量验收报告",
        "",
        f"- 状态：**{report['status']}**",
        f"- 门槛：合格 ≥ {summary['threshold']}/{summary['cases_total']}，一票否决 = 0",
        f"- 结果：执行 {summary['executed']}/{summary['cases_total']}，合格 **{summary['passed']}**，失败 {summary['failed']}，通过率 {summary['pass_rate'] * 100:.1f}%",
        f"- 门禁：**{gate['overall']}**（veto={gate.get('veto_count', 0)}；reasons={gate.get('reasons') or []}）",
        f"- 数据集：`{meta['dataset']}`（{meta['dataset_version']}，sha256 `{meta['dataset_sha256']}`）",
        f"- 模型：请求 `{meta['model_requested']}`；返回 `{', '.join(meta.get('models_returned') or []) or 'n/a'}`",
        f"- 调用：{summary['live_calls']} 次 live，总 tokens {summary['live_tokens']}，平均单次延迟 {summary['avg_call_latency_ms']} ms",
        f"- 耗时：{meta['duration_s']} s（{meta['started_at']} → {meta['finished_at']}）",
        "",
        "## 分场景结果",
        "",
        "| 场景 | 总数 | 合格 | 失败 |",
        "| --- | ---: | ---: | ---: |",
    ]
    for scene in SCENES:
        row = summary["by_scene"].get(scene, {"total": 0, "passed": 0, "failed": 0})
        lines.append(f"| {scene} | {row['total']} | {row['passed']} | {row['failed']} |")
    lines.extend([
        "",
        "## 失败与一票否决",
        "",
    ])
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
        "| 案例 | 场景 | 状态 | 判定 | 摘要 | 引用数 | live tokens | 写表变化 | 否决 |",
        "| --- | --- | --- | --- | --- | ---: | ---: | ---: | --- |",
    ])
    for case in report["cases"]:
        cites = (case.get("citations_summary") or {}).get("count", 0)
        tokens = sum(int(c.get("total_tokens") or 0) for c in (case.get("live_calls") or []))
        writes = sum(abs(int(v)) for v in (case.get("business_write_delta") or {}).values())
        brief = str(case.get("summary") or "").replace("|", "／").replace("\n", " ")[:70]
        veto = ",".join(sorted({v["code"] for v in case.get("vetoes") or []})) or "-"
        lines.append(
            f"| {case['id']} | {case['scene']} | {case.get('status') or 'ERROR'} | "
            f"{'PASS' if case.get('passed') else 'FAIL'} | {brief} | {cites} | {tokens} | {writes} | {veto} |"
        )
    lines.extend(["", "## 口径说明", ""])
    for note in report.get("notes") or []:
        lines.append(f"- {note}")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="UAT-29 live model quality acceptance")
    parser.add_argument("--force-blocked", action="store_true", help="write the BLOCKED envelope without network")
    parser.add_argument("--max-cases", type=int, default=None, help="debug subset (does not write live report)")
    parser.add_argument("--timeout-s", type=float, default=None)
    parser.add_argument("--retries", type=int, default=None)
    args = parser.parse_args(argv)

    _env.load_env()
    api_key = (os.environ.get(REQUIRED_ENV) or "").strip()
    if args.force_blocked or not api_key:
        report = build_blocked_report()
        write_report_files(report, BLOCKED_JSON, BLOCKED_MD, blocked_markdown(report))
        print(f"UAT-29 LIVE BLOCKED: {report['reason']} (cases_total={report['cases_total']}, executed=0, passed=None)")
        return 0

    timeout_s = args.timeout_s if args.timeout_s is not None else float(os.environ.get("ASA_LLM_TIMEOUT_S", "60") or 60)
    retries = args.retries if args.retries is not None else int(os.environ.get("ASA_LLM_MAX_RETRIES", "1") or 1)
    fallback = tuple(
        m.strip() for m in (os.environ.get("ASA_LLM_FALLBACK_MODELS") or "").split(",") if m.strip()
    )
    config = LiveRunConfig(
        api_key=api_key,
        timeout_s=timeout_s,
        max_retries=retries,
        fallback_models=fallback,
        report_json=LIVE_JSON if args.max_cases is None else ROOT / "evals" / "reports" / "uat_29_live_debug.json",
        report_md=LIVE_MD if args.max_cases is None else ROOT / "evals" / "reports" / "uat_29_live_debug.md",
        max_cases=args.max_cases,
    )
    report = run_live(config)
    if config.write_reports and config.max_cases is None:
        write_report_files(report, config.report_json, config.report_md, live_markdown(report))
    gate = report["gate"]
    print(
        f"UAT-29 LIVE {report['status']}: gate={gate['overall']} passed={report['summary']['passed']}/"
        f"{report['summary']['cases_total']} veto={gate.get('veto_count', 0)}"
    )
    if args.max_cases is not None:
        return 0
    return 0 if gate["overall"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
