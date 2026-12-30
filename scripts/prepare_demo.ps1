param(
    [string]$Python = ""
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if (-not $Python) {
    if ($env:ASA_PYTHON) {
        $Python = $env:ASA_PYTHON
    } elseif (Test-Path "D:\python3.13\python.exe") {
        $Python = "D:\python3.13\python.exe"
    } else {
        $Python = "python"
    }
}

Write-Host "[M11/M15] prepare demo data (dev only): restore canonical snapshot, seed workflow, then seed v3 in-transit demo snapshot"
& $Python "scripts\seed_demo_in_transit.py" --restore
if ($LASTEXITCODE -ne 0) {
    Write-Host "prepare_demo failed: seed_demo_in_transit.py --restore exit code $LASTEXITCODE"
    exit $LASTEXITCODE
}
& $Python "scripts\seed_demo_workflow.py"
if ($LASTEXITCODE -ne 0) {
    Write-Host "prepare_demo failed: seed_demo_workflow.py exit code $LASTEXITCODE"
    exit $LASTEXITCODE
}
& $Python "scripts\seed_demo_in_transit.py"
if ($LASTEXITCODE -ne 0) {
    Write-Host "prepare_demo failed: seed_demo_in_transit.py exit code $LASTEXITCODE"
    exit $LASTEXITCODE
}

Write-Host ""
Write-Host "演示数据已就绪（仅写入本机 dev 库；重复运行会复用已有 PENDING gate，已消费则新建一条）。"
Write-Host "下一步：1) 确认 Runtime API :8030 与 Web 工作台已启动（开发 :5173 / 静态代理 :5174）。"
Write-Host "        2) 以 A-01（MANAGER）打开 /approvals 审批补货申请（可部分批准 SKU）。"
Write-Host "        3) 切换 U-1005（EXECUTOR）在待执行队列触发执行，再查看回执与回读核对。"
Write-Host "详细演示步骤见 docs\12_演示脚本.md 与 docs\11_工作台手工验收清单.md。"
