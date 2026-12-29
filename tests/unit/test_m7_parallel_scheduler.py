# -*- coding: utf-8 -*-
"""M7-T1: bounded parallel scheduler + shared RunBudget across parallel tasks."""
from __future__ import annotations

import threading
import time

import pytest

from app.agents.scheduler import ParallelDAGScheduler
from app.domain.errors import AppError, ErrorCode
from app.infrastructure.budget import RunBudget


def test_scheduler_runs_at_most_two_and_preserves_input_order():
    lock = threading.Lock()
    state = {"active": 0, "max_active": 0}

    def make_task(name: str, delay: float):
        def task():
            with lock:
                state["active"] += 1
                state["max_active"] = max(state["max_active"], state["active"])
            try:
                time.sleep(delay)
                return f"done:{name}"
            finally:
                with lock:
                    state["active"] -= 1
        return task

    tasks = {
        "replenishment": make_task("replenishment", 0.12),
        "fulfillment": make_task("fulfillment", 0.04),
        "voc": make_task("voc", 0.06),
        "contribution": make_task("contribution", 0.01),
    }
    scheduler = ParallelDAGScheduler(max_parallel=2)
    result = scheduler.run(tasks)

    assert list(result) == ["replenishment", "fulfillment", "voc", "contribution"]
    assert result["replenishment"] == "done:replenishment"
    assert result["contribution"] == "done:contribution"
    assert state["max_active"] == 2
    assert state["active"] == 0


def test_scheduler_shared_budget_exhaustion_cancels_queued_work():
    budget = RunBudget(max_tool_calls=2, max_model_calls=10, timeout_s=30)
    lock = threading.Lock()
    started: list[str] = []

    def make_task(name: str):
        def task():
            budget.reserve_tool_call()
            with lock:
                started.append(name)
            time.sleep(0.08)
            return name
        return task

    tasks = {name: make_task(name) for name in ("a", "b", "c", "d")}
    scheduler = ParallelDAGScheduler(max_parallel=2)
    with pytest.raises(AppError) as exc:
        scheduler.run(tasks, budget=budget)

    assert exc.value.code == ErrorCode.BUDGET_EXHAUSTED
    snap = budget.snapshot()
    assert snap["tool_calls"] == 2
    assert snap["cancelled"] is True
    # Two workers may run; at most one queued task can observe exhaustion, never all four.
    assert len(started) <= 3
    assert "d" not in started or len(started) <= 3


def test_cancelled_budget_rejects_new_reservations():
    budget = RunBudget(max_tool_calls=2, max_model_calls=2, timeout_s=30)
    budget.cancel()
    with pytest.raises(AppError) as exc:
        budget.reserve_tool_call()
    assert exc.value.code == ErrorCode.BUDGET_EXHAUSTED
    with pytest.raises(AppError) as exc:
        budget.reserve_model_call()
    assert exc.value.code == ErrorCode.BUDGET_EXHAUSTED
    assert budget.snapshot()["cancelled"] is True


def test_shared_budget_atomic_across_two_threads_never_overspends():
    budget = RunBudget(max_tool_calls=10, max_model_calls=5, timeout_s=30)
    barrier = threading.Barrier(2)
    results: list[str] = []
    lock = threading.Lock()

    def worker():
        barrier.wait()
        for _ in range(20):
            try:
                budget.reserve_model_call()
            except AppError as exc:
                assert exc.code == ErrorCode.BUDGET_EXHAUSTED
                with lock:
                    results.append("exhausted")
                return
        with lock:
            results.append("over")

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)

    assert results.count("exhausted") == 2
    assert budget.snapshot()["model_calls"] == 5