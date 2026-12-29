# -*- coding: utf-8 -*-
"""Tenant/env scoped job queue primitive (M5 governance)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from itertools import count
from typing import Any

from app.infrastructure.util import now_db


@dataclass
class ScopedJob:
    job_id: str
    tenant_id: str
    env_id: str
    payload: dict[str, Any]
    status: str = "PENDING"
    claimed_by: str | None = None
    created_at: datetime = field(default_factory=now_db)


class InMemoryScopedQueue:
    def __init__(self) -> None:
        self._jobs: dict[str, ScopedJob] = {}
        self._order: dict[tuple[str, str], list[str]] = {}
        self._seq = count(1)

    def enqueue(self, tenant_id: str, env_id: str, payload: dict[str, Any]) -> ScopedJob:
        if not str(tenant_id).strip() or not str(env_id).strip() or not isinstance(payload, dict):
            raise ValueError("tenant_id, env_id and dict payload are required")
        job_id = f"JOB-{next(self._seq):06d}"
        job = ScopedJob(job_id=job_id, tenant_id=str(tenant_id), env_id=str(env_id), payload=dict(payload))
        self._jobs[job_id] = job
        self._order.setdefault((job.tenant_id, job.env_id), []).append(job_id)
        return job

    def claim(self, tenant_id: str, env_id: str, worker_id: str) -> ScopedJob | None:
        """Only a worker in the same tenant/env may claim a pending job."""
        for job_id in self._order.get((tenant_id, env_id), []):
            job = self._jobs[job_id]
            if job.status == "PENDING":
                job.status = "RUNNING"
                job.claimed_by = str(worker_id)
                return job
        return None

    def complete(self, job_id: str, tenant_id: str, env_id: str) -> bool:
        job = self._jobs.get(job_id)
        if job is None or job.tenant_id != tenant_id or job.env_id != env_id:
            return False
        job.status = "DONE"
        return True

    def get(self, job_id: str, tenant_id: str, env_id: str) -> ScopedJob | None:
        job = self._jobs.get(job_id)
        if job is None or job.tenant_id != tenant_id or job.env_id != env_id:
            return None
        return job