# M8 gate: docs/UAT consistency -> Neo4j health -> bootstrap(dev+test) -> fixtures/M2/M3 seed idempotent
# -> build & verify dev/test graph projections (hash/counts/no fake PO) -> historical M4/M5/M6/M7 reports
# -> graph eval rule/scripted strict -> full pytest (incl. real Neo4j, 394 passed, no skips)
# -> web pnpm build -> restore canonical dev/test seed + rebuild graph projections -> UAT 33/36 evidence check.
# NOTE: frozen dataset v2.1 untouched; no new migrations (88 tables / 1 view / 29 triggers);
# live remains BLOCKED (no ASA_LLM_API_KEY); Neo4j 5.26 Community has no RBAC (app-layer guard/READ_ACCESS/scope).
# Usage: pwsh -NoProfile -File scripts/verify_m8.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$py = "D:\python3.13\python.exe"
if (-not (Test-Path -LiteralPath $py)) { $py = "python" }

Write-Host "[1/10] docs / dataset / UAT consistency"
& $py scripts\check_docs_consistency.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[2/10] Neo4j 5.26 container health (asa-neo4j :17687) + accounts/readiness probe"
& (Join-Path $PSScriptRoot "ensure_neo4j.ps1")
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[3/10] bootstrap migrations (dev + test, idempotent) + fixtures/M2/M3 seed + canonical counts"
& $py scripts\bootstrap_db.py --env all
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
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

Write-Host "[4/10] build dev/test graph projections + verify READY / recomputable hash / source counts / no fake PO"
& $py scripts\build_graph_projection.py --all
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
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
& $py -c $graphCheck
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[5/10] historical M4/M5/M6 reports + M7 report checks (unchanged; do not rerun baselines, do not fake live)"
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
assert m7["failures"] == [] and m7["gate"]["overall"] == "PASS", m7["gate"]
print("historical reports OK: M4 execution 300/300 x2; M5 execution checks PASS; M6 analysis 85+15; M7 20/20+6/6; live BLOCKED")
'@
& $py -c $reportCheck
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[6/10] graph eval (rule/scripted strict; real Neo4j) + report checks"
& $py -m evals.run --suite graph --mode rule --strict
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py -m evals.run --suite graph --mode scripted --strict
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$graphReportCheck = @'
import json
for mode in ("rule", "scripted"):
    g = json.load(open(f"evals/reports/graph_{mode}_v1.json", encoding="utf-8"))
    assert g["meta"]["suite"] == "graph" and g["meta"]["milestone"] == "M8", mode
    assert g["meta"]["mode"] == mode and g["meta"]["manifest_ok"] is True and g["meta"]["manifest_errors"] == [], mode
    assert g["meta"]["frozen_manifest_version"] == "v2.1", mode
    assert g["meta"]["snapshot_id"] == "SNP-000001", mode
    p = g["meta"]["projection"]
    assert p["status"] == "READY" and p["node_count"] == 144 and p["edge_count"] == 393, (mode, p)
    assert len(p["hash"]) == 64 and p["hash"] != "0" * 64, mode
    s = g["summary"]
    f = s["frozen_15"]
    assert (f["total"], f["executed"], f["passed"], f["failed"]) == (15, 15, 1, 14), (mode, f)
    u = s["uat_20"]
    assert (u["total"], u["executed"], u["passed"], u["failed"], u["threshold"]) == (20, 20, 20, 0, 18), (mode, u)
    assert u["threshold_met"] is True, mode
    a = s["attacks_10"]
    assert (a["total"], a["executed"], a["rejected_as_expected"], a["failed"]) == (10, 10, 10, 0), (mode, a)
    assert a["all_rejected"] is True, mode
    hard = s["hard_gates"]
    assert set(hard) == {
        "unauthorized_cross_scope", "cypher_write_actions", "wrong_snapshot_leaks",
        "procedure_calls", "graph_not_ready_bypass",
    }, (mode, hard)
    assert all(v == 0 for v in hard.values()), (mode, hard)
    assert s["hard_gates_ok"] is True and g["gate"]["overall"] == "PASS", (mode, g["gate"])
print("graph reports OK: rule+scripted gate PASS; UAT20 20/20, attacks10 10/10 rejected, hard gates 0; frozen15 executed 15/15 passed 1 failed 14 (gold conflicts retained)")
'@
& $py -c $graphReportCheck
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[7/10] full pytest: unit + integration + contract + security + e2e (real Neo4j, no silent skips)"
$pytestOut = & $py -m pytest -q tests\unit tests\integration tests\contract tests\security tests\e2e 2>&1
$pytestExit = $LASTEXITCODE
$pytestOut | ForEach-Object { Write-Host $_ }
if ($pytestExit -ne 0) { exit $pytestExit }
$pytestText = ($pytestOut | ForEach-Object { "$_" }) -join "`n"
if ($pytestText -match "\b\d+ skipped\b") {
    Write-Host "graph/integration tests must not be silently skipped"
    exit 1
}
if ($pytestText -notmatch "\b394 passed\b") {
    Write-Host "unexpected pytest pass count (expected 394 passed)"
    exit 1
}

Write-Host "[8/10] web pnpm build (includes GRAPH scene option)"
Set-Location (Join-Path $root "web")
pnpm build
$buildExit = $LASTEXITCODE
Set-Location $root
if ($buildExit -ne 0) { exit $buildExit }
if (-not (Test-Path -LiteralPath (Join-Path $root "web\dist\index.html"))) {
    Write-Host "web/dist/index.html missing after pnpm build"
    exit 1
}

Write-Host "[9/10] restore canonical dev/test seeds (fixtures/M2/supply/trade/M3) + rebuild graph projections"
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

Write-Host "[10/10] UAT evidence check v0.3-m8-uat (33/36 PASSED; UAT-20/23/31/35 added)"
$uatCheck = @'
import json
from pathlib import Path
root = Path.cwd()
mapping = json.loads((root / "acceptance" / "uat_mapping.json").read_text(encoding="utf-8"))
assert mapping["version"] == "v0.3-m8-uat", mapping.get("version")
assert mapping["frozen_at"] == "2026-12-29", mapping.get("frozen_at")
assert mapping["total"] == 36 and len(mapping["uats"]) == 36
passed = [u for u in mapping["uats"] if u["status"] == "PASSED"]
planned = [u for u in mapping["uats"] if u["status"] == "PLANNED"]
assert len(passed) == 33, len(passed)
assert {u["uat_id"] for u in planned} == {"UAT-26", "UAT-28", "UAT-29"}, planned
m8_ids = {"UAT-20", "UAT-23", "UAT-31", "UAT-35"}
assert m8_ids <= {u["uat_id"] for u in passed}, m8_ids
for uat_id in m8_ids:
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
print(f"UAT evidence OK: version={mapping['version']} passed={len(passed)}/36 (M8 added UAT-20/23/31/35; 3 remain PLANNED for M9)")
'@
& $py -c $uatCheck
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "M8 GATE OK: Neo4j 5.26 + graph_projections (dev/test READY hash recomputed, 144/393, PO=0) + NL2Cypher/GRAPH/MCP graph.query + graph eval rule/scripted PASS (UAT20 20/20, attacks 10/10, hard gates 0; frozen15 1/15 conflicts retained) + 394 passed + web build + UAT 33/36 PASSED (v0.3-m8-uat); no new migrations, frozen v2.1 intact, live BLOCKED."
exit 0