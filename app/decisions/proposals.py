# -*- coding: utf-8 -*-
"""M6 candidate proposal comparison on one immutable snapshot with version history."""
from __future__ import annotations

from typing import Any

from app.domain.errors import AppError, ErrorCode
from app.governance.audit import append_intel_audit
from app.infrastructure.db import business_connect
from app.infrastructure.util import canonical_json, make_id, now_db, sha256_hex

ALLOWED_ACTIONS = (
    "create_purchase_order_draft", "create_shipping_order", "create_internal_ticket",
    "refund", "address_change",
)


def _candidate(c: Any, idx: int) -> dict[str, Any]:
    if not isinstance(c, dict):
        raise AppError(ErrorCode.INVALID_ARGUMENT, f"candidate[{idx}] must be an object")
    for key in ("hypothesis", "alternative", "cost_cents", "risk"):
        if key not in c:
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"candidate[{idx}] missing {key}")
    cost = c["cost_cents"]
    if not isinstance(cost, int) or isinstance(cost, bool) or cost < 0:
        raise AppError(ErrorCode.INVALID_ARGUMENT, f"candidate[{idx}].cost_cents must be >= 0 integer")
    refs = c.get("evidence_refs") or []
    if not isinstance(refs, list) or any(not isinstance(r, str) or not r for r in refs):
        raise AppError(ErrorCode.INVALID_ARGUMENT, f"candidate[{idx}].evidence_refs must be strings")
    return {
        "candidate_id": str(c.get("candidate_id") or f"C{idx + 1}"),
        "hypothesis": str(c["hypothesis"]),
        "alternative": str(c["alternative"]),
        "cost_cents": int(cost),
        "risk": str(c["risk"]),
        "non_executable_reason": (
            None if c.get("non_executable_reason") in (None, "") else str(c["non_executable_reason"])
        ),
        "evidence_refs": list(refs),
    }


def _payload_hash(action: str, target: dict[str, Any], params: dict[str, Any], snapshot_id: str) -> str:
    return sha256_hex(canonical_json({
        "action": action, "target": target, "params": params, "snapshot_id": snapshot_id,
    }))


