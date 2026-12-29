# -*- coding: utf-8 -*-
"""M12 unit: bounded AnalysisWorker lifecycle and deterministic cleanup."""
from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from app.api.worker import AnalysisWorker


def _request(analysis_id: str):
    return SimpleNamespace(analysis_id=analysis_id)


def _wait_until(predicate, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


class _GatedWorker(AnalysisWorker):
    def __init__(self, max_workers: int) -> None:
        super().__init__(start_background=True, max_workers=max_workers)
        self.release = threading.Event()
        self.two_started = threading.Event()
        self._guard = threading.Lock()
        self.started: list[str] = []
        self.active = 0
        self.max_active = 0

    def execute(self, request) -> None:  # type: ignore[override]
        with self._guard:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            self.started.append(request.analysis_id or "")
            if len(self.started) >= 2:
                self.two_started.set()
        try:
            self.release.wait(timeout=5)
        finally:
            with self._guard:
                self.active -= 1


def test_worker_bounds_concurrency_queues_excess_and_cleans_up():
    worker = _GatedWorker(max_workers=2)
    try:
        ids = [f"ANL-M12-{i}" for i in range(4)]
        futures = [worker.spawn(_request(analysis_id)) for analysis_id in ids]

        assert worker.two_started.wait(timeout=3)
        time.sleep(0.05)
        assert len(worker.started) == 2
        assert worker.max_active == 2
        assert worker.pending_count == 4

        worker.release.set()
        for future in futures:
            future.result(timeout=3)
        assert _wait_until(lambda: worker.pending_count == 0)
        assert sorted(worker.started) == sorted(ids)
        assert worker.max_active <= 2
        assert worker.active == 0
    finally:
        worker.release.set()
        worker.shutdown(wait=True)


def test_worker_cleans_up_after_task_exception_and_keeps_wait_contract():
    class _FailingWorker(AnalysisWorker):
        def execute(self, request) -> None:  # type: ignore[override]
            raise RuntimeError(f"boom:{request.analysis_id}")

    worker = _FailingWorker(start_background=True, max_workers=1)
    try:
        future = worker.spawn(_request("ANL-M12-FAIL"))
        with pytest.raises(RuntimeError, match="boom:ANL-M12-FAIL"):
            future.result(timeout=3)
        assert _wait_until(lambda: worker.pending_count == 0)
        assert worker.wait("ANL-M12-UNKNOWN", timeout=0.1) is True
    finally:
        worker.shutdown(wait=True)


def test_worker_wait_and_shutdown_reject_new_spawn():
    worker = _GatedWorker(max_workers=1)
    worker.release.set()
    try:
        future = worker.spawn(_request("ANL-M12-WAIT"))
        assert worker.wait("ANL-M12-WAIT", timeout=3) is True
        assert future.done()
        assert _wait_until(lambda: worker.pending_count == 0)
    finally:
        worker.shutdown(wait=True)
    with pytest.raises(RuntimeError, match="shut down"):
        worker.spawn(_request("ANL-M12-AFTER-SHUTDOWN"))


def test_worker_reads_bounded_env_config(monkeypatch):
    monkeypatch.setenv("ASA_ANALYSIS_WORKERS", "3")
    worker = AnalysisWorker(start_background=True)
    try:
        assert worker.max_workers == 3
    finally:
        worker.shutdown(wait=True)

    monkeypatch.setenv("ASA_ANALYSIS_WORKERS", "0")
    clamped = AnalysisWorker(start_background=True)
    try:
        assert clamped.max_workers == 1
    finally:
        clamped.shutdown(wait=True)