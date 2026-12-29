# -*- coding: utf-8 -*-
"""M7 shared analysis budget factory (32 tools / 16 model calls / 120 s)."""
from __future__ import annotations

import time

from app.infrastructure.budget import RunBudget

ANALYSIS_BUDGET = {
    "max_tool_calls": 32,
    "max_model_calls": 16,
    "timeout_s": 120.0,
    "max_parallel_domains": 2,
    "max_replans": 1,
    "max_revise": 1,
    "max_retrieval_rounds": 2,
}


def new_analysis_budget(clock=time.monotonic) -> RunBudget:
    return RunBudget(
        max_tool_calls=ANALYSIS_BUDGET["max_tool_calls"],
        max_model_calls=ANALYSIS_BUDGET["max_model_calls"],
        timeout_s=ANALYSIS_BUDGET["timeout_s"],
        clock=clock,
    )