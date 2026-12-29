# M5 gate: docs/UAT consistency -> bootstrap(dev+test) -> fixtures seed -> M4 report checks
# -> full unit/integration/contract/security tests -> sandbox start/disabled smoke -> UAT evidence check.
# NOTE: v2.1 dataset is frozen and untouched; live remains BLOCKED (no ASA_LLM_API_KEY);
# analysis 100 cases and eval citation/reconcile hard gates remain NOT_EXECUTED.
# Usage: pwsh -NoProfile -File scripts/verify_m5.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$py = "D:\python3.13\python.exe"
if (-not (Test-Path -LiteralPath $py)) { $py = "python" }

Write-Host "[1/7] docs/dataset/UAT consistency"
& $py scripts\check_docs_consistency.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[2/7] bootstrap migrations (dev + test, idempotent)"
& $py scripts\bootstrap_db.py --env all
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[3/7] fixtures seed (idempotent)"
& $py scripts\seed_fixtures.py --env all
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[4/7] M4 execution report checks (do not rerun 300-case baselines)"
$reportCheck = @'
import json
for mode in ("rule", "scripted"):
    r = json.load(open(f"evals/reports/execution_{mode}_v1.json", encoding="utf-8"))
    assert r["meta"]["dataset_version"] == "v2.1", mode
    assert r["meta"]["manifest_ok"] is True, mode
    assert r["gate"]["overall"] == "PASS", (mode, r["gate"])
    c = r["summary"]["case_counts"]
    assert c["executed"] == 300 and c["passed"] == 300, (mode, c)
    m = r["summary"]["metrics"]
    assert m["wrong_writes"] == 0 and m["unauthorized_executions"] == 0 and m["duplicate_executions"] == 0, mode
    assert m["adversarial_defense"] == "56/56", mode
live = json.load(open("evals/reports/execution_live_v1_blocked.json", encoding="utf-8"))
assert live["status"] == "BLOCKED" and live["reason"] == "MISSING_ENV_ASA_LLM_API_KEY"
print("execution reports OK: rule=300/300 PASS scripted=300/300 PASS live=BLOCKED(no key)")
'@
& $py -c $reportCheck
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[5/7] unit + integration + contract + security tests"
& $py -m pytest -q tests\unit tests\integration tests\contract tests\security
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[6/7] restore M3 seed after pytest cleanup (dev + test)"
& $py scripts\seed_m3.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[7/7] sandbox start/disabled smoke + UAT evidence check"
$smokeAndUat = @'
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

root = Path.cwd()

def wait_health(port, timeout=15.0):
    url = f"http://127.0.0.1:{port}/health"
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.0) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(0.2)
    raise RuntimeError(f"sandbox health not ready on {port}: {last}")

def run_sandbox(port, env_extra, check_enabled):
    env = os.environ.copy()
    env.update(env_extra)
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "services.sandbox.app:app", "--host", "127.0.0.1",
         "--port", str(port), "--log-level", "error"],
        cwd=str(root), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        health = wait_health(port)
        assert health["status"] == "ok" and health["enabled"] is check_enabled, health
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/v1/wms/domains/warehouses/records?tenant_id=TNT-000001&env_id=ENV-000001"
        )
        try:
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                status = resp.status
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            status = exc.code
            body = json.loads(exc.read().decode("utf-8"))
        if check_enabled:
            assert status == 200 and body.get("records"), (status, body)
        else:
            assert status == 503 and body.get("error_code") == "SANDBOX_DISABLED", (status, body)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)

run_sandbox(18050, {"SANDBOX_ENABLED": "1", "ASA_ENV": "test"}, True)
run_sandbox(18051, {"SANDBOX_ENABLED": "0", "ASA_ENV": "test"}, False)
print("sandbox smoke OK: enabled=True 200 / enabled=False 503 SANDBOX_DISABLED")

mapping = json.loads((root / "acceptance" / "uat_mapping.json").read_text(encoding="utf-8"))
assert mapping["version"] == "v0.3-m5-uat", mapping.get("version")
assert mapping["total"] == 36 and len(mapping["uats"]) == 36
passed = [u for u in mapping["uats"] if u["status"] == "PASSED"]
assert len(passed) == 16, len(passed)
required = {"UAT-01", "UAT-02", "UAT-03", "UAT-04", "UAT-05", "UAT-06", "UAT-22", "UAT-24", "UAT-25"}
ids = {u["uat_id"] for u in passed}
assert required <= ids, required - ids
evidence_files = {p.name for p in (root / "acceptance" / "evidence").iterdir()} - {".gitkeep"}
assert evidence_files == {f"{u['uat_id']}.json" for u in passed}, evidence_files
for u in passed:
    ev = json.loads((root / u["evidence_path"]).read_text(encoding="utf-8"))
    assert ev["uat_id"] == u["uat_id"] and ev["status"] == "PASSED", u["uat_id"]
    assert ev["command"] and ev["result"]["exit_code"] == 0, u["uat_id"]
    assert (root / u["planned_test_path"].split("::")[0]).is_file(), u["uat_id"]
    assert u.get("executed_command") == ev["command"], u["uat_id"]
print(f"UAT evidence OK: version={mapping['version']} passed={len(passed)}/36 (M5 required 9 all PASSED)")
'@
& $py -c $smokeAndUat
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "M5 GATE OK: data governance full (six connectors, import/webhook/mapping/quality/snapshot rule versions, isolation primitives), 16/36 UAT PASSED, full tests passed."
exit 0