# -*- coding: utf-8 -*-
"""AnalysisEngine 薄门面：只负责按职责组合各 mixin，并保留原 __init__ 行为。"""
from __future__ import annotations

import time

from app.agents.dag import ANALYSIS_BUDGET
from app.agents.scheduler import ParallelDAGScheduler
from app.intelligence.model_gateway import ModelGateway
from app.tools.gateway import ToolGateway

from app.agents.engine.persistence import PersistenceMixin
from app.agents.engine.model_runtime import ModelRuntimeMixin
from app.agents.engine.coordinator import CoordinatorMixin
from app.agents.engine.evidence import EvidenceMixin
from app.agents.engine.replenishment import ReplenishmentMixin
from app.agents.engine.selection import SelectionMixin
from app.agents.engine.competitor import CompetitorMixin
from app.agents.engine.domain_agents import DomainAgentsMixin
from app.agents.engine.synthesis_review import SynthesisReviewMixin
from app.agents.engine.orchestrator import OrchestratorMixin


class AnalysisEngine(
    PersistenceMixin,
    ModelRuntimeMixin,
    CoordinatorMixin,
    EvidenceMixin,
    ReplenishmentMixin,
    SelectionMixin,
    CompetitorMixin,
    DomainAgentsMixin,
    SynthesisReviewMixin,
    OrchestratorMixin,
):
    def __init__(
        self,
        *,
        database: str | None = None,
        tool_gateway: ToolGateway | None = None,
        model_gateway: ModelGateway | None = None,
        clock=time.monotonic,
        scheduler: ParallelDAGScheduler | None = None,
    ):
        self.database = database
        self._tool_gateway = tool_gateway
        self._model_gateway = model_gateway
        self.clock = clock
        self._scheduler = scheduler or ParallelDAGScheduler(
            max_parallel=ANALYSIS_BUDGET["max_parallel_domains"],
        )
