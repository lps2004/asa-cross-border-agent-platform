# -*- coding: utf-8 -*-
"""分析引擎公共入口（保持 `from app.agents.engine import ...` 兼容）。"""
from __future__ import annotations

from app.agents.contracts import (
    DEFAULT_AS_OF,
    AnalysisRequest,
    AnalysisResult,
    combine_review_verdict,
    evaluate_hard_checks,
)

from app.agents.engine.compat import TradeServiceProxy
from app.agents.engine.constants import ROUTE_CONFIDENCE_THRESHOLD
from app.agents.engine.display import (
    _competitor_row_display,
    _format_bps_display,
    _format_cents_display,
)
from app.agents.engine.engine import AnalysisEngine

__all__ = [
    "AnalysisEngine",
    "AnalysisRequest",
    "AnalysisResult",
    "DEFAULT_AS_OF",
    "combine_review_verdict",
    "evaluate_hard_checks",
    "ROUTE_CONFIDENCE_THRESHOLD",
    "TradeServiceProxy",
]
