# M1 gate: docs/dataset/UAT consistency + idempotent seed checks + unit/integration/contract tests.
# Usage: pwsh -NoProfile -File scripts/verify_m1.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$py = "D:\python3.13\python.exe"
if (-not (Test-Path -LiteralPath $py)) { $py = "python" }

Write-Host "[1/5] docs/dataset/UAT consistency"
& $py scripts\check_docs_consistency.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[2/5] fixtures seed (idempotent)"
& $py scripts\seed_fixtures.py --env all
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[3/5] supply seed (idempotent)"
& $py scripts\seed_supply.py --env all
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[4/5] trade seed (idempotent)"
& $py scripts\seed_trade.py --env all
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[5/5] unit + integration + contract tests"
& $py -m pytest -q tests\unit tests\integration tests\contract
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "M1 GATE OK"
exit 0