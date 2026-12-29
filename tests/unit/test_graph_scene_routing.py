# -*- coding: utf-8 -*-
"""M8 unit: GRAPH scene explicit validation, routing and DAG roles."""
from __future__ import annotations

import pytest

from app.agents.dag import SCENE_ACTIVE_ROLES, build_dag
from app.agents.scenes import route_from_case, route_scene
from app.domain.errors import AppError, ErrorCode


def test_graph_scene_routing_and_dag_roles():
    assert route_scene("查询 SKU-1001 到供应商的关系路径", None) == "GRAPH"
    assert route_scene("图查询 SKU-1001 的供应商", "GRAPH") == "GRAPH"
    assert route_from_case({"subtype": "nl2cypher", "turns": ["查询 SKU-1001 的供应商"]}) == "GRAPH"
    assert SCENE_ACTIVE_ROLES["GRAPH"] == ("A01", "A02", "A07", "A08")
    dag = build_dag("GRAPH")
    pending = {n["role_code"] for n in dag["nodes"] if n["status"] == "PENDING"}
    assert pending == {"A01", "A02", "A07", "A08"}
    assert dag["active_roles"] == ["A01", "A02", "A07", "A08"]
    with pytest.raises(AppError) as exc:
        route_scene("x", "UNKNOWN_SCENE")
    assert exc.value.code == ErrorCode.PLAN_INVALID