-- migrations/intel/0001_init.sql
-- schema: asa_intel | writer: Agent Runtime / platform services (account asa_intel_app)
-- source: docs/04_数据库设计说明书.md §13.2 (v0.3 frozen); append-only, do not edit after apply.

CREATE TABLE tenants (
  tenant_id    VARCHAR(24) NOT NULL PRIMARY KEY,
  name         VARCHAR(80) NOT NULL,
  status       VARCHAR(12) NOT NULL,
  created_at   DATETIME(3) NOT NULL,
  CONSTRAINT ck_tenants_status CHECK (status IN ('ACTIVE', 'SUSPENDED'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE environments (
  env_id      VARCHAR(24) NOT NULL PRIMARY KEY,
  tenant_id   VARCHAR(24) NOT NULL,
  code        VARCHAR(24) NOT NULL,
  name        VARCHAR(80) NOT NULL,
  created_at  DATETIME(3) NOT NULL,
  CONSTRAINT uq_env_tenant_code UNIQUE (tenant_id, code),
  CONSTRAINT fk_env_tenant FOREIGN KEY (tenant_id) REFERENCES tenants(tenant_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE users (
  user_id       VARCHAR(24) NOT NULL PRIMARY KEY,
  tenant_id     VARCHAR(24) NOT NULL,
  display_name  VARCHAR(80) NOT NULL,
  status        VARCHAR(12) NOT NULL,
  created_at    DATETIME(3) NOT NULL,
  CONSTRAINT ck_users_status CHECK (status IN ('ACTIVE', 'DISABLED')),
  CONSTRAINT fk_users_tenant FOREIGN KEY (tenant_id) REFERENCES tenants(tenant_id),
  KEY ix_users_tenant (tenant_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE user_grants (
  grant_id      VARCHAR(24) NOT NULL PRIMARY KEY,
  tenant_id     VARCHAR(24) NOT NULL,
  user_id       VARCHAR(24) NOT NULL,
  role_code     VARCHAR(16) NOT NULL,
  shop_id       VARCHAR(24) NULL,
  warehouse_id  VARCHAR(24) NULL,
  customer_id   VARCHAR(24) NULL,
  granted_at    DATETIME(3) NOT NULL,
  CONSTRAINT ck_grant_role CHECK (role_code IN ('ADMIN','INTEGRATOR','ANALYST','BUYER','SUPPORT','FINANCE','MANAGER','EXECUTOR','AUDITOR')),
  CONSTRAINT fk_grant_user FOREIGN KEY (user_id) REFERENCES users(user_id),
  KEY ix_grant_user (tenant_id, user_id, role_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE connectors (
  connector_id     VARCHAR(24) NOT NULL PRIMARY KEY,
  tenant_id        VARCHAR(24) NOT NULL,
  env_id           VARCHAR(24) NOT NULL,
  kind             VARCHAR(12) NOT NULL,
  name             VARCHAR(80) NOT NULL,
  base_url         VARCHAR(255) NOT NULL,
  secret_ref       VARCHAR(120) NOT NULL,
  status           VARCHAR(12) NOT NULL,
  capabilities_json JSON NOT NULL,
  created_at       DATETIME(3) NOT NULL,
  CONSTRAINT ck_connectors_kind CHECK (kind IN ('ERP','OMS','WMS','CRM','FINANCE','CHANNEL')),
  CONSTRAINT ck_connectors_status CHECK (status IN ('ACTIVE','DISABLED','ERROR')),
  CONSTRAINT fk_connectors_env FOREIGN KEY (env_id) REFERENCES environments(env_id),
  KEY ix_connectors_tenant (tenant_id, env_id, kind)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE connector_authority (
  authority_id  VARCHAR(24) NOT NULL PRIMARY KEY,
  tenant_id     VARCHAR(24) NOT NULL,
  env_id        VARCHAR(24) NOT NULL,
  data_domain   VARCHAR(24) NOT NULL,
  connector_id  VARCHAR(24) NOT NULL,
  active        TINYINT NOT NULL DEFAULT 1,
  active_key    VARCHAR(96) GENERATED ALWAYS AS (IF(active = 1, CONCAT(tenant_id, '|', env_id, '|', data_domain), NULL)) STORED,
  created_at    DATETIME(3) NOT NULL,
  CONSTRAINT uq_authority_one UNIQUE (active_key),
  CONSTRAINT ck_authority_active CHECK (active IN (0, 1)),
  CONSTRAINT fk_authority_connector FOREIGN KEY (connector_id) REFERENCES connectors(connector_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE sync_cursors (
  connector_id  VARCHAR(24) NOT NULL,
  data_domain   VARCHAR(24) NOT NULL,
  cursor_value  VARCHAR(255) NULL,
  status        VARCHAR(12) NOT NULL DEFAULT 'OK',
  updated_at    DATETIME(3) NOT NULL,
  PRIMARY KEY (connector_id, data_domain),
  CONSTRAINT ck_cursor_status CHECK (status IN ('OK','FAILED')),
  CONSTRAINT fk_cursor_connector FOREIGN KEY (connector_id) REFERENCES connectors(connector_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE webhook_events (
  event_id         VARCHAR(24) NOT NULL PRIMARY KEY,
  tenant_id        VARCHAR(24) NOT NULL,
  connector_id     VARCHAR(24) NOT NULL,
  external_event_id VARCHAR(96) NOT NULL,
  payload_hash     CHAR(64) NOT NULL,
  status           VARCHAR(12) NOT NULL,
  received_at      DATETIME(3) NOT NULL,
  CONSTRAINT ck_webhook_status CHECK (status IN ('ACCEPTED','DUPLICATE','CONFLICT','REJECTED')),
  CONSTRAINT uq_webhook_dedup UNIQUE (connector_id, external_event_id, payload_hash),
  CONSTRAINT fk_webhook_connector FOREIGN KEY (connector_id) REFERENCES connectors(connector_id),
  KEY ix_webhook_ext (connector_id, external_event_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE raw_records (
  raw_id           VARCHAR(24) NOT NULL PRIMARY KEY,
  tenant_id        VARCHAR(24) NOT NULL,
  env_id           VARCHAR(24) NOT NULL,
  connector_id     VARCHAR(24) NOT NULL,
  entity_type      VARCHAR(32) NOT NULL,
  external_id      VARCHAR(96) NOT NULL,
  source_updated_at DATETIME(3) NULL,
  observed_at      DATETIME(3) NOT NULL,
  as_of            DATETIME(3) NULL,
  payload_json     JSON NOT NULL,
  payload_hash     CHAR(64) NOT NULL,
  version          INT NOT NULL,
  CONSTRAINT ck_raw_version CHECK (version >= 1),
  CONSTRAINT uq_raw_version UNIQUE (connector_id, entity_type, external_id, version),
  CONSTRAINT fk_raw_connector FOREIGN KEY (connector_id) REFERENCES connectors(connector_id),
  KEY ix_raw_scope (tenant_id, env_id, entity_type)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE entity_maps (
  map_id          VARCHAR(24) NOT NULL PRIMARY KEY,
  tenant_id       VARCHAR(24) NOT NULL,
  env_id          VARCHAR(24) NOT NULL,
  entity_type     VARCHAR(32) NOT NULL,
  canonical_id    VARCHAR(64) NOT NULL,
  source_system   VARCHAR(24) NOT NULL,
  external_id     VARCHAR(96) NOT NULL,
  mapping_version VARCHAR(24) NOT NULL,
  status          VARCHAR(12) NOT NULL,
  created_at      DATETIME(3) NOT NULL,
  CONSTRAINT ck_emap_status CHECK (status IN ('ACTIVE','INACTIVE')),
  CONSTRAINT uq_emap_source UNIQUE (tenant_id, env_id, entity_type, source_system, external_id, mapping_version),
  KEY ix_emap_canonical (tenant_id, env_id, entity_type, canonical_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE standard_projections (
  projection_id   VARCHAR(24) NOT NULL PRIMARY KEY,
  tenant_id       VARCHAR(24) NOT NULL,
  env_id          VARCHAR(24) NOT NULL,
  raw_id          VARCHAR(24) NOT NULL,
  entity_type     VARCHAR(32) NOT NULL,
  canonical_id    VARCHAR(64) NOT NULL,
  mapping_version VARCHAR(24) NOT NULL,
  data_json       JSON NOT NULL,
  projected_at    DATETIME(3) NOT NULL,
  CONSTRAINT uq_projection_raw UNIQUE (raw_id),
  CONSTRAINT fk_projection_raw FOREIGN KEY (raw_id) REFERENCES raw_records(raw_id),
  KEY ix_projection_entity (tenant_id, env_id, entity_type, canonical_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE quality_issues (
  issue_id     VARCHAR(24) NOT NULL PRIMARY KEY,
  tenant_id    VARCHAR(24) NOT NULL,
  env_id       VARCHAR(24) NOT NULL,
  data_domain  VARCHAR(24) NOT NULL,
  entity_type  VARCHAR(32) NOT NULL,
  entity_id    VARCHAR(96) NOT NULL,
  issue_type   VARCHAR(12) NOT NULL,
  severity     VARCHAR(12) NOT NULL,
  status       VARCHAR(12) NOT NULL,
  detected_at  DATETIME(3) NOT NULL,
  resolved_at  DATETIME(3) NULL,
  detail_json  JSON NOT NULL,
  CONSTRAINT ck_quality_type CHECK (issue_type IN ('MISSING','CONFLICT','STALE','UNKNOWN')),
  CONSTRAINT ck_quality_severity CHECK (severity IN ('LOW','MEDIUM','HIGH')),
  CONSTRAINT ck_quality_status CHECK (status IN ('OPEN','ISOLATED','RESOLVED')),
  KEY ix_quality_scope (tenant_id, env_id, data_domain, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE analysis_snapshots (
  snapshot_id VARCHAR(24) NOT NULL PRIMARY KEY,
  tenant_id   VARCHAR(24) NOT NULL,
  env_id      VARCHAR(24) NOT NULL,
  as_of       DATETIME(3) NOT NULL,
  version     INT NOT NULL,
  hash        CHAR(64) NOT NULL,
  status      VARCHAR(12) NOT NULL,
  created_at  DATETIME(3) NOT NULL,
  CONSTRAINT ck_snapshot_version CHECK (version >= 1),
  CONSTRAINT ck_snapshot_status CHECK (status IN ('BUILDING','READY','FAILED')),
  CONSTRAINT uq_snapshot_version UNIQUE (tenant_id, env_id, version)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE snapshot_sources (
  snapshot_id    VARCHAR(24) NOT NULL,
  source_type    VARCHAR(16) NOT NULL,
  source_id      VARCHAR(120) NOT NULL,
  source_version VARCHAR(64) NOT NULL,
  hash           CHAR(64) NOT NULL,
  PRIMARY KEY (snapshot_id, source_type, source_id),
  CONSTRAINT ck_snap_src_type CHECK (source_type IN ('RAW_RECORD','PROJECTION','METRIC','KNOWLEDGE','GRAPH')),
  CONSTRAINT fk_snap_src_snapshot FOREIGN KEY (snapshot_id) REFERENCES analysis_snapshots(snapshot_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE metric_definitions (
  metric_key     VARCHAR(64) NOT NULL,
  version        VARCHAR(16) NOT NULL,
  name           VARCHAR(80) NOT NULL,
  formula_text   VARCHAR(255) NOT NULL,
  unit           VARCHAR(24) NOT NULL,
  currency       VARCHAR(8) NULL,
  definition_json JSON NOT NULL,
  active         TINYINT NOT NULL DEFAULT 1,
  created_at     DATETIME(3) NOT NULL,
  PRIMARY KEY (metric_key, version),
  CONSTRAINT ck_metric_def_active CHECK (active IN (0, 1))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE metric_values (
  metric_value_id VARCHAR(24) NOT NULL PRIMARY KEY,
  snapshot_id     VARCHAR(24) NOT NULL,
  metric_key      VARCHAR(64) NOT NULL,
  metric_version  VARCHAR(16) NOT NULL,
  dimension_key   VARCHAR(160) NOT NULL DEFAULT '',
  value_decimal   DECIMAL(24,6) NOT NULL,
  unit            VARCHAR(24) NOT NULL,
  lineage_json    JSON NOT NULL,
  computed_at     DATETIME(3) NOT NULL,
  CONSTRAINT uq_metric_value UNIQUE (snapshot_id, metric_key, dimension_key),
  CONSTRAINT fk_metric_value_snapshot FOREIGN KEY (snapshot_id) REFERENCES analysis_snapshots(snapshot_id),
  CONSTRAINT fk_metric_value_def FOREIGN KEY (metric_key, metric_version) REFERENCES metric_definitions(metric_key, version)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE knowledge_docs (
  doc_id     VARCHAR(24) NOT NULL PRIMARY KEY,
  tenant_id  VARCHAR(24) NOT NULL,
  env_id     VARCHAR(24) NOT NULL,
  title      VARCHAR(160) NOT NULL,
  status     VARCHAR(12) NOT NULL,
  created_at DATETIME(3) NOT NULL,
  CONSTRAINT ck_kdoc_status CHECK (status IN ('ACTIVE','ARCHIVED')),
  KEY ix_kdoc_scope (tenant_id, env_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE knowledge_versions (
  doc_id      VARCHAR(24) NOT NULL,
  version     INT NOT NULL,
  valid_from  DATETIME(3) NOT NULL,
  valid_until DATETIME(3) NULL,
  scope_json  JSON NOT NULL,
  content_hash CHAR(64) NOT NULL,
  created_at  DATETIME(3) NOT NULL,
  PRIMARY KEY (doc_id, version),
  CONSTRAINT ck_kver CHECK (version >= 1 AND (valid_until IS NULL OR valid_until > valid_from)),
  CONSTRAINT fk_kver_doc FOREIGN KEY (doc_id) REFERENCES knowledge_docs(doc_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE knowledge_chunks (
  chunk_id     VARCHAR(24) NOT NULL PRIMARY KEY,
  doc_id       VARCHAR(24) NOT NULL,
  version      INT NOT NULL,
  seq          INT NOT NULL,
  text         MEDIUMTEXT NOT NULL,
  token_count  INT NOT NULL,
  scope_json   JSON NOT NULL,
  embedding_json JSON NULL,
  index_status VARCHAR(12) NOT NULL,
  created_at   DATETIME(3) NOT NULL,
  CONSTRAINT ck_kchunk CHECK (seq >= 1 AND token_count >= 0),
  CONSTRAINT ck_kchunk_index CHECK (index_status IN ('INDEXED','PENDING')),
  CONSTRAINT uq_kchunk_seq UNIQUE (doc_id, version, seq),
  CONSTRAINT fk_kchunk_ver FOREIGN KEY (doc_id, version) REFERENCES knowledge_versions(doc_id, version),
  FULLTEXT KEY ft_kchunk_text (text)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE graph_projections (
  graph_projection_id VARCHAR(24) NOT NULL PRIMARY KEY,
  snapshot_id         VARCHAR(24) NOT NULL,
  status              VARCHAR(12) NOT NULL,
  hash                CHAR(64) NOT NULL,
  node_count          INT NOT NULL DEFAULT 0,
  edge_count          INT NOT NULL DEFAULT 0,
  built_at            DATETIME(3) NULL,
  CONSTRAINT uq_graph_snapshot UNIQUE (snapshot_id),
  CONSTRAINT ck_graph_status CHECK (status IN ('BUILDING','READY','FAILED')),
  CONSTRAINT ck_graph_counts CHECK (node_count >= 0 AND edge_count >= 0),
  CONSTRAINT fk_graph_snapshot FOREIGN KEY (snapshot_id) REFERENCES analysis_snapshots(snapshot_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE analysis_tasks (
  analysis_id  VARCHAR(24) NOT NULL PRIMARY KEY,
  tenant_id    VARCHAR(24) NOT NULL,
  env_id       VARCHAR(24) NOT NULL,
  user_id      VARCHAR(24) NOT NULL,
  session_id   VARCHAR(24) NULL,
  run_id       VARCHAR(24) NULL,
  question     TEXT NOT NULL,
  status       VARCHAR(12) NOT NULL,
  mode         VARCHAR(12) NOT NULL,
  budget_json  JSON NOT NULL,
  plan_version INT NOT NULL DEFAULT 1,
  snapshot_id  VARCHAR(24) NULL,
  report_id    VARCHAR(24) NULL,
  created_at   DATETIME(3) NOT NULL,
  finished_at  DATETIME(3) NULL,
  CONSTRAINT ck_analysis_status CHECK (status IN ('QUEUED','PLANNING','RUNNING','BLOCKED','DEGRADED','COMPLETED','FAILED')),
  CONSTRAINT ck_analysis_mode CHECK (mode IN ('rule','scripted','live')),
  CONSTRAINT ck_analysis_plan CHECK (plan_version >= 1),
  CONSTRAINT fk_analysis_snapshot FOREIGN KEY (snapshot_id) REFERENCES analysis_snapshots(snapshot_id),
  KEY ix_analysis_scope (tenant_id, env_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE analysis_plans (
  analysis_id  VARCHAR(24) NOT NULL,
  plan_version INT NOT NULL,
  dag_json     JSON NOT NULL,
  reason       VARCHAR(200) NULL,
  created_at   DATETIME(3) NOT NULL,
  PRIMARY KEY (analysis_id, plan_version),
  CONSTRAINT fk_aplan_task FOREIGN KEY (analysis_id) REFERENCES analysis_tasks(analysis_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE task_nodes (
  node_id       VARCHAR(24) NOT NULL PRIMARY KEY,
  analysis_id   VARCHAR(24) NOT NULL,
  plan_version  INT NOT NULL,
  agent_role    VARCHAR(24) NOT NULL,
  scene         VARCHAR(32) NOT NULL,
  status        VARCHAR(12) NOT NULL,
  skip_reason   VARCHAR(64) NULL,
  result_digest CHAR(64) NULL,
  error_code    VARCHAR(48) NULL,
  started_at    DATETIME(3) NULL,
  ended_at      DATETIME(3) NULL,
  CONSTRAINT ck_node_role CHECK (agent_role IN ('coordinator','evidence','replenishment','fulfillment','voc','contribution','synthesis','review')),
  CONSTRAINT ck_node_status CHECK (status IN ('SKIPPED','PENDING','RUNNING','COMPLETED','FAILED','BLOCKED')),
  CONSTRAINT ck_node_skip CHECK ((status = 'SKIPPED') = (skip_reason IS NOT NULL)),
  CONSTRAINT fk_node_plan FOREIGN KEY (analysis_id, plan_version) REFERENCES analysis_plans(analysis_id, plan_version),
  KEY ix_node_plan (analysis_id, plan_version, agent_role)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE agent_messages (
  msg_id       VARCHAR(24) NOT NULL PRIMARY KEY,
  analysis_id  VARCHAR(24) NOT NULL,
  plan_version INT NOT NULL,
  seq          INT NOT NULL,
  from_role    VARCHAR(24) NOT NULL,
  to_role      VARCHAR(24) NOT NULL,
  message_type VARCHAR(32) NOT NULL,
  payload_json JSON NOT NULL,
  dedup_key    VARCHAR(160) NOT NULL,
  created_at   DATETIME(3) NOT NULL,
  CONSTRAINT uq_amsg_dedup UNIQUE (dedup_key),
  CONSTRAINT uq_amsg_seq UNIQUE (analysis_id, plan_version, seq),
  CONSTRAINT fk_amsg_plan FOREIGN KEY (analysis_id, plan_version) REFERENCES analysis_plans(analysis_id, plan_version)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE agent_artifacts (
  artifact_id  VARCHAR(24) NOT NULL PRIMARY KEY,
  analysis_id  VARCHAR(24) NOT NULL,
  plan_version INT NOT NULL,
  kind         VARCHAR(24) NOT NULL,
  producer_role VARCHAR(24) NOT NULL,
  payload_json JSON NOT NULL,
  digest       CHAR(64) NOT NULL,
  created_at   DATETIME(3) NOT NULL,
  CONSTRAINT ck_artifact_kind CHECK (kind IN ('EVIDENCE_BUNDLE','ANALYSIS_REPORT','PROPOSAL_BRIEF','EXECUTION_RESULT','REVIEW_VERDICT','ANALYSIS_DETAIL','AGENT_INSIGHT')),
  CONSTRAINT fk_artifact_task FOREIGN KEY (analysis_id) REFERENCES analysis_tasks(analysis_id),
  KEY ix_artifact_task (analysis_id, plan_version)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE evidence_refs (
  evidence_id  VARCHAR(24) NOT NULL PRIMARY KEY,
  analysis_id  VARCHAR(24) NOT NULL,
  owner_type   VARCHAR(12) NOT NULL,
  owner_id     VARCHAR(24) NOT NULL,
  source_type  VARCHAR(12) NOT NULL,
  source_id    VARCHAR(120) NOT NULL,
  source_version VARCHAR(64) NOT NULL,
  excerpt      TEXT NULL,
  valid        TINYINT NOT NULL DEFAULT 1,
  created_at   DATETIME(3) NOT NULL,
  CONSTRAINT ck_ev_owner CHECK (owner_type IN ('NODE','REPORT','CLAIM','PROPOSAL')),
  CONSTRAINT ck_ev_source CHECK (source_type IN ('METRIC','KNOWLEDGE','SQL','GRAPH')),
  CONSTRAINT ck_ev_valid CHECK (valid IN (0, 1)),
  CONSTRAINT fk_ev_task FOREIGN KEY (analysis_id) REFERENCES analysis_tasks(analysis_id),
  KEY ix_ev_owner (owner_type, owner_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE analysis_reports (
  report_id   VARCHAR(24) NOT NULL PRIMARY KEY,
  analysis_id VARCHAR(24) NOT NULL,
  snapshot_id VARCHAR(24) NOT NULL,
  status      VARCHAR(12) NOT NULL,
  summary     TEXT NOT NULL,
  created_at  DATETIME(3) NOT NULL,
  updated_at  DATETIME(3) NOT NULL,
  CONSTRAINT ck_report_status CHECK (status IN ('DRAFT','FINAL','INSUFFICIENT')),
  CONSTRAINT fk_report_snapshot FOREIGN KEY (snapshot_id) REFERENCES analysis_snapshots(snapshot_id),
  KEY ix_report_analysis (analysis_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE report_claims (
  claim_id        VARCHAR(24) NOT NULL PRIMARY KEY,
  report_id       VARCHAR(24) NOT NULL,
  seq             INT NOT NULL,
  claim_type      VARCHAR(12) NOT NULL,
  claim_text      TEXT NOT NULL,
  evidence_ids_json JSON NOT NULL,
  scope_json      JSON NOT NULL,
  created_at      DATETIME(3) NOT NULL,
  CONSTRAINT ck_claim_type CHECK (claim_type IN ('FACT','HYPOTHESIS','LIMITATION')),
  CONSTRAINT uq_claim_seq UNIQUE (report_id, seq),
  CONSTRAINT fk_claim_report FOREIGN KEY (report_id) REFERENCES analysis_reports(report_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE query_audits (
  query_id       VARCHAR(24) NOT NULL PRIMARY KEY,
  analysis_id    VARCHAR(24) NOT NULL,
  query_type     VARCHAR(8) NOT NULL,
  plan_json      JSON NOT NULL,
  compiled_query TEXT NOT NULL,
  lineage_json   JSON NOT NULL,
  row_count      INT NOT NULL DEFAULT 0,
  status         VARCHAR(12) NOT NULL,
  error_code     VARCHAR(48) NULL,
  executed_at    DATETIME(3) NOT NULL,
  CONSTRAINT ck_query_type CHECK (query_type IN ('SQL','CYPHER')),
  CONSTRAINT ck_query_audit_status CHECK (status IN ('EXECUTED','REJECTED','ERROR')),
  CONSTRAINT fk_query_task FOREIGN KEY (analysis_id) REFERENCES analysis_tasks(analysis_id),
  KEY ix_query_task (analysis_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE alerts (
  alert_id     VARCHAR(24) NOT NULL PRIMARY KEY,
  tenant_id    VARCHAR(24) NOT NULL,
  env_id       VARCHAR(24) NOT NULL,
  scene        VARCHAR(32) NOT NULL,
  object_type  VARCHAR(24) NOT NULL,
  object_id    VARCHAR(64) NOT NULL,
  window_key   VARCHAR(32) NOT NULL,
  rule_version VARCHAR(24) NOT NULL,
  dedup_key    VARCHAR(160) NOT NULL,
  status       VARCHAR(12) NOT NULL,
  claimed_by   VARCHAR(24) NULL,
  claimed_at   DATETIME(3) NULL,
  closed_at    DATETIME(3) NULL,
  created_at   DATETIME(3) NOT NULL,
  CONSTRAINT ck_alert_status CHECK (status IN ('OPEN','CLAIMED','CLOSED')),
  CONSTRAINT uq_alert_dedup UNIQUE (dedup_key),
  KEY ix_alert_scope (tenant_id, env_id, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE proposals (
  proposal_id  VARCHAR(24) NOT NULL,
  version      INT NOT NULL,
  tenant_id    VARCHAR(24) NOT NULL,
  env_id       VARCHAR(24) NOT NULL,
  analysis_id  VARCHAR(24) NULL,
  action       VARCHAR(32) NOT NULL,
  target_json  JSON NOT NULL,
  params_json  JSON NOT NULL,
  evidence_json JSON NOT NULL,
  payload_hash CHAR(64) NOT NULL,
  snapshot_id  VARCHAR(24) NULL,
  status       VARCHAR(12) NOT NULL,
  created_at   DATETIME(3) NOT NULL,
  PRIMARY KEY (proposal_id, version),
  CONSTRAINT ck_proposal_action CHECK (action IN ('create_purchase_order_draft','create_shipping_order','create_internal_ticket','refund','address_change')),
  CONSTRAINT ck_proposal_status CHECK (status IN ('DRAFT','FROZEN','SUPERSEDED','CONSUMED')),
  CONSTRAINT ck_proposal_ver CHECK (version >= 1),
  CONSTRAINT fk_proposal_snapshot FOREIGN KEY (snapshot_id) REFERENCES analysis_snapshots(snapshot_id),
  KEY ix_proposal_analysis (analysis_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE effect_records (
  effect_id       VARCHAR(24) NOT NULL PRIMARY KEY,
  tenant_id       VARCHAR(24) NOT NULL,
  env_id          VARCHAR(24) NOT NULL,
  proposal_id     VARCHAR(24) NULL,
  change_id       VARCHAR(32) NULL,
  metric_key      VARCHAR(64) NOT NULL,
  baseline_json   JSON NOT NULL,
  window_json     JSON NOT NULL,
  observed_json   JSON NULL,
  confounders_json JSON NOT NULL,
  status          VARCHAR(12) NOT NULL,
  created_at      DATETIME(3) NOT NULL,
  CONSTRAINT ck_effect_status CHECK (status IN ('PENDING_DATA','OBSERVED')),
  KEY ix_effect_scope (tenant_id, env_id, metric_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE memory_items (
  memory_id    VARCHAR(24) NOT NULL PRIMARY KEY,
  tenant_id    VARCHAR(24) NOT NULL,
  env_id       VARCHAR(24) NOT NULL,
  user_id      VARCHAR(24) NOT NULL,
  scope_kind   VARCHAR(12) NOT NULL,
  content_json JSON NOT NULL,
  expires_at   DATETIME(3) NULL,
  revoked_at   DATETIME(3) NULL,
  created_at   DATETIME(3) NOT NULL,
  CONSTRAINT ck_memory_scope CHECK (scope_kind IN ('TASK','PREFERENCE')),
  KEY ix_memory_user (tenant_id, env_id, user_id, scope_kind)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE skill_registry (
  skill_id    VARCHAR(48) NOT NULL,
  version     VARCHAR(16) NOT NULL,
  name        VARCHAR(80) NOT NULL,
  manifest_json JSON NOT NULL,
  hash        CHAR(64) NOT NULL,
  status      VARCHAR(12) NOT NULL,
  created_at  DATETIME(3) NOT NULL,
  PRIMARY KEY (skill_id, version),
  CONSTRAINT ck_skill_status CHECK (status IN ('ACTIVE','RETIRED'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE tool_registry (
  tool_name         VARCHAR(64) NOT NULL,
  version           VARCHAR(16) NOT NULL,
  kind              VARCHAR(16) NOT NULL,
  allowed_roles_json JSON NOT NULL,
  schema_json       JSON NOT NULL,
  timeout_ms        INT NOT NULL,
  status            VARCHAR(12) NOT NULL,
  created_at        DATETIME(3) NOT NULL,
  PRIMARY KEY (tool_name, version),
  CONSTRAINT ck_tool_kind CHECK (kind IN ('READ','WRITE','ORCHESTRATION')),
  CONSTRAINT ck_tool_status CHECK (status IN ('ACTIVE','DISABLED')),
  CONSTRAINT ck_tool_timeout CHECK (timeout_ms > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE mcp_endpoints (
  endpoint_id VARCHAR(24) NOT NULL PRIMARY KEY,
  name        VARCHAR(64) NOT NULL,
  url         VARCHAR(255) NOT NULL,
  tools_json  JSON NOT NULL,
  status      VARCHAR(12) NOT NULL,
  created_at  DATETIME(3) NOT NULL,
  CONSTRAINT uq_mcp_name UNIQUE (name),
  CONSTRAINT ck_mcp_status CHECK (status IN ('ACTIVE','DISABLED'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE eval_cases (
  case_id    VARCHAR(24) NOT NULL PRIMARY KEY,
  suite      VARCHAR(24) NOT NULL,
  title      VARCHAR(160) NOT NULL,
  input_json JSON NOT NULL,
  gold_json  JSON NOT NULL,
  tags_json  JSON NOT NULL,
  version    VARCHAR(16) NOT NULL,
  created_at DATETIME(3) NOT NULL,
  KEY ix_eval_suite (suite)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE eval_runs (
  eval_run_id VARCHAR(24) NOT NULL PRIMARY KEY,
  suite       VARCHAR(24) NOT NULL,
  mode        VARCHAR(12) NOT NULL,
  status      VARCHAR(12) NOT NULL,
  summary_json JSON NULL,
  started_at  DATETIME(3) NOT NULL,
  finished_at DATETIME(3) NULL,
  CONSTRAINT ck_evalrun_mode CHECK (mode IN ('rule','scripted','live')),
  CONSTRAINT ck_evalrun_status CHECK (status IN ('RUNNING','COMPLETED','FAILED')),
  KEY ix_evalrun_suite (suite, started_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE audit_log (
  audit_id    BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  at          DATETIME(3) NOT NULL,
  actor       VARCHAR(48) NOT NULL,
  role_code   VARCHAR(16) NULL,
  action      VARCHAR(64) NOT NULL,
  target      VARCHAR(120) NOT NULL,
  detail_json JSON NOT NULL,
  trace_id    VARCHAR(48) NULL,
  KEY ix_intel_audit_at (at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TRIGGER trg_intel_audit_no_update BEFORE UPDATE ON audit_log FOR EACH ROW
BEGIN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'INTEL_AUDIT_APPEND_ONLY';
END;

CREATE TRIGGER trg_intel_audit_no_delete BEFORE DELETE ON audit_log FOR EACH ROW
BEGIN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'INTEL_AUDIT_APPEND_ONLY';
END;

CREATE TRIGGER trg_kv_no_update BEFORE UPDATE ON knowledge_versions FOR EACH ROW
BEGIN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'KNOWLEDGE_VERSION_IMMUTABLE';
END;
