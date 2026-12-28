# M3 gate: docs consistency + idempotent seeds + full tests + M3 fixture restore + dev rule-mode chain smoke.
# NOTE: the frozen 300/400-case dataset rule baseline is still NOT executed (M2 legacy conflicts; requires M4/M5+);
# the report must keep recording NOT_EXECUTED, and UAT-01-36 stay PLANNED. M3 covers the minimal A01-A08 chain only.
# Usage: pwsh -NoProfile -File scripts/verify_m3.ps1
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
print("eval report OK: manifest=PASS rule_core=PASS dataset=NOT_EXECUTED (pending M4/M5+)")
'@
& $py -c $evalCheck
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[4/6] unit + integration + contract tests"
& $py -m pytest -q tests\unit tests\integration tests\contract
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[5/6] restore M3 test seed after pytest cleanup and verify counts (dev + test)"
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

Write-Host "[6/6] dev rule-mode A01-A08 analysis chain smoke"
$smoke = @'
import sys
sys.path.insert(0, ".")
from app.agents.engine import AnalysisEngine, AnalysisRequest
from app.agents.model_handlers import default_rule_handler, default_scripted_handler
from app.intelligence.model_gateway import ModelConfig, ModelGateway
from scripts import _env
from tests.conftest import connect_root
_env.load_env()
gateway = ModelGateway(
    ModelConfig(mode="rule"),
    rule_handler=default_rule_handler,
    scripted_handler=default_scripted_handler,
)
req = AnalysisRequest(
    tenant_id="TNT-000001", env_id="ENV-000001", user_id="U-2001",
    question="请为 WH-US-01 制定补货建议", warehouse_id="WH-US-01",
    as_of="2026-12-28T12:00:00+08:00",
)
res = AnalysisEngine(model_gateway=gateway).run(req)
assert res.status == "COMPLETED", res.to_dict()
assert res.mode == "rule" and res.effective_mode == "rule" and res.error_code is None
assert res.verdict == "PASS" and res.degraded is False
assert res.snapshot_id == "SNP-000001" and res.report_id
assert "134000" in res.summary
nodes = res.nodes
for role in ("coordinator", "evidence", "replenishment", "synthesis", "review"):
    assert nodes.get(role) == "COMPLETED", (role, nodes)
for role in ("fulfillment", "voc", "contribution"):
    assert nodes.get(role) == "SKIPPED", (role, nodes)
assert sorted(a["kind"] for a in res.artifacts) == [
    "ANALYSIS_REPORT", "EVIDENCE_BUNDLE", "PROPOSAL_BRIEF", "REVIEW_VERDICT",
]
assert res.usage["used"]["tool_calls"] == 4 and res.usage["used"]["model_calls"] == 2
conn = connect_root("asa_intel")
try:
    with conn.cursor() as c:
        c.execute("SELECT status FROM analysis_reports WHERE report_id=%s", (res.report_id,))
        row = c.fetchone()
        assert row is not None and row[0] == "FINAL", "dev report not FINAL"
        c.execute("SELECT COUNT(*) FROM audit_log WHERE trace_id=%s", (res.analysis_id,))
        audit_count = int(c.fetchone()[0])
        assert audit_count == 4, f"expected 4 tool audit rows got {audit_count}"
finally:
    conn.close()
print(f"M3 dev smoke OK: analysis={res.analysis_id} report={res.report_id} status={res.status} verdict={res.verdict} tools=4 models=2")
'@
& $py -c $smoke
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[6/6] summary"
Write-Host "M3 GATE OK (minimal A01-A08 chain; rule/scripted/live-degrade; REVISE<=1; control-plane boundaries; audit trace)"
Write-Host "WARNING: 90/300/400-case dataset rule baseline is NOT_EXECUTED (M2 legacy conflicts/data pending M4/M5+); UAT-01-36 remain PLANNED. See docs/07 M3 record."
exit 0