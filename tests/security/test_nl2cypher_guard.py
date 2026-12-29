# -*- coding: utf-8 -*-
"""M8 security: NL2Cypher rejects writes/procedures/hops/scope attacks and audits attempts."""
from __future__ import annotations

from app.query.nl2cypher import NL2CypherService, QueryContext


class _Reader:
    def __init__(self):
        self.calls = []

    def read(self, cypher, params, timeout_s=None):
        self.calls.append((cypher, params))
        return {"rows": [], "truncated": False}


def _ctx(**kw):
    base = dict(tenant_id="TNT-000001", env_id="ENV-000001", snapshot_id="SNP-000001",
                user_id="U-1003", trace_id="TRACE-GUARD")
    base.update(kw)
    return QueryContext(**base)


def test_guard_blocks_write_and_procedure_and_never_touches_reader():
    reader = _Reader()
    svc = NL2CypherService(database="asa_intel_test", reader=reader)
    out = svc.run("CALL dbms.components() 查询 SKU-1001", _ctx())
    assert out["status"] == "REJECTED" and out["error_code"] == "CYPHER_FUNCTION_NOT_ALLOWED"
    out = svc.run("SKU-1001 写入 CREATE 节点", _ctx())
    assert out["status"] == "REJECTED" and out["error_code"] == "CYPHER_WRITE_FORBIDDEN"
    assert reader.calls == []


def test_compiled_query_never_contains_raw_user_values_and_uses_limit(monkeypatch):
    import app.query.nl2cypher as nl2cypher_mod
    monkeypatch.setattr(nl2cypher_mod, "_check_snapshot_scope", lambda database, ctx: None)
    reader = _Reader()
    svc = NL2CypherService(database="asa_intel_test", reader=reader)
    out = svc.run("查询 SKU-1001 的供应商", _ctx())
    # Reader returns no rows -> NO_PATH_FOUND, but compiled query/params were safely parameterized.
    assert out["status"] == "REJECTED" and out["error_code"] == "NO_PATH_FOUND"
    assert len(reader.calls) == 1
    cypher, params = reader.calls[0]
    assert "SKU-1001" not in cypher and "$anchor_key" in cypher and "SUPPLIED_BY" in cypher
    assert params["anchor_key"] == "SKU:SKU-1001" and params["limit"] == 10