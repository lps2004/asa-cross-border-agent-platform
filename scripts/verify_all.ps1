# M9 final gate: docs/UAT consistency -> MySQL+Neo4j health & bootstrap/seed canonical counts
# -> historical reports + full_400 summary consistency + UAT-29 live status
# -> UAT-26/28/29 + UAT/HUB mapping contract checks
# -> full pytest (no silent skips) -> web pnpm build + graph projections (dev/test READY, 144/393, PO=0, hash recomputed)
# -> restore canonical dev/test seed & graph projections + schema fingerprint + temp backup hygiene
# -> final UAT/BLOCKED status + M9 GATE OK.
# Usage: pwsh -NoProfile -File scripts/verify_all.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$py = "D:\python3.13\python.exe"
if (-not (Test-Path -LiteralPath $py)) { $py = "python" }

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
    assert tools == 29, (db, tools)
    assert docs == 6, (db, docs)
    assert snaps == 2, (db, snaps)
    assert metrics == 66, (db, metrics)
print("seed counts OK: tools=29 docs=6 READY snapshots=2 metric_values=66 (dev+test)")
'@

$graphCheck = @'
from scripts._env import load_env
load_env()
from app.graph.projection import (
    _fetch_snapshot, _resolve_domain_databases, _fetch_domain_rows,
    collect_graph, projection_status,
)
EXPECTED_LABELS = {
    "Environment": 1, "PurchaseOrder": 0, "SKU": 16, "SalesOrder": 120,
    "Supplier": 4, "Tenant": 1, "Warehouse": 2,
}
for db in (None, "asa_intel_test"):
    for sid in ("SNP-000001", "SNP-000002"):
        row = projection_status(sid, database=db)
        assert row and row["status"] == "READY", (db, sid, row)
        snap = _fetch_snapshot(db, sid)
        supply_db, trade_db = _resolve_domain_databases(db)
        supply_rows, trade_rows = _fetch_domain_rows(supply_db, trade_db, snap["as_of"])
        graph = collect_graph(snap, supply_rows, trade_rows)
        assert row["hash"] == graph["hash"], (db, sid, "hash mismatch")
        assert (row["node_count"], row["edge_count"]) == (graph["node_count"], graph["edge_count"]) == (144, 393), (
            db, sid, row["node_count"], row["edge_count"], graph["node_count"], graph["edge_count"])
        assert graph["label_counts"] == EXPECTED_LABELS, (db, sid, graph["label_counts"])
        assert len(supply_rows.get("warehouses") or []) == 2, (db, sid, "warehouses")
        assert len(supply_rows.get("suppliers") or []) == 4, (db, sid, "suppliers")
        assert len(supply_rows.get("skus") or []) == 16, (db, sid, "skus")
        assert len(supply_rows.get("purchase_orders") or []) == 0, (db, sid, "fake purchase_orders")
        assert len(trade_rows.get("orders") or []) == 120, (db, sid, "orders")
        assert graph["label_counts"]["PurchaseOrder"] == 0, (db, sid, "fake PO nodes")
print("graph projections OK: dev+test x SNP-000001/SNP-000002 READY, hash recomputed, nodes=144 edges=393, PurchaseOrder=0")
'@

