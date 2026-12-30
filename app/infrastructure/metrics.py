# -*- coding: utf-8 -*-
"""M17 lightweight Prometheus-compatible metrics (in-process, no new dependency).

This module intentionally lives under app.infrastructure to avoid confusion with
app.metrics (M1 inventory snapshot metrics). Samples are thread-safe counters;
database gauge aggregation lives in app.api.routes.observability.
"""
from __future__ import annotations

import threading
from collections import defaultdict
from typing import Iterable, Mapping

_LOCK = threading.Lock()
_SAMPLES: dict[tuple[str, tuple[tuple[str, str], ...]], float] = defaultdict(float)

# Concrete sample name -> (prometheus type, help text). We expose histogram-like
# duration as explicit sum/count counters to keep the exposition valid Prometheus
# 0.0.4 text without requiring a client library.
_METRIC_META: dict[str, tuple[str, str]] = {
    "asa_http_requests_total": ("counter", "Total HTTP requests handled by the runtime API."),
    "asa_http_request_duration_seconds_sum": ("counter", "Accumulated HTTP request duration in seconds."),
    "asa_http_request_duration_seconds_count": ("counter", "Number of timed HTTP requests."),
    "asa_model_calls_total": ("counter", "Total model gateway calls by mode, purpose and outcome."),
    "asa_model_retries_total": ("counter", "Total model gateway retry attempts."),
    "asa_model_tokens_total": ("counter", "Total model tokens reported by provider."),
    "asa_model_degraded_total": ("counter", "Total model gateway degradations by reason."),
}


def reset_metrics() -> None:
    """Clear in-process counters (used by tests)."""
    with _LOCK:
        _SAMPLES.clear()


def _inc(name: str, labels: Mapping[str, object] | None = None, value: float = 1.0) -> None:
    if name not in _METRIC_META:
        raise KeyError(f"unknown metric: {name}")
    normalized = tuple(sorted((str(k), str(v)) for k, v in (labels or {}).items()))
    with _LOCK:
        _SAMPLES[(name, normalized)] += float(value)


def record_http_request(method: str, path: str, status: int | str, duration_s: float) -> None:
    labels = {"method": str(method).upper(), "path": str(path), "status": str(status)}
    _inc("asa_http_requests_total", labels)
    _inc("asa_http_request_duration_seconds_sum", labels, value=max(0.0, float(duration_s)))
    _inc("asa_http_request_duration_seconds_count", labels)


def record_model_call(mode: str, purpose: str, outcome: str) -> None:
    _inc("asa_model_calls_total", {"mode": mode, "purpose": purpose, "outcome": outcome})


def record_model_retry(mode: str, purpose: str) -> None:
    _inc("asa_model_retries_total", {"mode": mode, "purpose": purpose})


def record_model_tokens(mode: str, prompt_tokens: int, completion_tokens: int) -> None:
    if prompt_tokens:
        _inc("asa_model_tokens_total", {"mode": mode, "kind": "prompt"}, value=prompt_tokens)
    if completion_tokens:
        _inc("asa_model_tokens_total", {"mode": mode, "kind": "completion"}, value=completion_tokens)


def record_model_degraded(reason: str) -> None:
    _inc("asa_model_degraded_total", {"reason": reason})


def get_counter(name: str, **labels: object) -> float:
    normalized = tuple(sorted((str(k), str(v)) for k, v in labels.items()))
    with _LOCK:
        return float(_SAMPLES.get((name, normalized), 0.0))


def _escape_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _format_labels(labels: Mapping[str, object] | None) -> str:
    if not labels:
        return ""
    items = sorted((str(k), str(v)) for k, v in labels.items())
    inner = ",".join(f'{k}="{_escape_label(v)}"' for k, v in items)
    return "{" + inner + "}"


def _format_value(value: float) -> str:
    if float(value).is_integer():
        return str(int(value))
    return repr(float(value))


def format_metric_family(
    name: str,
    metric_type: str,
    help_text: str,
    samples: Iterable[tuple[Mapping[str, object] | None, float]],
) -> str:
    lines = [f"# HELP {name} {help_text}", f"# TYPE {name} {metric_type}"]
    for labels, value in samples:
        lines.append(f"{name}{_format_labels(labels)} {_format_value(float(value))}")
    return "\n".join(lines)


def render_prometheus() -> str:
    with _LOCK:
        snapshot = dict(_SAMPLES)
    blocks: list[str] = []
    for name in sorted(_METRIC_META):
        metric_type, help_text = _METRIC_META[name]
        samples = [
            (dict(labels), value)
            for (sample_name, labels), value in sorted(snapshot.items())
            if sample_name == name
        ]
        blocks.append(format_metric_family(name, metric_type, help_text, samples))
    return "\n".join(blocks) + "\n"


__all__ = [
    "format_metric_family",
    "get_counter",
    "record_http_request",
    "record_model_call",
    "record_model_degraded",
    "record_model_retry",
    "record_model_tokens",
    "render_prometheus",
    "reset_metrics",
]