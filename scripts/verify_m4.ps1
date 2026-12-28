# M4 gate: docs consistency + idempotent seeds + eval runner + full tests + test-schema M4 write-loop smoke.
# NOTE: 300/90/400-case rule baseline remains NOT_EXECUTED (frozen dataset conflicts pending v2.1),
# UAT-01-36 remain PLANNED, and real NVIDIA live has not been executed yet; M4 is NOT claiming those exits.
# Usage: pwsh -NoProfile -File scripts/verify_m4.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$py = "D:\python3.13\python.exe"
if (-not (Test-Path -LiteralPath $py)) { $py = "python" }

Write-Host "[1/6] docs/dataset/UAT consistency"
& $py scripts\check_docs_consistency.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[2/6] fixtures + supply + trade + M2 + M3 seeds (idempotent)"
& $py scripts\seed_fixtures.py --env all
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py scripts\seed_supply.py --env all
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py scripts\seed_trade.py --env all
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py scripts\seed_m2.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py scripts\seed_m3.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[3/6] eval runner (manifest + rule-core golden; dataset report honestly NOT_EXECUTED)"
& $py -m evals.run --suite supply --mode rule --out evals\reports\supply_rule_v1.md
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$evalCheck = @'
import json
r = json.load(open("evals/reports/supply_rule_v1.json", encoding="utf-8"))
assert r["meta"]["manifest_ok"] is True, "manifest invalid"
assert r["gate"]["rule_core_passed"] is True, "rule-core golden failed"
assert r["gate"]["overall"] == "NOT_EXECUTED", "dataset suite must stay honestly NOT_EXECUTED"
assert r["summary"]["case_counts"]["executed"] == 0
print("eval report OK: manifest=PASS rule_core=PASS dataset=NOT_EXECUTED (pending v2.1 dataset upgrade)")
'@
& $py -c $evalCheck
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[4/6] unit + integration + contract tests"
& $py -m pytest -q tests\unit tests\integration tests\contract
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[5/6] restore M3 seed after pytest cleanup and verify counts (dev + test)"
& $py scripts\seed_m3.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$seedCheck = @'
import sys
sys.path.insert(0, ".")
from scripts import _env
from tests.conftest import connect_root
_env.load_env()
for db in ("asa_intel", "asa_intel_test"):
    conn = connect_root(db)
    try:
        with conn.cursor() as c:
            c.execute("SELECT COUNT(*) FROM tool_registry WHERE status='ACTIVE'")
            tools = int(c.fetchone()[0])
            c.execute("SELECT COUNT(*) FROM knowledge_docs WHERE status='ACTIVE' AND doc_id IN ('DOC-RET-T1','DOC-RET-T1S','DOC-RET-T2','DOC-SUP-T1','DOC-SUP-T1S','DOC-SUP-T2')")
            docs = int(c.fetchone()[0])
            c.execute("SELECT COUNT(*) FROM analysis_snapshots WHERE status='READY'")
            snaps = int(c.fetchone()[0])
            c.execute("SELECT COUNT(*) FROM metric_values mv JOIN analysis_snapshots s ON s.snapshot_id=mv.snapshot_id WHERE s.status='READY' AND s.tenant_id IN ('TNT-000001','TNT-000002') AND s.env_id IN ('ENV-000001','ENV-000003')")
            metrics = int(c.fetchone()[0])
    finally:
        conn.close()
    assert tools == 24, f"{db} active tool_registry expected 24 got {tools}"
    assert docs == 6, f"{db} seeded knowledge docs expected 6 got {docs}"
    assert snaps == 2, f"{db} READY analysis_snapshots expected 2 got {snaps}"
    assert metrics == 66, f"{db} metric_values expected 66 got {metrics}"
    print(f"seed OK: {db} tools={tools} docs={docs} READY_snapshots={snaps} metric_values={metrics}")