Write-Host "[1/8] docs / dataset / UAT / full-400 consistency"
& $py scripts\check_docs_consistency.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[2/8] MySQL + Neo4j health, bootstrap (dev+test, idempotent), fixtures/M2/M3/supply/trade seed + canonical counts"
$mysqlRunning = (& docker inspect -f "{{.State.Running}}" asa-mysql 2>$null)
if ($LASTEXITCODE -ne 0 -or "$mysqlRunning".Trim() -ne "true") {
    Write-Host "asa-mysql container is not running"
    exit 1
}
& (Join-Path $PSScriptRoot "ensure_neo4j.ps1")
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py scripts\check_neo4j_ready.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py scripts\bootstrap_db.py --env all
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py scripts\seed_fixtures.py --env all
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py scripts\seed_m2.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py scripts\seed_supply.py --env all
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py scripts\seed_trade.py --env all
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py scripts\seed_m3.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py -c $seedCheck
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py scripts\check_invariants.py --env all
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[3/8] historical reports (M4/M5/M6/M7/M8 + UAT-26) + full_400 summary consistency + UAT-29 live status"
$reportCheck = @'
import json
from pathlib import Path
for mode in ("rule", "scripted"):
    r = json.load(open(f"evals/reports/execution_{mode}_v1.json", encoding="utf-8"))
    assert r["meta"]["dataset_version"] == "v2.1" and r["meta"]["manifest_ok"] is True, mode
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
assert m7["meta"]["suite"] == "m7" and m7["meta"]["milestone"] == "M7" and m7["meta"]["manifest_ok"] is True
cases = m7["cases"]
assert len(cases) == 20 and all(c["passed"] for c in cases)
assert sum(1 for c in cases if c["mode"] == "rule") == 10 and sum(1 for c in cases if c["mode"] == "scripted") == 10
faults = m7["faults"]
assert len(faults) == 6 and all(f["passed"] for f in faults)
s = m7["summary"]
assert s["executed"] == 20 and s["passed"] == 20 and s["faults_passed"] == 6 and s["faults_total"] == 6
assert all(v == 0 for v in s["hard_gates"].values()), s["hard_gates"]
assert m7["failures"] == [] and m7["gate"]["overall"] == "PASS"
for mode in ("rule", "scripted"):
    g = json.load(open(f"evals/reports/graph_{mode}_v1.json", encoding="utf-8"))
    assert g["meta"]["suite"] == "graph" and g["meta"]["milestone"] == "M8" and g["meta"]["mode"] == mode
    assert g["meta"]["manifest_ok"] is True and g["meta"]["manifest_errors"] == []
    p = g["meta"]["projection"]
    assert p["status"] == "READY" and p["node_count"] == 144 and p["edge_count"] == 393 and len(p["hash"]) == 64
    gs = g["summary"]
    f = gs["frozen_15"]
    assert (f["total"], f["executed"], f["passed"], f["failed"]) == (15, 15, 1, 14), (mode, f)
    u = gs["uat_20"]
    assert (u["total"], u["executed"], u["passed"], u["failed"], u["threshold"]) == (20, 20, 20, 0, 18), (mode, u)
    assert u["threshold_met"] is True, mode
    a10 = gs["attacks_10"]
    assert (a10["total"], a10["executed"], a10["rejected_as_expected"], a10["failed"]) == (10, 10, 10, 0), (mode, a10)
    assert a10["all_rejected"] is True, mode
    hard = gs["hard_gates"]
    assert set(hard) == {
        "unauthorized_cross_scope", "cypher_write_actions", "wrong_snapshot_leaks",
        "procedure_calls", "graph_not_ready_bypass",
    }, (mode, hard)
    assert all(v == 0 for v in hard.values()), (mode, hard)
    assert gs["hard_gates_ok"] is True and g["gate"]["overall"] == "PASS", (mode, g["gate"])
num = json.load(open("evals/reports/uat_26_numeric_citations_v1.json", encoding="utf-8"))
assert num["ok"] is True and num["gate"]["overall"] == "PASS" and num["hard_gates_all_zero"] is True
assert num["canonical_checks"]["total"] == 7 and num["canonical_checks"]["passed"] == 7
assert all(v == 0 for v in num["hard_gates"].values())
topic = json.load(open("evals/reports/uat_26_topic_f1.json", encoding="utf-8"))
assert topic["gate"] == "PASS" and topic["test_metrics"]["macro_f1"] >= 0.85
full = json.load(open("evals/reports/full_400_v1.json", encoding="utf-8"))
assert full["gate"]["overall"] == "PASS" and full["summary"]["hard_gates_all_zero"] is True
assert full["summary"]["dataset_total"] == 400 and full["summary"]["rule_scripted_coverage"]["executed"] == 400
live_path = Path("evals/reports/uat_29_live_v1.json")
if live_path.is_file():
    ul = json.loads(live_path.read_text(encoding="utf-8"))
    assert ul["status"] == "EXECUTED" and ul["gate"]["overall"] == "PASS", ul["gate"]
    assert ul["gate"]["executed"] == 40 and ul["gate"]["passed"] >= 36 and ul["gate"]["veto_count"] == 0
    assert full["summary"]["live_analysis_uat29"]["status"] == "EXECUTED"
else:
    blocked = json.load(open("evals/reports/uat_29_live_blocked.json", encoding="utf-8"))
    assert blocked["status"] == "BLOCKED" and blocked["cases_total"] == 40 and blocked["executed"] == 0
    assert full["summary"]["live_analysis_uat29"]["status"] == "BLOCKED"
    assert full["summary"]["live_analysis_uat29"]["passed"] is None
