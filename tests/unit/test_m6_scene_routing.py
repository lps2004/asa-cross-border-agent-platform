# -*- coding: utf-8 -*-
"""M6 unit: deterministic scene routing and expanded JOINT DAG."""
from __future__ import annotations

import pytest

from app.agents.dag import build_dag
from app.agents.scenes import route_scene
from app.domain.errors import AppError, ErrorCode


@pytest.mark.parametrize(
    ("question", "scene", "expected"),
    [
        ("请为 WH-US-01 制定补货建议", None, "REPLENISHMENT"),
        ("分析 WH-US-01 的履约风险和延迟发货订单", None, "FULFILLMENT"),
        ("计算本月 VOC 投诉率，按签收订单口径", None, "VOC"),
        ("分析 SKU-1001 的经营贡献和利润", None, "CONTRIBUTION"),
        ("请做履约、VOC、经营贡献和补货的联合分析", None, "JOINT"),
        ("补货和履约风险一起看", None, "JOINT"),
        ("查看退货政策 SOP", None, "KNOWLEDGE"),
        ("完全无关的问题", None, "REPLENISHMENT"),
        ("请分析履约风险", "VOC", "VOC"),
    ],
)
def test_route_scene_deterministic_keywords_and_explicit_override(question, scene, expected):
    assert route_scene(question, scene) == expected


def test_route_scene_unknown_explicit_scene_fails_plan_invalid():
    with pytest.raises(AppError) as exc:
        route_scene("任意问题", "SALES_FORECAST")
    assert exc.value.code == ErrorCode.PLAN_INVALID


def test_build_dag_domain_and_joint_scenes_keep_skipped_roles_explicit():
    assert build_dag("FULFILLMENT")["active_roles"] == ["A01", "A02", "A04", "A07", "A08"]
    assert build_dag("VOC")["active_roles"] == ["A01", "A02", "A05", "A07", "A08"]
    assert build_dag("CONTRIBUTION")["active_roles"] == ["A01", "A02", "A06", "A07", "A08"]
    joint = build_dag("JOINT")
    assert joint["active_roles"] == ["A01", "A02", "A03", "A04", "A05", "A06", "A07", "A08"]
    assert all(n["status"] == "PENDING" for n in joint["nodes"])
    a07 = next(n for n in joint["nodes"] if n["role_code"] == "A07")
    assert a07["depends_on"] == ["A02", "A03", "A04", "A05", "A06"]
    for scene in ("FULFILLMENT", "VOC", "CONTRIBUTION"):
        dag = build_dag(scene)
        skipped = [n for n in dag["nodes"] if n["status"] == "SKIPPED"]
        assert skipped and all(n["skip_reason"] == "scene_not_selected" for n in skipped)
    # non-JOINT still caps active domain roles at 2
    bad = build_dag("REPLENISHMENT")
    for n in bad["nodes"]:
        if n["role_code"] == "A04":
            n["status"] = "PENDING"
            n["skip_reason"] = None
    from app.agents.dag import validate_dag
    with pytest.raises(AppError) as exc:
        validate_dag(bad)
    assert exc.value.code == ErrorCode.PLAN_INVALID