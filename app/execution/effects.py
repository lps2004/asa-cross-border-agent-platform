# -*- coding: utf-8 -*-
"""M6 effect observation records: PENDING_DATA until real observation data exists."""
from __future__ import annotations

from typing import Any
import time

from app.domain.errors import AppError, ErrorCode
from app.governance.audit import append_intel_audit
from app.infrastructure.db import business_connect
from app.infrastructure.util import canonical_json, make_id, now_db


class EffectRecordService:
    def __init__(self, database: str | None = None):
        self.database = database

    def _conn(self, autocommit: bool = True):
        return business_connect("intel", self.database, autocommit=autocommit, dict_cursor=True)

    @staticmethod
    def _decode(row: dict[str, Any]) -> dict[str, Any]:
        import json
        out = dict(row)
        for key in ("baseline_json", "window_json", "observed_json", "confounders_json"):
            value = out.get(key)
            if isinstance(value, str):
                out[key] = json.loads(value)
        return out

    @staticmethod
    def _validate_observed(observed: Any) -> dict[str, Any] | None:
        if observed is None:
            return None
        if not isinstance(observed, dict) or "value" not in observed:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "observed must include measured value")
        return observed

    def create(
        self, *, tenant_id: str, env_id: str, metric_key: str, baseline: dict[str, Any],
        window: dict[str, Any], confounders: Any, observed: dict[str, Any] | None = None,
        proposal_id: str | None = None, change_id: str | None = None,
        actor: str = "system", trace_id: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(metric_key, str) or not metric_key.strip():
            raise AppError(ErrorCode.INVALID_ARGUMENT, "metric_key is required")
        if not isinstance(baseline, dict) or not isinstance(window, dict):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "baseline/window must be objects")
        if not isinstance(confounders, (dict, list)):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "confounders must be object or list")
        obs = self._validate_observed(observed)
        status = "OBSERVED" if obs is not None else "PENDING_DATA"
        effect_id = make_id("EFF-", tenant_id, env_id, metric_key, proposal_id or "", change_id or "", time.time_ns())
        now = now_db()
        conn = self._conn(autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO effect_records (effect_id, tenant_id, env_id, proposal_id, change_id, metric_key, "
                    "baseline_json, window_json, observed_json, confounders_json, status, created_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (effect_id, tenant_id, env_id, proposal_id, change_id, metric_key,
                     canonical_json(baseline), canonical_json(window),
                     canonical_json(obs) if obs is not None else None,
                     canonical_json(confounders), status, now),
                )
                append_intel_audit(
                    conn, actor=actor, action="effect_record_create", target=effect_id,
                    detail={"tenant_id": tenant_id, "env_id": env_id, "metric_key": metric_key,
                            "status": status, "proposal_id": proposal_id, "change_id": change_id,
                            "trace_id": trace_id},
                    role_code="system", trace_id=trace_id,
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return self.get(effect_id, tenant_id=tenant_id, env_id=env_id)

    def get(self, effect_id: str, *, tenant_id: str, env_id: str) -> dict[str, Any]:
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM effect_records WHERE effect_id=%s AND tenant_id=%s AND env_id=%s",
                    (effect_id, tenant_id, env_id),
                )
                row = cur.fetchone()
                if not row:
                    raise AppError(ErrorCode.OBJECT_NOT_FOUND, "effect record not found in scope")
                return self._decode(row)
        finally:
            conn.close()

    def observe(
        self, effect_id: str, *, tenant_id: str, env_id: str, observed: dict[str, Any],
        actor: str = "system", trace_id: str | None = None,
    ) -> dict[str, Any]:
        """Attach a genuine observed measurement; never fabricate when data is missing."""
        obs = self._validate_observed(observed)
        if obs is None:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "observed data is required to complete effect record")
        current = self.get(effect_id, tenant_id=tenant_id, env_id=env_id)
        if current["status"] == "OBSERVED":
            if current.get("observed_json") == obs:
                return current
            raise AppError(ErrorCode.INVALID_ARGUMENT, "observed effect record is immutable")
        now = now_db()
        conn = self._conn(autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE effect_records SET status='OBSERVED', observed_json=%s "
                    "WHERE effect_id=%s AND tenant_id=%s AND env_id=%s AND status='PENDING_DATA'",
                    (canonical_json(obs), effect_id, tenant_id, env_id),
                )
                if cur.rowcount != 1:
                    raise AppError(ErrorCode.INVALID_ARGUMENT, "effect record cannot transition to OBSERVED")
                append_intel_audit(
                    conn, actor=actor, action="effect_record_observe", target=effect_id,
                    detail={"tenant_id": tenant_id, "env_id": env_id, "metric_key": current["metric_key"],
                            "status": "OBSERVED", "trace_id": trace_id},
                    role_code="system", trace_id=trace_id,
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return self.get(effect_id, tenant_id=tenant_id, env_id=env_id)