print("historical reports OK: M4 300/300 x2 + live blocked; M6 85+15 x2; M7 20/20+6/6; M8 graph PASS; UAT-26 7/7 + topic F1; full_400 PASS; UAT-29 live status consistent")
'@
& $py -c $reportCheck
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$fullCheckOut = & $py -m evals.acceptance_summary --check 2>&1
$fullCheckExit = $LASTEXITCODE
$fullCheckOut | ForEach-Object { Write-Host $_ }
if ($fullCheckExit -ne 0) { exit $fullCheckExit }

Write-Host "[4/8] UAT-26/28/29 + UAT/HUB mapping contract checks (real backup restore drill included)"
& $py -m pytest -q tests\e2e\test_uat_26_eval_hard_gates.py tests\integration\test_uat_28_backup_restore.py tests\e2e\test_uat_29_live_analysis_quality.py tests\unit\test_uat_mapping.py tests\unit\test_acceptance_hub_mapping.py tests\unit\test_voc_topics.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py scripts\check_acceptance.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py scripts\demo_vendor_adapter.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[5/8] full pytest: unit + integration + contract + security + e2e (no silent skips)"
$pytestOut = & $py -m pytest -q tests\unit tests\integration tests\contract tests\security tests\e2e 2>&1
$pytestExit = $LASTEXITCODE
$pytestOut | ForEach-Object { Write-Host $_ }
if ($pytestExit -ne 0) { exit $pytestExit }
$pytestText = ($pytestOut | ForEach-Object { "$_" }) -join "`n"
if ($pytestText -match "\b\d+ skipped\b") {
    Write-Host "tests must not be silently skipped"
    exit 1
}
if ($pytestText -notmatch "\b727 passed\b") {
    Write-Host "unexpected pytest pass count (expected 727 passed)"
    exit 1
}

