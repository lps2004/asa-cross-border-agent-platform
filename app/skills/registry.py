# -*- coding: utf-8 -*-
"""M6 versioned Skills: manifest-only, hash-verified, immutable per version (never executes scripts)."""
from __future__ import annotations

import json
import time
from typing import Any

from app.domain.errors import AppError, ErrorCode
from app.infrastructure.db import business_connect
from app.infrastructure.util import canonical_json, now_db, sha256_hex
from app.tools.definitions import TOOL_SPECS_BY_NAME
from app.tools.models import canonical_role

REQUIRED_MANIFEST_FIELDS = (
    "skill_id", "name", "version", "trigger_conditions", "steps", "allowed_tools",
    "output_schema", "eval_samples",
)
FORBIDDEN_EXECUTION_KEYS = {
    "script", "scripts", "code", "source_code", "install", "install_command",
    "command", "shell", "entrypoint", "exec",
}


def _builtin(skill_id: str, name: str, triggers: list[str], steps: list[str],
             tools: list[str], artifact_kind: str, samples: list[str]) -> dict[str, Any]:
    return {
        "skill_id": skill_id,
        "name": name,
        "version": "1.0.0",
        "trigger_conditions": triggers,
        "steps": steps,
        "allowed_tools": tools,
        "output_schema": {"artifact_kind": artifact_kind, "schema_version": 1},
        "eval_samples": samples,
    }


BUILTIN_SKILLS: tuple[dict[str, Any], ...] = (
    _builtin(
        "replenishment", "补货分析", ["补货", "安全库存", "断货风险"],
        ["读取库存快照", "规则计算补货建议", "预算校验", "生成带引用 ProposalBrief"],
        ["get_supply_snapshot", "plan_replenishment", "agentic_retrieve", "nl2sql"],
        "PROPOSAL_BRIEF", ["ANL-J-001", "UAT-13"],
    ),
    _builtin(
        "fulfillment", "履约风险分析", ["履约", "延迟发货", "承诺时效"],
        ["读取订单与出库状态", "排除取消/已出库订单", "计算超时未出库风险", "输出履约建议"],
        ["agentic_retrieve", "nl2sql"],
        "PROPOSAL_BRIEF", ["UAT-13", "ANL-J-011"],
    ),
    _builtin(
        "voc", "VOC 投诉分析", ["VOC", "投诉率", "客诉"],
        ["确认多包完整性", "按签收订单去重分母", "过滤内部工单/取消投诉", "输出比率或阻断原因"],
        ["agentic_retrieve", "nl2sql"],
        "PROPOSAL_BRIEF", ["UAT-14", "ANL-J-021"],
    ),
    _builtin(
        "contribution", "经营贡献分析", ["贡献", "毛利", "广告费"],
        ["校验收入与三类费用字段", "按账单去重", "Decimal 计算贡献", "退款后按财务确认重算"],
        ["agentic_retrieve", "nl2sql"],
        "PROPOSAL_BRIEF", ["UAT-15", "UAT-16", "ANL-J-031"],
    ),
    _builtin(
        "proposal_synthesis", "方案综合", ["候选方案", "方案比较", "联合分析"],
        ["收集领域证据", "比较同快照候选方案", "汇总成本/风险/不可执行原因", "输出综合报告"],
        ["compare_scenarios", "agentic_retrieve"],
        "ANALYSIS_REPORT", ["UAT-17"],
    ),
    _builtin(
        "review_audit", "审校复核", ["审校", "复核", "证据校验"],
        ["校验引用必须在本轮证据集", "核对金额/分类与规则一致", "执行 A08 硬校验", "输出 REVIEW_VERDICT"],
        ["read_evidence", "read_metrics"],
        "REVIEW_VERDICT", ["UAT-09", "UAT-10"],
    ),
)


def _decode(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    value = out.get("manifest_json")
    if isinstance(value, str):
        out["manifest_json"] = json.loads(value)
    return out


def manifest_hash(manifest: dict[str, Any]) -> str:
    return sha256_hex(canonical_json(manifest))


def _has_forbidden_execution_key(value: Any) -> str | None:
    if isinstance(value, dict):
        for key, child in value.items():
            if str(key).strip().lower() in FORBIDDEN_EXECUTION_KEYS:
                return str(key)
            found = _has_forbidden_execution_key(child)
            if found:
                return found
    elif isinstance(value, list):
        for child in value:
            found = _has_forbidden_execution_key(child)
            if found:
                return found
    return None


def _validate_manifest(manifest: Any) -> dict[str, Any]:
    if not isinstance(manifest, dict):
        raise AppError(ErrorCode.INVALID_ARGUMENT, "skill manifest must be an object")
    missing = [k for k in REQUIRED_MANIFEST_FIELDS if k not in manifest]
    if missing:
        raise AppError(ErrorCode.INVALID_ARGUMENT, f"skill manifest missing fields: {missing}")
    if not isinstance(manifest["skill_id"], str) or not manifest["skill_id"].strip():
        raise AppError(ErrorCode.INVALID_ARGUMENT, "skill_id is required")
    if len(manifest["skill_id"]) > 48:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "skill_id too long")
    if not isinstance(manifest["version"], str) or not manifest["version"].strip():
        raise AppError(ErrorCode.INVALID_ARGUMENT, "version is required")
    if len(manifest["version"]) > 16:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "version too long")
    if not isinstance(manifest["trigger_conditions"], list) or not manifest["trigger_conditions"]:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "trigger_conditions must be a non-empty list")
    if not isinstance(manifest["steps"], list) or not manifest["steps"]:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "steps must be a non-empty list")
    if not isinstance(manifest["allowed_tools"], list):
        raise AppError(ErrorCode.INVALID_ARGUMENT, "allowed_tools must be a list")
    forbidden = _has_forbidden_execution_key(manifest)
    if forbidden:
        raise AppError(
            ErrorCode.INVALID_ARGUMENT,
            f"skill manifests cannot contain executable/install fields: {forbidden}",
        )
    for tool_name in manifest["allowed_tools"]:
        if not isinstance(tool_name, str) or tool_name not in TOOL_SPECS_BY_NAME:
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"unknown tool in skill manifest: {tool_name}")
        if TOOL_SPECS_BY_NAME[tool_name].kind == "WRITE":
            raise AppError(
                ErrorCode.TOOL_NOT_ALLOWED,
                f"skill cannot pre-authorize write tool: {tool_name}",
            )
    if not isinstance(manifest["output_schema"], dict):
        raise AppError(ErrorCode.INVALID_ARGUMENT, "output_schema must be an object")
    if not isinstance(manifest["eval_samples"], list):
        raise AppError(ErrorCode.INVALID_ARGUMENT, "eval_samples must be a list")
    return manifest


