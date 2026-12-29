-- migrations/intel/0002_m5_governance.sql
-- schema: asa_intel | M5 data governance extension (append-only; do not edit after apply).
-- Adds exactly one table: import_jobs for authorized file import progress, dead-letter rows,
-- idempotent retries and audit linkage. Existing tables are unchanged.

CREATE TABLE import_jobs (
  job_id           VARCHAR(24) NOT NULL PRIMARY KEY,
  tenant_id        VARCHAR(24) NOT NULL,
  env_id           VARCHAR(24) NOT NULL,
  connector_id     VARCHAR(24) NOT NULL,
  data_domain      VARCHAR(24) NOT NULL,
  filename         VARCHAR(160) NOT NULL,
  file_hash        CHAR(64) NOT NULL,
  scope_kind       VARCHAR(16) NOT NULL DEFAULT 'import_only',
  status           VARCHAR(12) NOT NULL,
  total_rows       INT NOT NULL DEFAULT 0,
  processed_rows   INT NOT NULL DEFAULT 0,
  inserted_rows    INT NOT NULL DEFAULT 0,
  unchanged_rows   INT NOT NULL DEFAULT 0,
  invalid_rows     INT NOT NULL DEFAULT 0,
  errors_json      JSON NOT NULL,
  created_at       DATETIME(3) NOT NULL,
  updated_at       DATETIME(3) NOT NULL,
  finished_at      DATETIME(3) NULL,
  CONSTRAINT ck_import_scope CHECK (scope_kind = 'import_only'),
  CONSTRAINT ck_import_status CHECK (status IN ('PENDING','RUNNING','PARTIAL','COMPLETED','FAILED')),
  CONSTRAINT ck_import_counts CHECK (
    total_rows >= 0 AND processed_rows >= 0 AND inserted_rows >= 0
    AND unchanged_rows >= 0 AND invalid_rows >= 0
  ),
  CONSTRAINT uq_import_file UNIQUE (connector_id, data_domain, file_hash),
  CONSTRAINT fk_import_connector FOREIGN KEY (connector_id) REFERENCES connectors(connector_id),
  KEY ix_import_scope (tenant_id, env_id, status),
  KEY ix_import_updated (tenant_id, env_id, updated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;