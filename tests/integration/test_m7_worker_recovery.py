# -*- coding: utf-8 -*-
"""M7-T5 integration: stale analysis recovery is idempotent and logs run.failed."""
from __future__ import annotations

from datetime import datetime

from app.api.worker import recover_stale_analyses
from app.execution.event_log import EventLog
from app.infrastructure.db import business_connect
from tests.conftest import connect_root


def _truncate_events(control_db: str) -> None:
    conn = connect_root(control_db)
    try:
        with conn.cursor() as cur:
            cur.execute("SET FOREIGN_KEY_CHECKS=0")
            cur.execute("TRUNCATE TABLE events")
            cur.execute("SET FOREIGN_KEY_CHECKS=1")
    finally:
        conn.close()


def test_recover_stale_analyses_marks_failed_and_second_run_is_noop(topology, m3_db, m4_env):
    control_db = m4_env["control_db"]
    _truncate_events(control_db)
    old_time = datetime(2026, 12, 29, 9, 0, 0)
    current = datetime(2026, 12, 29, 12, 0, 0)

    ctrl = connect_root(control_db)
    try:
        with ctrl.cursor() as cur:
            cur.execute(
                "INSERT INTO sessions (session_id, user_id, created_at, last_active_at) "
                "VALUES ('SES-M7RECOV01','U-2001',%s,%s)", (old_time, old_time),
            )
            cur.execute(
                "INSERT INTO runs (run_id, session_id, user_id, status, active, consumer_generation, "
                " created_at, updated_at) VALUES ('RUN-M7RECOV01','SES-M7RECOV01','U-2001','IN_PROGRESS',1,1,%s,%s)",
                (old_time, old_time),
            )
    finally:
        ctrl.close()

    conn = business_connect("intel", m3_db, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO analysis_tasks (analysis_id, tenant_id, env_id, user_id, session_id, run_id, question, "
                " status, mode, budget_json, plan_version, snapshot_id, report_id, created_at, finished_at) "
                "VALUES ('ANL-M7RECOV001','TNT-000001','ENV-000001','U-2001','SES-M7RECOV01','RUN-M7RECOV01',"
                " 'stale recovery test','RUNNING','rule','{}',1,NULL,NULL,%s,NULL)",
                (old_time,),
            )
            cur.execute(
                "INSERT INTO analysis_plans (analysis_id, plan_version, dag_json, reason, created_at) "
                "VALUES ('ANL-M7RECOV001',1,'{}','stale_test',%s)", (old_time,),
            )
            cur.execute(
                "INSERT INTO task_nodes (node_id, analysis_id, plan_version, agent_role, scene, status, "
                " skip_reason, result_digest, error_code, started_at, ended_at) "
                "VALUES ('ND-M7RECOV-A01','ANL-M7RECOV001',1,'coordinator','REPLENISHMENT','RUNNING',NULL,NULL,NULL,%s,NULL)",
                (old_time,),
            )
    finally:
        conn.close()

    first = recover_stale_analyses(m3_db, control_db, now=current, threshold_s=120)
    assert first["recovered"] == 1 and first["analysis_ids"] == ["ANL-M7RECOV001"]

    def rows(db: str, sql: str):
        c = business_connect("intel", db, autocommit=True, dict_cursor=True)
        try:
            with c.cursor() as cur:
                cur.execute(sql)
                return list(cur.fetchall())
        finally:
            c.close()

    task = rows(m3_db, "SELECT status, finished_at FROM analysis_tasks WHERE analysis_id='ANL-M7RECOV001'")[0]
    assert task["status"] == "FAILED" and task["finished_at"] is not None
    node = rows(m3_db, "SELECT status, error_code FROM task_nodes WHERE node_id='ND-M7RECOV-A01'")[0]
    assert node["status"] == "FAILED" and node["error_code"] == "WORKER_RESTARTED"

    c2 = connect_root(control_db)
    try:
        with c2.cursor() as cur:
            cur.execute("SELECT status, active, error_code FROM runs WHERE run_id='RUN-M7RECOV01'")
            run = cur.fetchone()
    finally:
        c2.close()
    assert run[0] == "FAILED" and run[1] == 0 and run[2] == "WORKER_RESTARTED"

    log = EventLog(control_database=control_db)
    events = log.replay("RUN-M7RECOV01")
    assert [e["kind"] for e in events] == ["run.failed"]
    assert events[0]["payload"]["error_code"] == "WORKER_RESTARTED"

    second = recover_stale_analyses(m3_db, control_db, now=current, threshold_s=120)
    assert second["recovered"] == 0 and second["analysis_ids"] == []
    assert len(log.replay("RUN-M7RECOV01")) == 1