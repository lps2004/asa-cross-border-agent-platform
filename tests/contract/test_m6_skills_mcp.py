# -*- coding: utf-8 -*-
"""M6 contract: versioned skill manifests + MCP tool schemas."""
from __future__ import annotations

import pytest

from app.domain.errors import AppError, ErrorCode
from app.mcp import MCP_TOOL_SPECS, MCPServer
from app.skills import (
    BUILTIN_SKILLS, list_skills, load_skill, register_skill, sync_builtin_skills,
)
from app.skills.registry import REQUIRED_MANIFEST_FIELDS, manifest_hash


def test_six_builtin_skills_are_complete_versioned_and_hash_recomputable(m3_db):
    assert len(BUILTIN_SKILLS) == 6
    expected_ids = {
        "replenishment", "fulfillment", "voc", "contribution",
        "proposal_synthesis", "review_audit",
    }
    assert {m["skill_id"] for m in BUILTIN_SKILLS} == expected_ids
    for manifest in BUILTIN_SKILLS:
        assert set(REQUIRED_MANIFEST_FIELDS) <= set(manifest)
        assert manifest["version"] == "1.0.0"
        assert manifest["allowed_tools"] and manifest["eval_samples"]
        assert len(manifest_hash(manifest)) == 64
    registered = sync_builtin_skills(m3_db)
    assert len(registered) == 6
    active = list_skills(m3_db)
    assert {r["skill_id"] for r in active} == expected_ids
    for manifest in BUILTIN_SKILLS:
        loaded = load_skill(m3_db, manifest["skill_id"])
        assert loaded["status"] == "ACTIVE"
        assert loaded["hash"] == manifest_hash(manifest)
        assert loaded["manifest_json"]["steps"] == manifest["steps"]
        # lookup by name also works and is read-only manifest data
        assert load_skill(m3_db, manifest["name"])["skill_id"] == manifest["skill_id"]


def test_skill_version_content_immutable_and_new_version_retires_old(m3_db):
    sync_builtin_skills(m3_db)
    base = dict(next(m for m in BUILTIN_SKILLS if m["skill_id"] == "replenishment"))
    changed_same_version = dict(base, steps=list(base["steps"]) + ["新增未发布步骤"])
    with pytest.raises(AppError) as exc:
        register_skill(m3_db, changed_same_version)
    assert exc.value.code == ErrorCode.KNOWLEDGE_VERSION_CONFLICT

    v2 = dict(base, version="2.0.0", steps=list(base["steps"]) + ["人工确认后才生成提案"])
    row = register_skill(m3_db, v2)
    assert row["version"] == "2.0.0" and row["hash"] == manifest_hash(v2)
    current = load_skill(m3_db, "replenishment")
    assert current["version"] == "2.0.0" and current["manifest_json"]["steps"] == v2["steps"]
    all_rows = list_skills(m3_db, include_retired=True)
    replen = [(r["version"], r["status"]) for r in all_rows if r["skill_id"] == "replenishment"]
    assert ("1.0.0", "RETIRED") in replen and ("2.0.0", "ACTIVE") in replen
    # idempotent re-register same v2 content
    assert register_skill(m3_db, v2)["hash"] == row["hash"]
    with pytest.raises(AppError) as exc:
        register_skill(m3_db, {"skill_id": "x", "version": "1.0.0"})
    assert exc.value.code == ErrorCode.INVALID_ARGUMENT


def test_mcp_contract_specs_and_endpoint_metadata(m3_db):
    assert [s.tool_name for s in MCP_TOOL_SPECS] == ["knowledge.search", "graph.query"]
    names = {s.tool_name: s for s in MCP_TOOL_SPECS}
    assert names["knowledge.search"].schema["required"] == ["query"]
    assert names["graph.query"].schema["required"] == ["query"]
    assert names["knowledge.search"].kind == "READ" and names["graph.query"].kind == "READ"
    server = MCPServer(database=m3_db)
    tools = server.list_tools()
    assert [t["name"] for t in tools] == ["knowledge.search", "graph.query"]
    endpoint = server.register_endpoint()
    assert endpoint["status"] == "ACTIVE" and endpoint["name"] == "asa-analysis-mcp"
    assert [t["name"] for t in endpoint["tools_json"]["tools"]] == ["knowledge.search", "graph.query"]
    # idempotent register
    again = server.register_endpoint()
    assert again["endpoint_id"] == endpoint["endpoint_id"]