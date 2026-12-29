# -*- coding: utf-8 -*-
"""M7-T3 unit tests: SSE framing and payload sanitisation for the event ledger."""
from __future__ import annotations

from app.execution.event_log import format_sse, sanitize_event_payload


def test_sse_frame_has_id_and_json_data_line():
    frame = format_sse({
        "id": 7, "run_id": "RUN-1", "session_id": "SES-1", "seq": 3,
        "at": "2026-12-29T10:00:00+08:00", "kind": "agent.started",
        "payload": {"role": "evidence"},
    })
    lines = frame.split("\n")
    assert lines[0] == "id: 7"
    assert lines[1].startswith("data: {")
    assert frame.endswith("\n\n")
    assert '"kind": "agent.started"' in lines[1] or '"kind":"agent.started"' in lines[1]


def test_payload_sanitisation_drops_credentials_and_stack_traces():
    clean = sanitize_event_payload({
        "role": "evidence",
        "api_key": "sk-secret",
        "nested": {"password": "p@ss", "Authorization": "Bearer x", "ok": 1},
        "stack": "Traceback ...",
        "error": "boom",
    })
    assert clean == {"role": "evidence", "nested": {"ok": 1}, "error": "boom"}


def test_payload_sanitisation_scrubs_embedded_secrets_and_bounds_depth():
    clean = sanitize_event_payload({
        "message": "failed with Bearer abc.def",
        "deep": {"a": {"b": {"c": {"d": "too deep"}}}},
    })
    assert "abc.def" not in clean["message"]
    assert "too deep" not in str(clean)