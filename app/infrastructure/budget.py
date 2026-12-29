# -*- coding: utf-8 -*-
"""Per-run budget counter shared by ToolGateway and ModelGateway."""
from __future__ import annotations

import threading
import time

from app.domain.errors import AppError, ErrorCode


class RunBudget:
    def __init__(
        self,
        *,
        max_tool_calls: int = 20,
        max_model_calls: int = 12,
        timeout_s: float = 90.0,
        clock=time.monotonic,
    ):
        if max_tool_calls < 0 or max_model_calls < 0 or timeout_s <= 0:
            raise ValueError("invalid budget limits")
        self.max_tool_calls = int(max_tool_calls)
        self.max_model_calls = int(max_model_calls)
        self.timeout_s = float(timeout_s)
        self._clock = clock
        self._start = clock()
        self._tool_calls = 0
        self._model_calls = 0
        self._cancelled = False
        self._lock = threading.Lock()

    @property
    def cancelled(self) -> bool:
        with self._lock:
            return self._cancelled

    def cancel(self) -> None:
        with self._lock:
            self._cancelled = True

    def elapsed_s(self) -> float:
        return max(0.0, self._clock() - self._start)

    def _check_elapsed(self) -> None:
        if self.elapsed_s() >= self.timeout_s:
            raise AppError(ErrorCode.BUDGET_EXHAUSTED, "run timeout budget exhausted")

    def reserve_tool_call(self) -> int:
        with self._lock:
            if self._cancelled:
                raise AppError(ErrorCode.BUDGET_EXHAUSTED, "run budget cancelled")
            self._check_elapsed()
            if self._tool_calls >= self.max_tool_calls:
                raise AppError(ErrorCode.BUDGET_EXHAUSTED, "tool call budget exhausted")
            self._tool_calls += 1
            return self._tool_calls

    def reserve_model_call(self) -> int:
        with self._lock:
            if self._cancelled:
                raise AppError(ErrorCode.BUDGET_EXHAUSTED, "run budget cancelled")
            self._check_elapsed()
            if self._model_calls >= self.max_model_calls:
                raise AppError(ErrorCode.BUDGET_EXHAUSTED, "model call budget exhausted")
            self._model_calls += 1
            return self._model_calls

    def snapshot(self) -> dict[str, float | int | bool]:
        with self._lock:
            return {
                "tool_calls": self._tool_calls,
                "max_tool_calls": self.max_tool_calls,
                "model_calls": self._model_calls,
                "max_model_calls": self.max_model_calls,
                "elapsed_s": round(self.elapsed_s(), 3),
                "timeout_s": self.timeout_s,
                "cancelled": self._cancelled,
            }