#requires -Version 5.1
<#
.SYNOPSIS
Ensures the local ASA Neo4j 5.26 container is running on 127.0.0.1:17687 (bolt) / 17474 (browser).
Credentials are read from environment variables or the local ignored .env file and never printed.
#>
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$envFile = Join-Path $Root ".env"
if (Test-Path -LiteralPath $envFile) {
    Get-Content -LiteralPath $envFile | ForEach-Object {
        $line = $_.Trim()
        if ($line -and -not $line.StartsWith("#") -and $line.Contains("=")) {
            $k, $v = $line.Split("=", 2)
            $k = $k.Trim(); $v = $v.Trim().Trim('"').Trim("'")
            if ($k -and -not [Environment]::GetEnvironmentVariable($k)) {
                [Environment]::SetEnvironmentVariable($k, $v, "Process")
            }
        }
    }
}
$AdminPassword = $env:ASA_NEO4J_ADMIN_PASSWORD
if (-not $AdminPassword) { throw "ASA_NEO4J_ADMIN_PASSWORD is required (set it in local .env)" }
$Name = if ($env:ASA_NEO4J_CONTAINER) { $env:ASA_NEO4J_CONTAINER } else { "asa-neo4j" }
$Image = "neo4j:5.26"

$existing = docker ps -a --filter "name=^/${Name}$" --format "{{.Names}}"
if (-not $existing) {
    docker run -d --name $Name `
        -p 127.0.0.1:17687:7687 -p 127.0.0.1:17474:7474 `
        -e "NEO4J_AUTH=neo4j/$AdminPassword" `
        -e "NEO4J_server_memory_heap_initial__size=256m" `
        -e "NEO4J_server_memory_heap_max__size=512m" `
        -e "NEO4J_server_memory_pagecache_size=256m" `
        -v "asa_neo4j_data:/data" $Image | Out-Null
} else {
    $state = (docker inspect -f "{{.State.Running}}" $Name).Trim()
    if ($state -ne "true") { docker start $Name | Out-Null }
}
$deadline = (Get-Date).AddSeconds(90)
$ok = $false
while ((Get-Date) -lt $deadline) {
    $health = (docker inspect -f "{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}" $Name 2>$null)
    if ($health -match "healthy|running") {
        $probe = & D:\python3.13\python.exe "$Root\scripts\check_neo4j_ready.py" --admin 2>$null
        if ($LASTEXITCODE -eq 0) { $ok = $true; break }
    }
    Start-Sleep -Seconds 2
}
if (-not $ok) { throw "Neo4j container $Name did not become ready within 90s" }
& D:\python3.13\python.exe "$Root\scripts\init_neo4j_roles.py"
if ($LASTEXITCODE -ne 0) { throw "Neo4j role bootstrap failed" }
& D:\python3.13\python.exe "$Root\scripts\check_neo4j_ready.py"
if ($LASTEXITCODE -ne 0) { throw "Neo4j reader readiness probe failed" }
Write-Host "NEO4J OK: container=$Name uri=bolt://127.0.0.1:17687 browser=http://127.0.0.1:17474"