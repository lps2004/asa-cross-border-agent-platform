# -*- coding: utf-8 -*-
"""UAT-28 backup/restore drill utilities (real docker exec mysqldump/mysql).

Safety:
* only the four `asa_*_test` schemas may be passed (explicitly rejects dev schemas,
  unrelated databases, or non-`_test` names);
* credentials come from local `.env` / environment via scripts._env.mysql_root_config
  and are passed via container env `MYSQL_PWD`, never printed or written to disk;
* backup artifacts go to `data/backups/` (git-ignored) and include sha256 + counts.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_TEST_DATABASES = (
    "asa_control_test", "asa_supply_test", "asa_trade_test", "asa_intel_test",
)
CONTAINER = "asa-mysql"
BACKUP_DIR = ROOT / "data" / "backups"

KEY_TABLES: dict[str, tuple[str, ...]] = {
    "asa_control_test": (
        "changes", "gates", "attempts", "executions", "mutation_receipts",
        "runs", "sessions", "tasks", "events", "issued_ids",
    ),
    "asa_supply_test": (
        "purchase_orders", "purchase_order_lines", "shipping_orders",
        "shipping_order_lines", "replenish_executions", "sequences", "audit_log",
    ),
    "asa_trade_test": (
        "executions", "orders", "order_items", "sequences", "audit_log",
    ),
    "asa_intel_test": (
        "analysis_reports", "report_claims", "evidence_refs", "analysis_tasks",
        "analysis_plans", "task_nodes", "agent_artifacts", "analysis_snapshots",
        "metric_values", "query_audits",
    ),
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def validate_test_databases(databases: Iterable[str]) -> tuple[str, ...]:
    names = tuple(str(d).strip() for d in databases)
    if len(names) != 4 or len(set(names)) != 4:
        raise ValueError("backup/restore drill requires exactly the four ASA test databases")
    for name in names:
        if not name.endswith("_test"):
            raise ValueError(f"refusing non-test database: {name}")
    if set(names) != set(DEFAULT_TEST_DATABASES):
        raise ValueError(f"refusing unexpected database set: {names}")
    return names


def _run_docker_mysql(args: list[str], *, input_bytes: bytes | None = None) -> bytes:
    from scripts._env import mysql_root_config

    cfg = mysql_root_config()
    password = str(cfg["password"])
    cmd = [
        "docker", "exec", "-i", "-e", f"MYSQL_PWD={password}", CONTAINER,
        *args,
    ]
    proc = subprocess.run(cmd, input=input_bytes, capture_output=True, check=False)
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        # Never include cmd args (which contain MYSQL_PWD) in exception text.
        raise RuntimeError(f"docker exec {args[0]} failed rc={proc.returncode}: {err[:800]}")
    return proc.stdout


def backup_databases(
    databases: Iterable[str],
    backup_dir: Path | str | None = None,
    prefix: str = "uat28",
) -> dict[str, Any]:
    """Run real mysqldump inside asa-mysql, gzip to data/backups, write sha256/meta."""
    from scripts._env import load_env, mysql_root_config

    load_env()
    names = validate_test_databases(databases)
    out_dir = Path(backup_dir) if backup_dir else BACKUP_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    sql_path = out_dir / f"{prefix}_{stamp}.sql.gz"
    dump_args = [
        "mysqldump", "-uroot", "--single-transaction", "--triggers", "--routines",
        "--events", "--hex-blob", "--default-character-set=utf8mb4",
        "--databases", *names,
    ]
    sql_bytes = _run_docker_mysql(dump_args)
    if not sql_bytes or b"CREATE TABLE" not in sql_bytes:
        raise RuntimeError("mysqldump produced empty or unexpected output")
    gz_bytes = gzip.compress(sql_bytes, compresslevel=6, mtime=0)
    sql_path.write_bytes(gz_bytes)
    sha256 = hashlib.sha256(gz_bytes).hexdigest()
    sha_path = sql_path.with_suffix(sql_path.suffix + ".sha256")
    sha_path.write_text(sha256 + "\n", encoding="utf-8", newline="\n")
    fp = collect_db_fingerprint(names)
    meta = {
        "diagram": "uat_28_backup_restore_v1",
        "created_at": _now_iso(),
        "container": CONTAINER,
        "databases": list(names),
        "backup_file": str(sql_path.relative_to(ROOT)) if sql_path.is_relative_to(ROOT) else str(sql_path),
        "sha256": sha256,
        "sha256_file": str(sha_path.relative_to(ROOT)) if sha_path.is_relative_to(ROOT) else str(sha_path),
        "gz_size_bytes": len(gz_bytes),
        "sql_size_bytes": len(sql_bytes),
        "command": "docker exec -e MYSQL_PWD=<redacted> asa-mysql mysqldump -uroot --single-transaction --triggers --routines --events --hex-blob --databases "
                   + " ".join(names),
        "row_counts": {
            db: {
                "tables": fp["databases"][db]["tables"],
                "total_rows": fp["databases"][db]["total_rows"],
                "table_count": fp["databases"][db]["table_count"],
                "view_count": fp["databases"][db]["view_count"],
                "trigger_count": fp["databases"][db]["trigger_count"],
            }
            for db in names
        },
    }
    meta_path = sql_path.with_suffix(".meta.json")
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    meta["backup_path"] = str(sql_path)
    meta["meta_path"] = str(meta_path)
    return meta


def restore_database(backup_path: Path | str) -> dict[str, Any]:
    """Restore a .sql.gz dump through real mysql client inside asa-mysql."""
    path = Path(backup_path)
    if not path.exists():
        raise FileNotFoundError(str(path))
    gz_bytes = path.read_bytes()
    sql_bytes = gzip.decompress(gz_bytes)
    if b"CREATE TABLE" not in sql_bytes:
        raise ValueError("backup does not look like a mysqldump SQL file")
    # Guard: dump must only contain USE statements for allowed *_test schemas.
    allowed = set(DEFAULT_TEST_DATABASES)
    used = set()
    for raw_line in sql_bytes.splitlines():
        line = raw_line.strip()
        if line.startswith(b"USE `") and line.endswith(b"`;"):
            used.add(line[5:-2].decode("utf-8", errors="replace"))
    if not used or not used.issubset(allowed):
        raise ValueError(f"dump references unexpected schemas: {sorted(used)}")
    # MySQL 8.0.46 mysqldump emits single-statement SIGNAL triggers as
    # `/*!50003 TRIGGER ... 'APPEND_ONLY'; */;;` (a trailing ';' inside the
    # versioned comment) which the 8.0.46 mysql client rejects near ' */'.
    # Normalize only that exact malformed terminator before real mysql restore.
    normalized_count = sql_bytes.count(b"; */;;")
    if normalized_count:
        sql_bytes = sql_bytes.replace(b"; */;;", b" */;;")
    _run_docker_mysql(
        ["mysql", "-uroot", "--default-character-set=utf8mb4"],
        input_bytes=sql_bytes,
    )
    return {
        "restored": True,
        "backup_file": str(path),
        "gz_sha256": hashlib.sha256(gz_bytes).hexdigest(),
        "sql_size_bytes": len(sql_bytes),
        "schemas_restored": sorted(used),
        "normalized_trigger_terminators": normalized_count,
    }


def _base_tables(cur, db: str) -> list[str]:
    cur.execute(
        "SELECT TABLE_NAME FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA=%s AND TABLE_TYPE='BASE TABLE' ORDER BY TABLE_NAME",
        (db,),
    )
    return [r[0] for r in cur.fetchall()]


def _normalize_trigger_statement(statement: str) -> str:
    """Normalize semantically irrelevant trailing statement terminators.

    MySQL may report a single-statement trigger body with or without its final
    `;` depending on whether it was created directly from a multi-statement
    migration file or restored from mysqldump. The terminator does not change
    trigger behavior, so compare bodies with trailing whitespace/semicolons
    stripped; everything else (name/event/timing/body text) stays exact.
    """
    text = statement.strip()
    while text.endswith(";"):
        text = text[:-1].rstrip()
    return text


def collect_db_fingerprint(databases: Iterable[str] = DEFAULT_TEST_DATABASES) -> dict[str, Any]:
    """Exact row counts for all base tables + schema objects + key-table checksums."""
    from tests.conftest import connect_root

    names = validate_test_databases(databases)
    conn = connect_root()
    try:
        with conn.cursor() as cur:
            result: dict[str, Any] = {}
            grand_total = 0
            for db in names:
                cur.execute(
                    "SELECT TABLE_NAME, TABLE_TYPE FROM information_schema.TABLES "
                    "WHERE TABLE_SCHEMA=%s ORDER BY TABLE_NAME", (db,),
                )
                objs = list(cur.fetchall())
                tables = [r[0] for r in objs if r[1] == "BASE TABLE"]
                views = [r[0] for r in objs if r[1] == "VIEW"]
                cur.execute(
                    "SELECT TRIGGER_NAME, EVENT_MANIPULATION, ACTION_TIMING, ACTION_STATEMENT "
                    "FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA=%s ORDER BY TRIGGER_NAME",
                    (db,),
                )
                trigger_rows = [
                    [
                        str(row[0]), str(row[1]), str(row[2]),
                        _normalize_trigger_statement(str(row[3])),
                    ]
                    for row in cur.fetchall()
                ]
                trigger_count = len(trigger_rows)
                counts: dict[str, int] = {}
                for t in tables:
                    cur.execute(f"SELECT COUNT(*) FROM `{db}`.`{t}`")
                    counts[t] = int(cur.fetchone()[0])
                checksums: dict[str, str] = {}
                for t in KEY_TABLES.get(db, ()):
                    if t not in tables:
                        continue
                    cur.execute(f"CHECKSUM TABLE `{db}`.`{t}`")
                    row = cur.fetchone()
                    checksums[t] = str(row[1]) if row is not None else "None"
                total = sum(counts.values())
                grand_total += total
                result[db] = {
                    "tables": counts,
                    "table_count": len(tables),
                    "view_count": len(views),
                    "views": views,
                    "trigger_count": trigger_count,
                    "triggers": trigger_rows,
                    "total_rows": total,
                    "key_checksums": checksums,
                }
            return {
                "databases": result,
                "database_count": len(names),
                "total_rows": grand_total,
                "total_tables": sum(v["table_count"] for v in result.values()),
                "total_views": sum(v["view_count"] for v in result.values()),
                "total_triggers": sum(v["trigger_count"] for v in result.values()),
            }
    finally:
        conn.close()


def truncate_all_tables(databases: Iterable[str] = DEFAULT_TEST_DATABASES) -> dict[str, Any]:
    """Simulate loss of all business/control/evidence table data, keeping schema/views."""
    from tests.conftest import connect_root

    names = validate_test_databases(databases)
    conn = connect_root()
    truncated = 0
    try:
        with conn.cursor() as cur:
            cur.execute("SET FOREIGN_KEY_CHECKS=0")
            for db in names:
                tables = _base_tables(cur, db)
                for t in tables:
                    cur.execute(f"TRUNCATE TABLE `{db}`.`{t}`")
                    truncated += 1
            cur.execute("SET FOREIGN_KEY_CHECKS=1")
    finally:
        conn.close()
    return {"truncated_tables": truncated, "databases": list(names)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="UAT-28 real MySQL test-database backup/restore drill helper")
    sub = parser.add_subparsers(dest="command", required=True)
    b = sub.add_parser("backup")
    b.add_argument("--backup-dir", default=str(BACKUP_DIR))
    b.add_argument("--prefix", default="uat28")
    r = sub.add_parser("restore")
    r.add_argument("backup_file")
    f = sub.add_parser("fingerprint")
    args = parser.parse_args(argv)
    if args.command == "backup":
        meta = backup_databases(DEFAULT_TEST_DATABASES, args.backup_dir, args.prefix)
        print(json.dumps({k: meta[k] for k in (
            "backup_file", "sha256", "gz_size_bytes", "sql_size_bytes", "databases",
        )}, ensure_ascii=False))
    elif args.command == "restore":
        out = restore_database(args.backup_file)
        print(json.dumps(out, ensure_ascii=False))
    else:
        fp = collect_db_fingerprint(DEFAULT_TEST_DATABASES)
        print(json.dumps({
            "database_count": fp["database_count"], "total_tables": fp["total_tables"],
            "total_views": fp["total_views"], "total_triggers": fp["total_triggers"],
            "total_rows": fp["total_rows"],
        }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())