'@
& $py -c $seedCheck
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[6/6] M4 test-schema stage->gate->apply->verify->review->reconcile->workbench smoke"
$smoke = @'
import sys, tempfile
from datetime import datetime, timedelta
from pathlib import Path
sys.path.insert(0, ".")
from app.agents.execution import ExecutionControl
from app.decisions.service import ChangeService
from app.execution.service import ExecutionService
from app.execution.workbench import WorkbenchService
from scripts import _env
from services.crm.service import CrmTicketService
from services.supply.service import SupplyService
from services.trade.service import TradeService
from tests.m4_support import clean_control_m4, reset_supply_trade_test

_env.load_env()
topo = _env.schema_topology()
control_db = topo["control"]["test_name"]
supply_db = topo["supply"]["test_name"]
trade_db = topo["trade"]["test_name"]
as_of = "2026-12-28T12:00:00+08:00"
now = datetime(2026, 12, 28, 12, 0)
reset_supply_trade_test(topo)
clean_control_m4(control_db)
try:
    with tempfile.TemporaryDirectory() as td:
        supply = SupplyService(database=supply_db)
        trade = TradeService(database=trade_db)
        crm = CrmTicketService(Path(td) / "crm_sandbox.sqlite3")
        changes = ChangeService(control_db, supply=supply, trade=trade)
        execution = ExecutionService(control_db, supply=supply, trade=trade, crm=crm)
        workbench = WorkbenchService(control_db, execution=execution)
        control = ExecutionControl(database=control_db)

        full = supply.plan_replenishment("WH-US-01", as_of=as_of)
        skus = [s["sku_id"] for s in full["suggestions"]][:2]
        plan = supply.plan_replenishment("WH-US-01", sku_ids=skus, as_of=as_of)
        run_id = control.create_run("SES-M4-SMOKE", "U-2001")
        stage = changes.stage_replenishment(
            "SES-M4-SMOKE", run_id, "U-2001", "WH-US-01", skus,
            plan_calc_id=plan["plan_calc_id"], as_of=as_of, now=now,
        )
        approved = changes.decide_gate(
            stage["gate_id"], decision="approve", decided_by="A-01", actor_role="MANAGER",
            consumer_generation=stage["consumer_generation"],
            decision_json={"approved_sku_ids": skus}, now=now,
        )
        assert approved["change_status"] == "APPROVED" and approved["task_status"] == "READY"
        applied = execution.apply_change(
            stage["change_id"], actor_role="X01", consumer_generation=3,
            idempotency_key=stage["change_id"], now=now + timedelta(minutes=1),
        )
        assert applied["state"] == "SUCCEEDED" and applied["receipt"]["approved_sku_ids"] == skus
        verified = execution.verify_change(stage["change_id"], now=now + timedelta(minutes=2))
        assert verified["verify_state"] == "OK"
        reviewed = execution.review_execution(stage["change_id"], now=now + timedelta(minutes=3))
        assert reviewed["verdict"] == "PASS"
        rec = execution.reconcile(now=now + timedelta(minutes=4))
        assert rec["ok"] is True and rec["duplicates"] == 0 and rec["amount_mismatches"] == 0 and rec["orphans"] == 0
        snap = workbench.snapshot(include_reconcile=False)
        target = [r for r in snap["receipts"] if r["change_id"] == stage["change_id"]]
        assert target and target[0]["state"] == "SUCCEEDED" and target[0]["verify_state"] == "OK"
        assert any(a["change_id"] == stage["change_id"] for a in snap["approvals"])
        print(
            f"M4 smoke OK: change={stage['change_id']} state={applied['state']} "
            f"verify={verified['verify_state']} review={reviewed['verdict']} "
            f"reconcile_ok={rec['ok']} workbench_receipts={len(snap['receipts'])}"
        )
finally:
    clean_control_m4(control_db)
    reset_supply_trade_test(topo)
'@
& $py -c $smoke
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[6/6] summary"
Write-Host "M4 GATE OK (5 controlled write actions, gate generation/subset/24h, UNKNOWN/pause/resume/recover, verify/review, reconcile 0/0/0, workbench read model)"
Write-Host "WARNING: 300/90/400-case rule+scripted baseline, minimal UAT, and real NVIDIA live run are NOT executed yet; UAT-01-36 remain PLANNED. See docs/07 M4 record."
exit 0