def register_skill(database: str | None, manifest: dict[str, Any]) -> dict[str, Any]:
    """Register immutable manifest version; same version with different content is rejected."""
    manifest = _validate_manifest(manifest)
    skill_id = manifest["skill_id"]
    version = manifest["version"]
    digest = manifest_hash(manifest)
    now = now_db()
    conn = business_connect("intel", database, autocommit=False, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM skill_registry WHERE skill_id=%s AND version=%s", (skill_id, version),
            )
            existing = cur.fetchone()
            if existing:
                if existing["hash"] != digest:
                    raise AppError(
                        ErrorCode.KNOWLEDGE_VERSION_CONFLICT,
                        "skill version content is immutable; bump version instead",
                    )
                conn.rollback()
                return _decode(existing)
            cur.execute(
                "UPDATE skill_registry SET status='RETIRED' WHERE skill_id=%s AND status='ACTIVE'",
                (skill_id,),
            )
            cur.execute(
                "INSERT INTO skill_registry (skill_id, version, name, manifest_json, hash, status, created_at) "
                "VALUES (%s,%s,%s,%s,%s,'ACTIVE',%s)",
                (skill_id, version, str(manifest["name"])[:80], canonical_json(manifest), digest, now),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {
        "skill_id": skill_id, "version": version, "name": str(manifest["name"])[:80],
        "manifest_json": manifest, "hash": digest, "status": "ACTIVE", "created_at": now,
    }


def sync_builtin_skills(database: str | None) -> list[dict[str, Any]]:
    return [register_skill(database, dict(manifest)) for manifest in BUILTIN_SKILLS]


def load_skill(database: str | None, skill_id_or_name: str, version: str | None = None) -> dict[str, Any]:
    """Read-only lookup of an ACTIVE registered skill; verifies hash; never executes code."""
    conn = business_connect("intel", database, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            if version is not None:
                cur.execute(
                    "SELECT * FROM skill_registry WHERE (skill_id=%s OR name=%s) AND version=%s AND status='ACTIVE'",
                    (skill_id_or_name, skill_id_or_name, version),
                )
            else:
                cur.execute(
                    "SELECT * FROM skill_registry WHERE (skill_id=%s OR name=%s) AND status='ACTIVE' "
                    "ORDER BY created_at DESC, version DESC LIMIT 1",
                    (skill_id_or_name, skill_id_or_name),
                )
            row = cur.fetchone()
            if not row:
                raise AppError(ErrorCode.OBJECT_NOT_FOUND, "ACTIVE skill version not found")
            out = _decode(row)
            expected = manifest_hash(out["manifest_json"])
            if out["hash"] != expected:
                raise AppError(ErrorCode.ARTIFACT_INVALID, "skill manifest hash mismatch")
            return out
    finally:
        conn.close()


def authorize_skill(
    database: str | None, skill_id_or_name: str, role_code: str | None = None,
    *, version: str | None = None, registry: Any | None = None,
) -> dict[str, Any]:
    """Load a locked ACTIVE skill and verify every allowed tool is authorized for the role."""
    skill = load_skill(database, skill_id_or_name, version=version)
    role = canonical_role(role_code)
    if role is None:
        raise AppError(ErrorCode.FORBIDDEN, "unknown role cannot load skill")
    if registry is None:
        from app.tools.registry import ToolRegistry

        registry = ToolRegistry(database=database)
    for tool_name in skill["manifest_json"]["allowed_tools"]:
        spec = registry.resolve(tool_name)
        if spec is None or spec.status != "ACTIVE":
            raise AppError(
                ErrorCode.TOOL_NOT_ALLOWED,
                f"skill {skill['skill_id']} references unavailable tool: {tool_name}",
            )
        if role not in spec.allowed_roles:
            raise AppError(
                ErrorCode.TOOL_NOT_ALLOWED,
                f"role {role} is not authorized for skill {skill['skill_id']} via tool {tool_name}",
            )
    return skill


def list_skills(database: str | None, *, include_retired: bool = False) -> list[dict[str, Any]]:
    conn = business_connect("intel", database, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            sql = "SELECT * FROM skill_registry"
            if not include_retired:
                sql += " WHERE status='ACTIVE'"
            sql += " ORDER BY skill_id, created_at, version"
            cur.execute(sql)
            return [_decode(r) for r in cur.fetchall()]
    finally:
        conn.close()