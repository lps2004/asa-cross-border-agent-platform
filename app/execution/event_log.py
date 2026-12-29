# -*- coding: utf-8 -*-
"""M7-T3 append-only event ledger (control `events`) + SSE framing.

`events` has a unique `(run_id, seq)` key and is protected by APPEND_ONLY
triggers; this module never updates or deletes rows.  Sequence allocation is
serialised per run with a MySQL named lock so parallel agent workers can append
concurrently without losing or duplicating sequence numbers.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime
from typing import Any, Iterator

from app.domain.errors import AppError, ErrorCode
from app.infrastructure.db import business_connect
from app.infrastructure.util import now_db

EVENT_KINDS = frozenset({
    "run.started", "agent.started", "agent.completed", "delegation.created",
    "delegation.completed", "evidence.recorded", "review_result",
    "budget.exhausted", "model.degraded", "run.completed", "run.failed",
})

_SENSITIVE_KEY_PARTS = (
    "password", "passwd", "token", "secret", "api_key", "apikey",
    "authorization", "cookie", "stack", "traceback", "credential", "dsn",
)
_BEARER_RE = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+")
_ASSIGN_RE = re.compile(r"(?i)\b(password|passwd|token|secret|api_key)\s*[=:]\s*[^\s,;]+")
_MAX_DEPTH = 3


def _clean_scalar(value: Any) -> Any:
    if isinstance(value, str):
        text = _BEARER_RE.sub(r"\1[REDACTED]", value)
        text = _ASSIGN_RE.sub(lambda m: f"{m.group(1)}=[REDACTED]", text)
        return text if len(text) <= 1000 else text[:1000] + "…"
    return value


def sanitize_event_payload(value: Any, *, _depth: int = 0) -> Any:
    """Redact credentials/stack traces and bound nesting/length for SSE output."""
    if _depth >= _MAX_DEPTH:
        return "[TRUNCATED]"
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            key_text = str(key)
            lowered = key_text.lower()
            if any(part in lowered for part in _SENSITIVE_KEY_PARTS):
                continue
            out[key_text] = sanitize_event_payload(item, _depth=_depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [sanitize_event_payload(item, _depth=_depth + 1) for item in value[:50]]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return _clean_scalar(value)
    return _clean_scalar(str(value))


class EventLog:
    def __init__(self, control_database: str | None = None) -> None:
        self.control_database = control_database

    def _connect(self):
        return business_connect("control", self.control_database, autocommit=True, dict_cursor=True)

    @staticmethod
    def _iso(value: Any) -> str | None:
        return value.isoformat() if isinstance(value, datetime) else value

    def _row_to_event(self, row: dict[str, Any]) -> dict[str, Any]:
        payload = row.get("payload_json")
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except json.JSONDecodeError:
                payload = {}
        return {
            "id": int(row["id"]), "run_id": row["run_id"], "session_id": row["session_id"],
            "seq": int(row["seq"]), "at": self._iso(row["at"]), "kind": row["kind"],
            "payload": sanitize_event_payload(payload or {}),
        }

    def append(
        self,
        *,
        run_id: str,
        session_id: str,
        kind: str,
        payload: dict[str, Any] | None = None,
        seq: int | None = None,
        at: datetime | None = None,
    ) -> dict[str, Any]:
        if not isinstance(run_id, str) or not run_id or len(run_id) > 24:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "invalid run_id")
        if not isinstance(session_id, str) or not session_id or len(session_id) > 24:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "invalid session_id")
        if kind not in EVENT_KINDS:
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"unsupported event kind: {kind}")
        if payload is not None and not isinstance(payload, dict):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "event payload must be an object")
        if seq is not None and (not isinstance(seq, int) or isinstance(seq, bool) or seq < 1):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "event seq must be a positive integer")

        clean_payload = sanitize_event_payload(payload or {})
        payload_json = json.dumps(clean_payload, ensure_ascii=False, sort_keys=True, default=str)
        when = at or now_db()
        lock_name = f"asa_events:{run_id}"
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT GET_LOCK(%s, 10) AS got", (lock_name,))
                got = cur.fetchone()["got"]
                if got != 1:
                    raise AppError(ErrorCode.BUDGET_EXHAUSTED, "event ledger lock timeout")
                try:
                    if seq is not None:
                        cur.execute(
                            "SELECT id, run_id, session_id, seq, at, kind, payload_json FROM events "
                            "WHERE run_id=%s AND seq=%s",
                            (run_id, seq),
                        )
                        existing = cur.fetchone()
                        if existing is not None:
                            if existing["kind"] != kind:
                                raise AppError(ErrorCode.INVALID_ARGUMENT, "event idempotency conflict")
                            return self._row_to_event(existing)
                    else:
                        cur.execute(
                            "SELECT COALESCE(MAX(seq), 0) + 1 AS next_seq FROM events WHERE run_id=%s FOR UPDATE",
                            (run_id,),
                        )
                        seq = int(cur.fetchone()["next_seq"])
                    cur.execute(
                        "INSERT INTO events (run_id, session_id, seq, at, kind, payload_json) "
                        "VALUES (%s,%s,%s,%s,%s,%s)",
                        (run_id, session_id, int(seq), when, kind, payload_json),
                    )
                    cur.execute(
                        "SELECT id, run_id, session_id, seq, at, kind, payload_json FROM events "
                        "WHERE run_id=%s AND seq=%s",
                        (run_id, int(seq)),
                    )
                    return self._row_to_event(cur.fetchone())
                finally:
                    cur.execute("SELECT RELEASE_LOCK(%s)", (lock_name,))
        finally:
            conn.close()

    def replay(self, run_id: str, *, after_id: int | None = None, limit: int | None = None) -> list[dict[str, Any]]:
        sql = "SELECT id, run_id, session_id, seq, at, kind, payload_json FROM events WHERE run_id=%s"
        params: list[Any] = [run_id]
        if after_id is not None:
            sql += " AND id > %s"
            params.append(int(after_id))
        sql += " ORDER BY id ASC, seq ASC"
        if limit is not None:
            sql += " LIMIT %s"
            params.append(int(limit))
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(sql, tuple(params))
                rows = list(cur.fetchall())
        finally:
            conn.close()
        return [self._row_to_event(row) for row in rows]

    def stream(self, run_id: str, *, last_event_id: str | int | None = None,
               limit: int | None = None) -> list[str]:
        after_id: int | None = None
        if last_event_id not in (None, ""):
            try:
                after_id = int(last_event_id)
            except (TypeError, ValueError) as exc:
                raise AppError(ErrorCode.INVALID_ARGUMENT, "invalid Last-Event-ID") from exc
        return [format_sse(event) for event in self.replay(run_id, after_id=after_id, limit=limit)]

    def iter_stream(self, run_id: str, *, last_event_id: str | int | None = None) -> Iterator[str]:
        yield from self.stream(run_id, last_event_id=last_event_id)

    def follow(
        self,
        run_id: str,
        *,
        last_event_id: str | int | None = None,
        poll_interval: float = 0.1,
        timeout_s: float = 30.0,
    ) -> Iterator[str]:
        """Replay persisted events then poll for live appends until a terminal event."""
        after_id: int | None = None
        if last_event_id not in (None, ""):
            try:
                after_id = int(last_event_id)
            except (TypeError, ValueError) as exc:
                raise AppError(ErrorCode.INVALID_ARGUMENT, "invalid Last-Event-ID") from exc
        deadline = time.monotonic() + max(0.1, float(timeout_s))
        while True:
            events = self.replay(run_id, after_id=after_id)
            terminal = False
            for event in events:
                after_id = event["id"]
                yield format_sse(event)
                if event["kind"] in {"run.completed", "run.failed"}:
                    terminal = True
            if terminal:
                return
            if time.monotonic() >= deadline:
                return
            time.sleep(max(0.02, float(poll_interval)))


def format_sse(event: dict[str, Any]) -> str:
    data = {k: v for k, v in event.items() if k != "payload"} | {"payload": event.get("payload", {})}
    encoded = json.dumps(data, ensure_ascii=False, sort_keys=True, default=str)
    return f"id: {event['id']}\ndata: {encoded}\n\n"