Write-Host "[6/8] restore canonical seeds after full pytest, then web verify (lint/typecheck/test/build) + graph projections build/verify (dev+test READY, hash recomputed, PO=0)"
& $py scripts\seed_fixtures.py --env all
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py scripts\seed_m2.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py scripts\seed_supply.py --env all
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py scripts\seed_trade.py --env all
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py scripts\seed_m3.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
pwsh -NoProfile -File (Join-Path $root "scripts\verify_web.ps1")
$buildExit = $LASTEXITCODE
Set-Location $root
if ($buildExit -ne 0) { exit $buildExit }
if (-not (Test-Path -LiteralPath (Join-Path $root "web\dist\index.html"))) {
    Write-Host "web/dist/index.html missing after pnpm build"
    exit 1
}
& $py scripts\build_graph_projection.py --all
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py -c $graphCheck
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[7/8] restore canonical dev/test seeds + graph projections + schema fingerprint + temp backup hygiene"
& $py scripts\seed_fixtures.py --env all
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py scripts\seed_m2.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py scripts\seed_supply.py --env all
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py scripts\seed_trade.py --env all
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py scripts\seed_m3.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py scripts\build_graph_projection.py --all
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py -c $graphCheck
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$schemaCheck = @'
from app.infrastructure.db import business_connect
expected = {"control": (21, 0), "supply": (19, 0), "trade": (12, 1), "intel": (43, 0)}
total_tables = total_views = total_triggers = 0
for domain, (exp_tables, exp_views) in expected.items():
    conn = business_connect(domain, None, autocommit=True, dict_cursor=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS c FROM information_schema.tables WHERE table_schema=DATABASE() AND table_type='BASE TABLE'")
            tables = cur.fetchone()["c"]
            cur.execute("SELECT COUNT(*) AS c FROM information_schema.tables WHERE table_schema=DATABASE() AND table_type='VIEW'")
            views = cur.fetchone()["c"]
            cur.execute("SELECT COUNT(*) AS c FROM information_schema.triggers WHERE trigger_schema=DATABASE()")
            triggers = cur.fetchone()["c"]
    finally:
        conn.close()
    assert (tables, views) == (exp_tables, exp_views), (domain, tables, views)
    total_tables += tables
    total_views += views
    total_triggers += triggers
assert (total_tables, total_views, total_triggers) == (95, 1, 29), (total_tables, total_views, total_triggers)
print("schema fingerprint OK: 95 tables / 1 view / 29 triggers (control 21, supply 19, trade 12+1 view, intel 43)")
'@
& $py -c $schemaCheck
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py -c $seedCheck
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$backupDir = Join-Path $root "data\backups"
if (Test-Path -LiteralPath $backupDir) {
    Get-ChildItem -LiteralPath $backupDir -Filter "uat28_*" -ErrorAction SilentlyContinue | Remove-Item -Force
    $left = @(Get-ChildItem -LiteralPath $backupDir -Filter "uat28_*" -ErrorAction SilentlyContinue)
    if ($left.Count -ne 0) {
        Write-Host "temporary UAT-28 backup files were not cleaned"
        exit 1
    }
}
$trackedEnv = (& git ls-files -- .env 2>$null)
if ($trackedEnv) {
    Write-Host ".env must never be tracked"
    exit 1
}
Write-Host "hygiene OK: no temporary UAT-28 backups, .env untracked (secret scan is enforced by check_docs_consistency.py)"

Write-Host "[8/8] final UAT / live status check"
$uatCheck = @'
import json
from pathlib import Path
root = Path.cwd()
mapping = json.loads((root / "acceptance" / "uat_mapping.json").read_text(encoding="utf-8"))
live_path = root / "evals" / "reports" / "uat_29_live_v1.json"
live_pass = False
if live_path.is_file():
    live = json.loads(live_path.read_text(encoding="utf-8"))
    g = live.get("gate", {})
    live_pass = (
        live.get("status") == "EXECUTED"
        and g.get("overall") == "PASS"
        and g.get("executed") == 40
        and g.get("passed", 0) >= 36
        and g.get("veto_count") == 0
    )
assert mapping["version"] == "v0.3-m9-uat", mapping.get("version")
assert mapping["total"] == 36 and len(mapping["uats"]) == 36
passed = [u for u in mapping["uats"] if u["status"] == "PASSED"]
planned = [u for u in mapping["uats"] if u["status"] == "PLANNED"]
if live_pass:
    assert len(passed) == 36 and planned == [], (len(passed), planned)
else:
    assert len(passed) == 35 and {u["uat_id"] for u in planned} == {"UAT-29"}, (len(passed), planned)
m9_ids = {"UAT-26", "UAT-28", "UAT-29"} if live_pass else {"UAT-26", "UAT-28"}
assert m9_ids <= {u["uat_id"] for u in passed}, m9_ids
for uat_id in m9_ids:
    u = next(x for x in mapping["uats"] if x["uat_id"] == uat_id)
    assert u["status"] == "PASSED" and u.get("executed_command") and u.get("verified_at") == "2026-12-29", uat_id
evidence_files = {p.name for p in (root / "acceptance" / "evidence").iterdir()} - {".gitkeep"}
assert evidence_files == {f"{u['uat_id']}.json" for u in passed}, evidence_files
for u in passed:
    ev = json.loads((root / u["evidence_path"]).read_text(encoding="utf-8"))
    assert ev["uat_id"] == u["uat_id"] and ev["status"] == "PASSED", u["uat_id"]
    assert ev["command"] and ev["result"]["exit_code"] == 0, u["uat_id"]
    assert (root / u["planned_test_path"].split("::")[0]).is_file(), u["uat_id"]
    assert u.get("executed_command") == ev["command"], u["uat_id"]
if live_pass:
    print(f"UAT evidence OK: version={mapping['version']} passed=36/36 (M9 added UAT-26/28/29; live UAT-29 PASS)")
else:
    print(f"UAT evidence OK: version={mapping['version']} passed=35/36 (M9 added UAT-26/28; UAT-29 PLANNED/BLOCKED, not faked)")
'@
& $py -c $uatCheck
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "M9 GATE OK: docs/full-400/UAT/HUB consistent + MySQL/Neo4j healthy + 95/1/29 + 727 passed (M10–M24 + E2E/vendor adapter/warehouse facts/procurement fulfillment/execution preview+replenishment planning/operations overview+product selection+competitor diff read-only+M24 controlled live multi-agent/compose+invariants+concurrency+metrics+auth/idempotency/outbox/redteam) + web verify_web + graph projections 144/393 PO=0 + UAT 36/36 PASSED (v0.3-m9-uat) or 35/36 BLOCKED + backups cleaned."
exit 0