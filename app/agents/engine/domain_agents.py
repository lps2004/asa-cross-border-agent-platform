# -*- coding: utf-8 -*-
"""专域 Agent 与联合提案 mixin（从 engine.py 机械拆出，行为不变）。"""
from __future__ import annotations

import threading
from typing import Any
from app.agents.artifacts import validate_artifact
from app.agents.dag import (
    ANALYSIS_BUDGET,
    ANALYSIS_ROLES,
    DB_ROLE_BY_CODE,
    SCENE_ACTIVE_ROLES,
    build_dag,
    build_replan_dag,
)
from app.agents.domain_handlers import DOMAIN_ANALYZERS
from app.infrastructure.util import canonical_json, make_id, now_db, sha256_hex
from app.agents.engine.constants import _DOMAIN_ROLE_CODE


class DomainAgentsMixin:
    def _run_domain(self, state: dict[str, Any], node_id: str, domain: str) -> dict[str, Any]:
        request = state["request"]
        analysis_id = state["analysis_id"]
        snapshot = state["snapshot"]
        role_code = _DOMAIN_ROLE_CODE[domain]
        role_name = DB_ROLE_BY_CODE[role_code]
        now = now_db()
        self._start_node(analysis_id, node_id, now)
        self._log_message(state, "coordinator", role_name, "task_started", {"role": role_name}, now)
        analyzer = DOMAIN_ANALYZERS[domain]
        res = analyzer(
            request.warehouse_id, request.as_of,
            snapshot_id=str(snapshot["snapshot_id"]),
        )
        validate_artifact("PROPOSAL_BRIEF", {
            "action": domain, "domain": domain,
            "target": {"warehouse_id": request.warehouse_id, "sku_ids": list(request.sku_ids)},
            "params": {"status": res["status"], "metrics": res["metrics"], "facts": res["facts"]},
            "calc_id": "CALC-" + role_code + "-" + analysis_id[-8:],
            "policy_version": f"M6-{domain.upper()}-v1",
            "snapshot_version": int(snapshot["version"]), "snapshot_hash": str(snapshot["hash"]),
            "expected_payload_hash": "0" * 64,
            "evidence_refs": list(res["citations"]),
        })
        payload_hash = sha256_hex(canonical_json({
            "action": domain, "domain": domain, "warehouse_id": request.warehouse_id,
            "params": {"status": res["status"], "metrics": res["metrics"], "facts": res["facts"]},
        }))
        proposal = {
            "action": domain, "domain": domain,
            "target": {"warehouse_id": request.warehouse_id, "sku_ids": list(request.sku_ids)},
            "params": {"status": res["status"], "metrics": res["metrics"], "facts": res["facts"]},
            "calc_id": "CALC-" + role_code + "-" + analysis_id[-8:],
            "policy_version": f"M6-{domain.upper()}-v1",
            "snapshot_version": int(snapshot["version"]),
            "snapshot_hash": str(snapshot["hash"]),
            "expected_payload_hash": payload_hash,
            "evidence_refs": list(res["citations"]),
        }
        rec = self._persist_artifact(state, "PROPOSAL_BRIEF", role_name, proposal, now)
        ev_items = [{
            "type": "METRIC", "source_id": c, "source_version": "v1",
            "citation": c, "summary": f"{role_name} 领域规则引用", "payload": {},
        } for c in res["citations"]]
        ev_map = self._persist_evidence_refs(state, "NODE", node_id, ev_items, now)
        with state.setdefault("state_lock", threading.RLock()):
            state["citation_to_evidence"].update(ev_map)
        domain_summary = (
            f"{request.warehouse_id} {domain} 域规则状态 {res['status']}："
            + ("；".join(str(f) for f in (res.get("facts") or [])[:2]) or "无规则事实")
        )
        self._run_domain_insight(
            state, role_code=role_code, domain=domain, scene=request.scene,
            base_summary=domain_summary,
            rule_result={
                "action": domain,
                "domain": domain,
                "status": res["status"],
                "metrics": list(res.get("metrics") or []),
                "facts": list(res.get("facts") or []),
            },
            citations=res.get("citations") or [],
            proposal_artifact_id=rec["artifact_id"],
        )
        self._finish_node(node_id, result_digest=rec["digest"])
        self._log_message(
            state, role_name, "synthesis", "proposal_ready",
            {"artifact_id": rec["artifact_id"], "calc_id": proposal["calc_id"],
             "domain": domain, "status": res["status"]}, now,
        )
        return rec

    def _run_joint_proposal(
        self, state: dict[str, Any], replenishment_rec: dict[str, Any], domain_recs: list[dict[str, Any]],
    ) -> dict[str, Any]:
        request = state["request"]
        analysis_id = state["analysis_id"]
        snapshot = state["snapshot"]
        now = now_db()
        metrics: list[dict[str, Any]] = []
        facts: list[str] = []
        citations: list[str] = []
        status = "OK"
        for rec in domain_recs:
            params = rec["payload"].get("params") or {}
            metrics.extend(params.get("metrics") or [])
            facts.extend(params.get("facts") or [])
            if params.get("status") != "OK":
                status = "BLOCKED"
            for c in rec["payload"].get("evidence_refs") or []:
                if c not in citations:
                    citations.append(c)
        replenishment = replenishment_rec.get("payload") or {}
        if replenishment.get("action") == "replenishment":
            suggestions = (replenishment.get("params") or {}).get("suggestions") or []
            for c in replenishment.get("evidence_refs") or []:
                if c not in citations:
                    citations.append(c)
            facts.insert(0, f"补货建议 {len(suggestions)} 个 SKU，预计成本 "
                            f"{(replenishment.get('params') or {}).get('total_cost_cents', 0)} 分。")
        else:
            status = "BLOCKED"
        if not citations:
            for item in state["artifacts"]:
                if item["kind"] == "EVIDENCE_BUNDLE":
                    for it in (item.get("payload") or {}).get("items") or []:
                        if it.get("citation") and it["citation"] not in citations:
                            citations.append(it["citation"])
        params = {"status": status, "metrics": metrics, "facts": facts}
        proposal = {
            "action": "joint", "domain": "joint",
            "target": {"warehouse_id": request.warehouse_id,
                       "sku_ids": list((replenishment.get("target") or {}).get("sku_ids") or request.sku_ids)},
            "params": params,
            "calc_id": "CALC-JOINT-" + analysis_id[-8:],
            "policy_version": "M6-JOINT-v1",
            "snapshot_version": int(snapshot["version"]),
            "snapshot_hash": str(snapshot["hash"]),
            "expected_payload_hash": sha256_hex(canonical_json({
                "action": "joint", "warehouse_id": request.warehouse_id, "params": params,
            })),
            "evidence_refs": citations,
        }
        return self._persist_artifact(state, "PROPOSAL_BRIEF", "synthesis", proposal, now)
