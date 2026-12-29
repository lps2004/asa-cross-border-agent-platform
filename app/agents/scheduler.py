# -*- coding: utf-8 -*-
"""M7 bounded parallel DAG scheduler (max 2 domain roles concurrently).

Tasks without dependencies may run concurrently. Results are returned in the
caller-declared role order regardless of completion order. On
BUDGET_EXHAUSTED the shared budget is cancelled, queued futures are cancelled
and the exception is propagated only after running workers finish.
"""
from __future__ import annotations

import threading
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from typing import Callable, Mapping, TypeVar

from app.domain.errors import AppError, ErrorCode
from app.infrastructure.budget import RunBudget

T = TypeVar("T")


class ParallelDAGScheduler:
    def __init__(self, max_parallel: int = 2) -> None:
        if int(max_parallel) < 1:
            raise ValueError("max_parallel must be >= 1")
        self.max_parallel = int(max_parallel)

    def run(
        self,
        tasks: Mapping[str, Callable[[], T]],
        *,
        budget: RunBudget | None = None,
    ) -> dict[str, T]:
        keys = list(tasks)
        if not keys:
            return {}
        workers = min(self.max_parallel, len(keys))
        cancel_event = threading.Event()
        pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="asa-domain")

        def guarded(key: str) -> T:
            if cancel_event.is_set() or (budget is not None and budget.cancelled):
                raise AppError(ErrorCode.BUDGET_EXHAUSTED, "run budget cancelled before task start")
            return tasks[key]()

        futures = {}
        try:
            for key in keys:
                futures[pool.submit(guarded, key)] = key
            pending = set(futures)
            results: dict[str, T] = {}
            while pending:
                done, pending = wait(pending, return_when=FIRST_EXCEPTION)
                failures: list[tuple[str, BaseException]] = []
                for fut in done:
                    exc = fut.exception()
                    if exc is not None:
                        failures.append((futures[fut], exc))
                    else:
                        results[futures[fut]] = fut.result()
                if failures:
                    cancel_event.set()
                    if any(
                        isinstance(exc, AppError) and exc.code == ErrorCode.BUDGET_EXHAUSTED
                        for _, exc in failures
                    ):
                        if budget is not None:
                            budget.cancel()
                    for fut in pending:
                        fut.cancel()
                    if pending:
                        wait(pending)
                    budget_failures = [
                        exc for _, exc in failures
                        if isinstance(exc, AppError) and exc.code == ErrorCode.BUDGET_EXHAUSTED
                    ]
                    if budget_failures:
                        raise budget_failures[0]
                    failures.sort(key=lambda item: keys.index(item[0]))
                    raise failures[0][1]
            return {key: results[key] for key in keys}
        finally:
            pool.shutdown(wait=True, cancel_futures=True)