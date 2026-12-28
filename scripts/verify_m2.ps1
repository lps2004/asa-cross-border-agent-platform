# M2 core gate: docs consistency + idempotent seeds + eval runner rule core + full tests + seed verification.
# NOTE: the frozen 90/300/400-case dataset rule baseline is NOT executed in M2 (requires M3/M4 control plane);
# the report explicitly records NOT_EXECUTED and must not be treated as a passed exit gate.
# Usage: pwsh -NoProfile -File scripts/verify_m2.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$py = "D:\python3.13\python.exe"
if (-not (Test-Path -LiteralPath $py)) { $py = "python" }

Write-Host "[1/6] docs/dataset/UAT consistency"
& $py scripts\check_docs_consistency.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[2/6] fixtures + supply + trade + M2 seed (idempotent)"
& $py scripts\seed_fixtures.py --env all
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py scripts\seed_supply.py --env all
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py scripts\seed_trade.py --env all
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py scripts\seed_m2.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[3/6] eval runner (manifest + M2 rule-core golden; dataset report NOT_EXECUTED)"
& $py -m evals.run --suite supply --mode rule --out evals\reports\supply_rule_v1.md
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$evalCheck = @'
import json
r = json.load(open("evals/reports/supply_rule_v1.json", encoding="utf-8"))
assert r["meta"]["manifest_ok"] is True, "manifest invalid"
assert r["gate"]["rule_core_passed"] is True, "rule-core golden failed"
assert r["gate"]["overall"] == "NOT_EXECUTED", "dataset suite must stay honestly NOT_EXECUTED in M2"
assert r["summary"]["case_counts"]["executed"] == 0
print("eval report OK: manifest=PASS rule_core=PASS dataset=NOT_EXECUTED (pending M3/M4)")
'@
& $py -c $evalCheck
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[4/6] unit + integration + contract tests"
& $py -m pytest -q tests\unit tests\integration tests\contract
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[5/6] restore M2 test seed after pytest cleanup and verify counts"
& $py scripts\seed_m2.py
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
            c.execute("SELECT COUNT(*) FROM knowledge_docs WHERE status='ACTIVE' AND doc_id IN ('DOC-RET-T1','DOC-RET-T1S','DOC-RET-T2')")
            docs = int(c.fetchone()[0])
    finally:
        conn.close()
    assert tools == 24, f"{db} active tool_registry expected 24 got {tools}"
    assert docs == 3, f"{db} seeded knowledge docs expected 3 got {docs}"
    print(f"seed OK: {db} tools={tools} docs={docs}")
'@
& $py -c $seedCheck
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[6/6] summary"
Write-Host "M2 CORE GATE OK (pytest 133; rule-core PASS; manifest PASS)"
Write-Host "WARNING: 90/300/400-case dataset rule baseline is NOT_EXECUTED in M2 (pending M3/M4 control plane + dataset conflict resolution); UAT-07/11/12 remain PLANNED. See docs/07 M2 record."
exit 0