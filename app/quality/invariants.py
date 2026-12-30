# -*- coding: utf-8 -*-
"""M17 read-only database invariants for the ASA canonical state.

The checker verifies cross-table and cross-schema facts that the state machines,
triggers and existing report checks do not cover in one place. It is strictly
read-only: callers must run it against canonical data, and tamper tests clean up
their temporary mutations in the test databases.
"""
from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass
from typing import Any

from app.infrastructure.db import business_connect
from app.infrastructure.util import format_db_iso
from app.rules.snapshot_hashes import snapshot_hash_v1, snapshot_hash_v2
from scripts._env import schema_topology

TERMINAL_ANALYSIS_STATUSES = frozenset({"COMPLETED", "FAILED", "BLOCKED", "DEGRADED"})


@dataclass(frozen=True)
class InvariantViolation:
    code: str
    detail: str


@dataclass(frozen=True)
class InvariantReport:
    env: str
    checks_run: int
    violations: tuple[InvariantViolation, ...]

    @property
    def ok(self) -> bool:
        return not self.violations


@dataclass(frozen=True)
class _EnvContext:
    name: str
    databases: dict[str, str]
    connections: dict[str, Any]


def _rows(ctx: _EnvContext, schema: str, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    with ctx.connections[schema].cursor() as cur:
        cur.execute(sql, params)
        return list(cur.fetchall())


def _violation(code: str, detail: str) -> InvariantViolation:
    return InvariantViolation(code=code, detail=detail)


def _check_supply_snapshots(ctx: _EnvContext) -> list[InvariantViolation]:
    out: list[InvariantViolation] = []
    snapshots = _rows(
        ctx, "supply",
        "SELECT snapshot_version, as_of, snapshot_hash, snapshot_schema "
        "FROM inventory_snapshots ORDER BY snapshot_version",
    )
    for snap in snapshots:
        version = int(snap["snapshot_version"])
        schema = int(snap.get("snapshot_schema") or 1)
        items = _rows(
            ctx, "supply",
            "SELECT sku_id, on_hand_qty, in_transit_qty, reserved_qty, frozen_qty, unusable_qty "
            "FROM inventory_items WHERE snapshot_version=%s ORDER BY sku_id",
            (version,),
        )
        if schema == 1:
            meta = _rows(
                ctx, "supply",
                "SELECT meta_value FROM meta WHERE meta_key='as_of_frozen'",
            )
            frozen_as_of = meta[0]["meta_value"] if meta else format_db_iso(snap["as_of"])
            actual_hash = snapshot_hash_v1(version, frozen_as_of, items)
        elif schema == 2:
            batches = _rows(
                ctx, "supply",
                "SELECT batch_id, sku_id, warehouse_id, qty, eta_date, transport_mode, source_ref, status "
                "FROM inventory_inbound_batches WHERE snapshot_version=%s ORDER BY batch_id",
                (version,),
            )
            receipts = _rows(
                ctx, "supply",
                "SELECT receipt_id, sku_id, warehouse_id, purchase_order_ref, expected_qty, received_qty, "
                "qualified_qty, inspection_status, source_ref, source_updated_at "
                "FROM inventory_receipt_facts WHERE snapshot_version=%s ORDER BY receipt_id",
                (version,),
            )
            actual_hash = snapshot_hash_v2(
                version, format_db_iso(snap["as_of"]), items, batches, receipts,
            )
            for receipt in receipts:
                rid = receipt["receipt_id"]
                expected = int(receipt["expected_qty"])
                received = int(receipt["received_qty"])
                qualified = int(receipt["qualified_qty"])
                if min(expected, received, qualified) < 0:
                    out.append(_violation(
                        "supply_receipt_fact",
                        f"snapshot {version} receipt {rid} has negative quantities",
                    ))
                if qualified > received:
                    out.append(_violation(
                        "supply_receipt_fact",
                        f"snapshot {version} receipt {rid} qualified {qualified} > received {received}",
                    ))
        else:
            out.append(_violation(
                "supply_snapshot_schema", f"snapshot {version} has unsupported schema {schema}",
            ))
            continue

        if actual_hash != snap["snapshot_hash"]:
            out.append(_violation(
                "supply_snapshot_hash",
                f"snapshot {version} hash mismatch: stored={snap['snapshot_hash']} actual={actual_hash}",
            ))
        for item in items:
            sku_id = item["sku_id"]
            on_hand = int(item["on_hand_qty"])
            reserved = int(item["reserved_qty"])
            frozen = int(item.get("frozen_qty") or 0)
            unusable = int(item.get("unusable_qty") or 0)
            if min(on_hand, reserved, frozen, unusable) < 0:
                out.append(_violation(
                    "supply_snapshot_bucket",
                    f"snapshot {version} sku {sku_id} has negative inventory buckets",
                ))
            if reserved + frozen + unusable > on_hand:
                out.append(_violation(
                    "supply_snapshot_bucket",
                    f"snapshot {version} sku {sku_id} buckets "
                    f"{reserved}+{frozen}+{unusable} exceed on_hand {on_hand}",
                ))
    return out


def _check_control_runs_and_events(ctx: _EnvContext) -> list[InvariantViolation]:
    out: list[InvariantViolation] = []
    active_dupes = _rows(
        ctx, "control",
        "SELECT session_id, COUNT(*) AS c FROM runs WHERE active=1 "
        "GROUP BY session_id HAVING COUNT(*) > 1",
    )
    for row in active_dupes:
        out.append(_violation(
            "control_active_run",
            f"session {row['session_id']} has {row['c']} active runs",
        ))
    gaps = _rows(
        ctx, "control",
        "SELECT run_id, COUNT(*) AS c, MIN(seq) AS mn, MAX(seq) AS mx, COUNT(DISTINCT seq) AS d "
        "FROM events GROUP BY run_id ORDER BY run_id",
    )
    for row in gaps:
        count, mn, mx, distinct = int(row["c"]), int(row["mn"]), int(row["mx"]), int(row["d"])
        if mn != 1 or mx != count or distinct != count:
            out.append(_violation(
                "control_event_sequence",
                f"run {row['run_id']} event sequence is not contiguous: "
                f"count={count} min={mn} max={mx} distinct={distinct}",
            ))
    return out


def _check_control_receipts(ctx: _EnvContext) -> list[InvariantViolation]:
    out: list[InvariantViolation] = []
    bad = _rows(
        ctx, "control",
        "SELECT caller_fingerprint, request_id, status FROM mutation_receipts WHERE "
        "(status='pending' AND (completed_at IS NOT NULL OR response_status IS NOT NULL OR response_json IS NOT NULL)) "
        "OR (status='completed' AND (completed_at IS NULL OR response_status IS NULL OR response_json IS NULL))",
    )
    for row in bad:
        out.append(_violation(
            "control_mutation_receipt",
            f"mutation receipt {row['caller_fingerprint']}:{row['request_id']} "
            f"has inconsistent status={row['status']} fields",
        ))
    return out


def _check_control_state_machine(ctx: _EnvContext) -> list[InvariantViolation]:
    out: list[InvariantViolation] = []

    missing_gates = _rows(
        ctx, "control",
        "SELECT c.change_id FROM changes c LEFT JOIN gates g ON g.change_id=c.change_id "
        "WHERE g.gate_id IS NULL ORDER BY c.change_id",
    )
    for row in missing_gates:
        out.append(_violation("control_missing_gate", f"change {row['change_id']} has no gate"))

    gate_rows = _rows(
        ctx, "control",
        "SELECT g.gate_id, g.change_id, g.status AS gate_status, c.status AS change_status "
        "FROM gates g JOIN changes c ON c.change_id=g.change_id ORDER BY g.gate_id",
    )
    allowed = {
        "PENDING": {"PENDING_GATE"},
        "APPROVED": {"APPROVED", "APPLYING", "APPLIED", "FAILED", "EXPIRED"},
        "REJECTED": {"REJECTED"},
        "EXPIRED": {"EXPIRED"},
    }
    for row in gate_rows:
        gs, cs = row["gate_status"], row["change_status"]
        if cs not in allowed.get(gs, set()):
            out.append(_violation(
                "control_gate_change",
                f"gate {row['gate_id']} status={gs} inconsistent with change "
                f"{row['change_id']} status={cs}",
            ))

    missing_tasks = _rows(
        ctx, "control",
        "SELECT c.change_id FROM changes c LEFT JOIN tasks t ON t.change_id=c.change_id "
        "WHERE t.task_id IS NULL ORDER BY c.change_id",
    )
    for row in missing_tasks:
        out.append(_violation("control_missing_task", f"change {row['change_id']} has no task"))

    task_rows = _rows(
        ctx, "control",
        "SELECT t.task_id, t.change_id, t.status AS task_status, t.blocked_reason, "
        "c.status AS change_status FROM tasks t JOIN changes c ON c.change_id=t.change_id "
        "ORDER BY t.task_id",
    )
    for row in task_rows:
        ts, cs = row["task_status"], row["change_status"]
        reason = row["blocked_reason"]
        if cs == "PENDING_GATE":
            valid = ts == "WAITING_GATE"
        elif cs in {"APPROVED", "APPLYING"}:
            valid = ts in {"READY", "RUNNING"}
        elif cs == "APPLIED":
            valid = ts == "COMPLETED"
        elif cs == "FAILED":
            valid = ts == "FAILED"
        elif cs == "REJECTED":
            valid = ts == "BLOCKED" and reason == "GATE_REJECTED"
        elif cs == "EXPIRED":
            valid = ts == "BLOCKED" and bool(reason)
        else:
            valid = False
        if not valid:
            out.append(_violation(
                "control_task_change",
                f"task {row['task_id']} status={ts} blocked_reason={reason} inconsistent with "
                f"change {row['change_id']} status={cs}",
            ))

    executions = _rows(
        ctx, "control",
        "SELECT e.execution_id, e.change_id, e.task_id, e.state, e.verify_state, e.error_code, "
        "e.receipt_json IS NOT NULL AS has_receipt, t.change_id AS task_change_id "
        "FROM executions e LEFT JOIN tasks t ON t.task_id=e.task_id ORDER BY e.execution_id",
    )
    for row in executions:
        if row["state"] == "SUCCEEDED" and not row["has_receipt"]:
            out.append(_violation(
                "control_execution_receipt",
                f"execution {row['execution_id']} is SUCCEEDED without receipt_json",
            ))
        if row["state"] == "FAILED" and not row["error_code"]:
            out.append(_violation(
                "control_execution_error",
                f"execution {row['execution_id']} is FAILED without error_code",
            ))
        if row["task_change_id"] is None or row["task_change_id"] != row["change_id"]:
            out.append(_violation(
                "control_execution_task",
                f"execution {row['execution_id']} change {row['change_id']} does not match "
                f"task {row['task_id']} change {row['task_change_id']}",
            ))

    missing_exec = _rows(
        ctx, "control",
        "SELECT c.change_id FROM changes c LEFT JOIN executions e "
        "ON e.change_id=c.change_id AND e.state='SUCCEEDED' "
        "WHERE c.status='APPLIED' AND e.execution_id IS NULL ORDER BY c.change_id",
    )
    for row in missing_exec:
        out.append(_violation(
            "control_applied_missing_execution",
            f"change {row['change_id']} is APPLIED without a SUCCEEDED execution",
        ))
    return out


def _check_cross_schema_receipts(ctx: _EnvContext) -> list[InvariantViolation]:
    out: list[InvariantViolation] = []
    succeeded = _rows(
        ctx, "control",
        "SELECT e.change_id, c.domain, c.action FROM executions e "
        "JOIN changes c ON c.change_id=e.change_id WHERE e.state='SUCCEEDED' "
        "ORDER BY e.change_id",
    )
    supply_receipts = {
        row["change_id"]
        for row in _rows(ctx, "supply", "SELECT change_id FROM replenish_executions")
    }
    trade_receipts = {
        row["idempotency_key"]
        for row in _rows(ctx, "trade", "SELECT idempotency_key FROM executions")
    }
    succeeded_ids = {row["change_id"] for row in succeeded}
    for row in succeeded:
        cid = row["change_id"]
        action = row["action"]
        if action == "replenishment":
            if cid not in supply_receipts:
                out.append(_violation(
                    "cross_schema_receipt",
                    f"succeeded supply change {cid} has no replenish_executions receipt",
                ))
        elif action in {"refund", "address_change"}:
            if cid not in trade_receipts:
                out.append(_violation(
                    "cross_schema_receipt",
                    f"succeeded trade change {cid} ({action}) has no trade executions receipt",
                ))
        else:
            out.append(_violation(
                "cross_schema_receipt",
                f"succeeded change {cid} has unsupported action {action}",
            ))
    for cid in sorted(supply_receipts - succeeded_ids):
        out.append(_violation(
            "cross_schema_receipt",
            f"supply replenish_executions receipt {cid} has no SUCCEEDED control execution",
        ))
    for cid in sorted(trade_receipts - succeeded_ids):
        out.append(_violation(
            "cross_schema_receipt",
            f"trade executions receipt {cid} has no SUCCEEDED control execution",
        ))
    return out


def _check_intel_graph(ctx: _EnvContext) -> list[InvariantViolation]:
    from app.graph.projection import (
        _fetch_domain_rows,
        _fetch_snapshot,
        _resolve_domain_databases,
        collect_graph,
    )

    out: list[InvariantViolation] = []
    rows = _rows(
        ctx, "intel",
        "SELECT snapshot_id, hash, node_count, edge_count FROM graph_projections "
        "WHERE status='READY' ORDER BY snapshot_id",
    )
    intel_db = ctx.databases["intel"]
    for row in rows:
        sid = row["snapshot_id"]
        try:
            snap = _fetch_snapshot(intel_db, sid)
            supply_db, trade_db = _resolve_domain_databases(intel_db)
            supply_rows, trade_rows = _fetch_domain_rows(supply_db, trade_db, snap["as_of"])
            graph = collect_graph(snap, supply_rows, trade_rows)
        except Exception as exc:  # noqa: BLE001 - report as invariant violation
            out.append(_violation(
                "intel_graph_projection", f"snapshot {sid} graph recompute failed: {exc}",
            ))
            continue
        if graph["hash"] != row["hash"]:
            out.append(_violation(
                "intel_graph_projection",
                f"snapshot {sid} graph hash mismatch: stored={row['hash']} actual={graph['hash']}",
            ))
        if (int(row["node_count"]), int(row["edge_count"])) != (
            int(graph["node_count"]), int(graph["edge_count"]),
        ):
            out.append(_violation(
                "intel_graph_projection",
                f"snapshot {sid} graph counts mismatch: "
                f"stored={row['node_count']}/{row['edge_count']} "
                f"actual={graph['node_count']}/{graph['edge_count']}",
            ))
    return out


def _check_intel_analysis(ctx: _EnvContext) -> list[InvariantViolation]:
    out: list[InvariantViolation] = []
    reports = {
        row["report_id"]: row
        for row in _rows(ctx, "intel", "SELECT report_id, analysis_id, status FROM analysis_reports")
    }
    tasks = _rows(
        ctx, "intel",
        "SELECT analysis_id, status, finished_at, report_id, snapshot_id "
        "FROM analysis_tasks ORDER BY analysis_id",
    )
    for task in tasks:
        aid = task["analysis_id"]
        status = task["status"]
        finished = task["finished_at"]
        if status in TERMINAL_ANALYSIS_STATUSES and finished is None:
            out.append(_violation(
                "intel_analysis_task",
                f"analysis {aid} status={status} is terminal but finished_at is NULL",
            ))
        if status not in TERMINAL_ANALYSIS_STATUSES and finished is not None:
            out.append(_violation(
                "intel_analysis_task",
                f"analysis {aid} status={status} is non-terminal but finished_at is set",
            ))
        report_id = task["report_id"]
        if report_id:
            report = reports.get(report_id)
            if report is None:
                out.append(_violation(
                    "intel_analysis_task",
                    f"analysis {aid} references missing report {report_id}",
                ))
            elif report["analysis_id"] != aid:
                out.append(_violation(
                    "intel_analysis_task",
                    f"analysis {aid} references report {report_id} belonging to "
                    f"analysis {report['analysis_id']}",
                ))
    return out


def _check_intel_operational_rows(ctx: _EnvContext) -> list[InvariantViolation]:
    out: list[InvariantViolation] = []
    alerts = _rows(
        ctx, "intel",
        "SELECT alert_id, status, claimed_by, claimed_at, closed_at FROM alerts ORDER BY alert_id",
    )
    for row in alerts:
        aid, status = row["alert_id"], row["status"]
        claimed = row["claimed_by"] is not None and row["claimed_at"] is not None
        if status == "OPEN" and (
            row["claimed_by"] is not None or row["claimed_at"] is not None or row["closed_at"] is not None
        ):
            out.append(_violation(
                "intel_alert", f"alert {aid} is OPEN but carries claim/close fields",
            ))
        elif status == "CLAIMED" and (
            not claimed or row["closed_at"] is not None
        ):
            out.append(_violation(
                "intel_alert", f"alert {aid} is CLAIMED with inconsistent fields",
            ))
        elif status == "CLOSED" and row["closed_at"] is None:
            out.append(_violation(
                "intel_alert", f"alert {aid} is CLOSED without closed_at",
            ))
        if row["claimed_by"] is not None and row["claimed_at"] is None:
            out.append(_violation(
                "intel_alert", f"alert {aid} has claimed_by without claimed_at",
            ))

    quality = _rows(
        ctx, "intel",
        "SELECT issue_id, status, resolved_at FROM quality_issues",
    )
    for row in quality:
        if row["status"] == "RESOLVED" and row["resolved_at"] is None:
            out.append(_violation(
                "intel_quality_issue",
                f"quality issue {row['issue_id']} is RESOLVED without resolved_at",
            ))

    effects = _rows(
        ctx, "intel",
        "SELECT effect_id, status, observed_json FROM effect_records",
    )
    for row in effects:
        if row["status"] == "OBSERVED" and row["observed_json"] is None:
            out.append(_violation(
                "intel_effect_record",
                f"effect record {row['effect_id']} is OBSERVED without observed_json",
            ))
    return out


_CHECKS = (
    _check_supply_snapshots,
    _check_control_runs_and_events,
    _check_control_receipts,
    _check_control_state_machine,
    _check_cross_schema_receipts,
    _check_intel_graph,
    _check_intel_analysis,
    _check_intel_operational_rows,
)


def _open_connections(env: str) -> tuple[dict[str, str], dict[str, Any]]:
    topo = schema_topology()
    key = "name" if env == "dev" else "test_name"
    databases = {schema: topo[schema][key] for schema in ("control", "supply", "trade", "intel")}
    connections = {
        schema: business_connect(schema, databases[schema], autocommit=True, dict_cursor=True)
        for schema in ("control", "supply", "trade", "intel")
    }
    return databases, connections


def check_invariants(env: str = "dev") -> InvariantReport:
    env_key = str(env).strip().lower()
    if env_key not in {"dev", "test"}:
        raise ValueError("env must be dev or test")
    databases: dict[str, str] = {}
    violations: list[InvariantViolation] = []
    checks_run = 0
    with ExitStack() as stack:
        databases, connections = _open_connections(env_key)
        for conn in connections.values():
            stack.callback(conn.close)
        ctx = _EnvContext(name=env_key, databases=databases, connections=connections)
        for check in _CHECKS:
            checks_run += 1
            try:
                violations.extend(check(ctx))
            except Exception as exc:  # noqa: BLE001 - surface as a failing invariant
                violations.append(_violation(
                    "invariant_check_error",
                    f"{check.__name__} failed: {type(exc).__name__}: {exc}",
                ))
    return InvariantReport(env=env_key, checks_run=checks_run, violations=tuple(violations))


def render_report(report: InvariantReport) -> str:
    lines = []
    for item in report.violations:
        lines.append(f"INVARIANT VIOLATION [{item.code}] {item.detail}")
    if report.ok:
        lines.append(
            f"OK: invariants clean (env={report.env}, checks={report.checks_run})"
        )
    else:
        lines.append(
            f"FAILED: {len(report.violations)} invariant violation(s) "
            f"(env={report.env}, checks={report.checks_run})"
        )
    return "\n".join(lines)


__all__ = [
    "InvariantReport",
    "InvariantViolation",
    "check_invariants",
    "render_report",
]