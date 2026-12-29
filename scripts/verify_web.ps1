Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
Push-Location (Join-Path $root "web")
try {
    pnpm lint
    if ($LASTEXITCODE -ne 0) { throw "web lint failed" }
    pnpm typecheck
    if ($LASTEXITCODE -ne 0) { throw "web typecheck failed" }
    pnpm test
    if ($LASTEXITCODE -ne 0) { throw "web test failed" }
    pnpm build
    if ($LASTEXITCODE -ne 0) { throw "web build failed" }
    Write-Output "WEB GATE OK: lint + typecheck + test + build"
}
finally {
    Pop-Location
}