class ProposalService:
    def __init__(self, database: str | None = None):
        self.database = database

    def _conn(self, autocommit: bool = True):
        return business_connect("intel", self.database, autocommit=autocommit, dict_cursor=True)

    @staticmethod
    def _decode(row: dict[str, Any]) -> dict[str, Any]:
        out = dict(row)
        import json
        for key in ("target_json", "params_json", "evidence_json"):
            value = out.get(key)
            if isinstance(value, str):
                out[key] = json.loads(value)
        return out

    def _snapshot(self, cur, snapshot_id: str, tenant_id: str, env_id: str) -> dict[str, Any]:
        cur.execute(
            "SELECT snapshot_id, tenant_id, env_id, status, version FROM analysis_snapshots WHERE snapshot_id=%s",
            (snapshot_id,),
        )
        snap = cur.fetchone()
        if not snap or snap["tenant_id"] != tenant_id or snap["env_id"] != env_id:
            raise AppError(ErrorCode.SNAPSHOT_CONFLICT, "snapshot not found in tenant/env scope")
        if snap["status"] != "READY":
            raise AppError(ErrorCode.SNAPSHOT_CONFLICT, "proposal comparison requires READY snapshot")
        return dict(snap)

    def create_candidate_comparison(
        self, *, tenant_id: str, env_id: str, snapshot_id: str, candidates: list[dict[str, Any]],
        analysis_id: str | None = None, action: str = "create_purchase_order_draft",
        target: dict[str, Any] | None = None, actor: str = "system",
        trace_id: str | None = None,
    ) -> dict[str, Any]:
        if action not in ALLOWED_ACTIONS:
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"unsupported proposal action: {action}")
        if not isinstance(candidates, list) or len(candidates) < 2:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "candidate comparison requires at least two candidates")
        normalized = [_candidate(c, i) for i, c in enumerate(candidates)]
        ids = [c["candidate_id"] for c in normalized]
        if len(set(ids)) != len(ids):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "duplicate candidate_id")
        for c in candidates:
            cid_snapshot = c.get("snapshot_id")
            if cid_snapshot is not None and cid_snapshot != snapshot_id:
                raise AppError(ErrorCode.SNAPSHOT_CONFLICT, "cross-snapshot candidate comparison rejected")
        target_obj = dict(target or {})
        params = {"kind": "candidate_comparison", "snapshot_id": snapshot_id, "candidates": normalized}
        evidence = {"refs": sorted({ref for c in normalized for ref in c["evidence_refs"]})}
        digest = _payload_hash(action, target_obj, params, snapshot_id)
        proposal_id = make_id("PRP-", tenant_id, env_id, snapshot_id, digest)
        now = now_db()
        conn = self._conn(autocommit=False)
        try:
            with conn.cursor() as cur:
                self._snapshot(cur, snapshot_id, tenant_id, env_id)
                cur.execute(
                    "SELECT * FROM proposals WHERE proposal_id=%s AND version=1", (proposal_id,)
                )
                existing = cur.fetchone()
                if existing:
                    conn.rollback()
                    return self._decode(existing)
                cur.execute(
                    "INSERT INTO proposals (proposal_id, version, tenant_id, env_id, analysis_id, action, "
                    "target_json, params_json, evidence_json, payload_hash, snapshot_id, status, created_at) "
                    "VALUES (%s,1,%s,%s,%s,%s,%s,%s,%s,%s,%s,'DRAFT',%s)",
                    (proposal_id, tenant_id, env_id, analysis_id, action, canonical_json(target_obj),
                     canonical_json(params), canonical_json(evidence), digest, snapshot_id, now),
                )
                append_intel_audit(
                    conn, actor=actor, action="proposal_candidate_create", target=proposal_id,
                    detail={"tenant_id": tenant_id, "env_id": env_id, "snapshot_id": snapshot_id,
                            "candidate_count": len(normalized), "payload_hash": digest, "trace_id": trace_id},
                    role_code="system", trace_id=trace_id,
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return self.get(proposal_id, tenant_id=tenant_id, env_id=env_id)

    def get(self, proposal_id: str, *, tenant_id: str, env_id: str, version: int | None = None) -> dict[str, Any]:
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                if version is None:
                    cur.execute(
                        "SELECT * FROM proposals WHERE proposal_id=%s AND tenant_id=%s AND env_id=%s "
                        "ORDER BY version DESC LIMIT 1",
                        (proposal_id, tenant_id, env_id),
                    )
                else:
                    cur.execute(
                        "SELECT * FROM proposals WHERE proposal_id=%s AND tenant_id=%s AND env_id=%s AND version=%s",
                        (proposal_id, tenant_id, env_id, version),
                    )
                row = cur.fetchone()
                if not row:
                    raise AppError(ErrorCode.OBJECT_NOT_FOUND, "proposal not found in scope")
                return self._decode(row)
        finally:
            conn.close()

    def list_versions(self, proposal_id: str, *, tenant_id: str, env_id: str) -> list[dict[str, Any]]:
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM proposals WHERE proposal_id=%s AND tenant_id=%s AND env_id=%s ORDER BY version",
                    (proposal_id, tenant_id, env_id),
                )
                return [self._decode(r) for r in cur.fetchall()]
        finally:
            conn.close()

    def revise(
        self, proposal_id: str, *, tenant_id: str, env_id: str, snapshot_id: str | None = None,
        candidates: list[dict[str, Any]] | None = None, target: dict[str, Any] | None = None,
        selected_candidate_id: str | None = None, action: str | None = None,
        actor: str = "system", trace_id: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Create a new version and supersede the old one; identical payload is idempotent."""
        latest = self.get(proposal_id, tenant_id=tenant_id, env_id=env_id)
        if snapshot_id is not None and snapshot_id != latest["snapshot_id"]:
            raise AppError(ErrorCode.SNAPSHOT_CONFLICT, "cross-snapshot proposal revision rejected")
        snapshot_id = latest["snapshot_id"]
        if not snapshot_id:
            raise AppError(ErrorCode.SNAPSHOT_CONFLICT, "proposal has no snapshot")
        new_action = action or latest["action"]
        if new_action not in ALLOWED_ACTIONS:
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"unsupported proposal action: {new_action}")
        new_target = dict(target) if target is not None else dict(latest["target_json"])
        params = dict(latest["params_json"])
        if candidates is not None:
            if not isinstance(candidates, list) or len(candidates) < 2:
                raise AppError(ErrorCode.INVALID_ARGUMENT, "candidate comparison requires at least two candidates")
            normalized = [_candidate(c, i) for i, c in enumerate(candidates)]
            for c in candidates:
                cid_snapshot = c.get("snapshot_id")
                if cid_snapshot is not None and cid_snapshot != snapshot_id:
                    raise AppError(ErrorCode.SNAPSHOT_CONFLICT, "cross-snapshot candidate comparison rejected")
            params["candidates"] = normalized
            params["snapshot_id"] = snapshot_id
        if selected_candidate_id is not None:
            ids = {c["candidate_id"] for c in params.get("candidates") or []}
            if selected_candidate_id not in ids:
                raise AppError(ErrorCode.INVALID_ARGUMENT, "unknown selected_candidate_id")
            params["selected_candidate_id"] = selected_candidate_id
        digest = _payload_hash(new_action, new_target, params, snapshot_id)
        if digest == latest["payload_hash"]:
            return latest, False
        evidence = {"refs": sorted({
            ref for c in params.get("candidates") or [] for ref in (c.get("evidence_refs") or [])
        })}
        new_version = int(latest["version"]) + 1
        now = now_db()
        conn = self._conn(autocommit=False)
        try:
            with conn.cursor() as cur:
                self._snapshot(cur, snapshot_id, tenant_id, env_id)
                cur.execute(
                    "UPDATE proposals SET status='SUPERSEDED' WHERE proposal_id=%s AND version=%s "
                    "AND tenant_id=%s AND env_id=%s",
                    (proposal_id, latest["version"], tenant_id, env_id),
                )
                cur.execute(
                    "INSERT INTO proposals (proposal_id, version, tenant_id, env_id, analysis_id, action, "
                    "target_json, params_json, evidence_json, payload_hash, snapshot_id, status, created_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'DRAFT',%s)",
                    (proposal_id, new_version, tenant_id, env_id, latest.get("analysis_id"), new_action,
                     canonical_json(new_target), canonical_json(params), canonical_json(evidence),
                     digest, snapshot_id, now),
                )
                append_intel_audit(
                    conn, actor=actor, action="proposal_candidate_revise", target=proposal_id,
                    detail={"tenant_id": tenant_id, "env_id": env_id, "snapshot_id": snapshot_id,
                            "old_version": latest["version"], "new_version": new_version,
                            "new_payload_hash": digest, "trace_id": trace_id},
                    role_code="system", trace_id=trace_id,
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return self.get(proposal_id, tenant_id=tenant_id, env_id=env_id), True