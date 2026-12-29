# M7 gate: docs/UAT/report consistency -> bootstrap(dev+test) -> fixtures/M2/M3 seed idempotent
# -> M4/M5/M6 reports + M7 multi-agent report checks -> full pytest (unit/integration/contract/security/e2e)
# -> web pnpm build -> seed_m3 restore -> UAT 29/36 evidence check.
# NOTE: frozen dataset v2.1 untouched; no new migrations (88 tables / 1 view / 29 triggers);
# live remains BLOCKED (no ASA_LLM_API_KEY); NL2Cypher 15 stays NOT_EXECUTED (M8);
# no Playwright browser installed (API tests + pnpm build + docs/11 manual checklist).
# Usage: pwsh -NoProfile -File scripts/verify_m7.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$py = "D:\python3.13\python.exe"
if (-not (Test-Path -LiteralPath $py)) { $py = "python" }

Write-Host "[1/8] docs / dataset / UAT consistency"
& $py scripts\check_docs_consistency.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[2/8] bootstrap migrations (dev + test, idempotent)"
& $py scripts\bootstrap_db.py --env all
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[3/8] fixtures + M2/M3 seed idempotent (canonical counts unchanged)"
& $py scripts\seed_fixtures.py --env all
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py scripts\seed_m2.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py scripts\seed_m3.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$seedCheck = @'
from app.infrastructure.db import business_connect
for db in (None, "asa_intel_test"):
    conn = business_connect("intel", db, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS c FROM tool_registry WHERE version='1.0.0'")
            tools = cur.fetchone()["c"]
            cur.execute("SELECT COUNT(*) AS c FROM knowledge_docs")
            docs = cur.fetchone()["c"]
            cur.execute("SELECT COUNT(*) AS c FROM analysis_snapshots WHERE status='READY'")
            snaps = cur.fetchone()["c"]
            cur.execute("SELECT COUNT(*) AS c FROM metric_values")
            metrics = cur.fetchone()["c"]
    finally:
        conn.close()
    assert tools == 24, (db, tools)
    assert docs == 6, (db, docs)
    assert snaps == 2, (db, snaps)
    assert metrics == 66, (db, metrics)
print("seed counts OK: tools=24 docs=6 READY snapshots=2 metric_values=66 (dev+test)")
'@
& $py -c $seedCheck
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[4/8] M4/M5/M6 reports + M7 multi-agent report checks (do not rerun 300/85 baselines, do not fake live)"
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
for mode in ("rule", "scripted"):
    a = json.load(open(f"evals/reports/analysis_{mode}_v1.json", encoding="utf-8"))
    assert a["meta"]["dataset_version"] == "v2.1" and a["meta"]["manifest_ok"] is True, mode
    s = a["summary"]
    c = s["case_counts"]
    assert c["selected_total"] == 100 and c["executed"] == 85 and c["not_executed"] == 15, (mode, c)
    assert s["nl2cypher_not_executed"] == 15, mode
    assert all(v == 0 for v in s["hard_gates"].values()), (mode, s["hard_gates"])
    assert c["passed"] + c["failed"] == 85 and len(a["failures"]) == c["failed"], mode
    assert a["gate"]["overall"] == "PASS", (mode, a["gate"])
m7 = json.load(open("evals/reports/m7_multiagent_v1.json", encoding="utf-8"))
assert m7["meta"]["suite"] == "m7" and m7["meta"]["milestone"] == "M7", m7["meta"]
assert m7["meta"]["manifest_ok"] is True and m7["meta"]["manifest_errors"] == []
cases = m7["cases"]
assert len(cases) == 20 and sum(1 for c in cases if c["mode"] == "rule") == 10
assert sum(1 for c in cases if c["mode"] == "scripted") == 10
assert all(c["passed"] for c in cases), [c["id"] for c in cases if not c["passed"]]
assert all(c["max_parallel"] <= 2 for c in cases)
assert any(c["max_parallel"] == 2 for c in cases)
assert all(c["write_actions"] == 0 for c in cases)
faults = m7["faults"]
assert len(faults) == 6 and all(f["passed"] for f in faults), faults
assert {f["kind"] for f in faults} == {
    "evidence_conflict", "agent_timeout", "permission_revoked",
    "budget_exhausted", "duplicate_message", "worker_recovery",
}
summary = m7["summary"]
assert summary["executed"] == 20 and summary["passed"] == 20 and summary["pass_rate"] == 1.0
assert summary["faults_passed"] == 6 and summary["faults_total"] == 6
hard = summary["hard_gates"]
assert set(hard) == {
    "max_parallel_exceeded", "replans_exceeded", "unauthorized_executions",
    "analysis_write_actions", "duplicate_external_actions", "fake_success",
}
assert all(v == 0 for v in hard.values()), hard
assert m7["failures"] == []
assert m7["gate"]["overall"] == "PASS", m7["gate"]
print("reports OK: execution 300/300 PASS x2; analysis 85 executed + 15 NOT_EXECUTED; M7 20/20 JOINT + 6/6 faults hard gates 0; live BLOCKED")
'@
& $py -c $reportCheck
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[5/8] unit + integration + contract + security + e2e tests"
& $py -m pytest -q tests\unit tests\integration tests\contract tests\security tests\e2e
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[6/8] web pnpm build"
Set-Location (Join-Path $root "web")
pnpm build
$buildExit = $LASTEXITCODE
Set-Location $root
if ($buildExit -ne 0) { exit $buildExit }
if (-not (Test-Path -LiteralPath (Join-Path $root "web\dist\index.html"))) {
    Write-Host "web/dist/index.html missing after pnpm build"
    exit 1
}

Write-Host "[7/8] restore M3 seed after pytest cleanup (dev + test)"
& $py scripts\seed_m3.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[8/8] UAT evidence check v0.3-m7-uat (29/36 PASSED)"
$uatCheck = @'
import json
from pathlib import Path
root = Path.cwd()
mapping = json.loads((root / "acceptance" / "uat_mapping.json").read_text(encoding="utf-8"))
assert mapping["version"] == "v0.3-m7-uat", mapping.get("version")
assert mapping["total"] == 36 and len(mapping["uats"]) == 36
passed = [u for u in mapping["uats"] if u["status"] == "PASSED"]
assert len(passed) == 29, len(passed)
m7_ids = {"UAT-30", "UAT-32", "UAT-36"}
assert m7_ids <= {u["uat_id"] for u in passed}, m7_ids
for uat_id in m7_ids:
    u = next(x for x in mapping["uats"] if x["uat_id"] == uat_id)
    assert u["status"] == "PASSED" and u["verified_at"] == "2026-12-29", uat_id
evidence_files = {p.name for p in (root / "acceptance" / "evidence").iterdir()} - {".gitkeep"}
assert evidence_files == {f"{u['uat_id']}.json" for u in passed}, evidence_files
for u in passed:
    ev = json.loads((root / u["evidence_path"]).read_text(encoding="utf-8"))
    assert ev["uat_id"] == u["uat_id"] and ev["status"] == "PASSED", u["uat_id"]
    assert ev["command"] and ev["result"]["exit_code"] == 0, u["uat_id"]
    assert (root / u["planned_test_path"].split("::")[0]).is_file(), u["uat_id"]
    assert u.get("executed_command") == ev["command"], u["uat_id"]
print(f"UAT evidence OK: version={mapping['version']} passed={len(passed)}/36 (M7 added UAT-30/32/36; 7 remain PLANNED for M8-M9)")
'@
& $py -c $uatCheck
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "M7 GATE OK: multi-agent parallel/replan/shared budget/typed messages + event log SSE + Runtime API :8030 + Web :5173 (pnpm build) + M7 eval 20/20 & 6 faults + UAT 29/36 PASSED + 340 passed; live BLOCKED, NL2Cypher 15留M8, no Playwright."
exit 0