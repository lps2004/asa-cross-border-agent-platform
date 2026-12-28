-- migrations/control/0001_init.sql
-- schema: asa_control | writer: Agent Runtime (account asa_app)
-- source: docs/04_数据库设计说明书.md §3.2 (v0.3 frozen); append-only, do not edit after apply.

-- schema: asa_control（写者：Agent Runtime，账号 asa_app）
CREATE TABLE schema_migrations (
  version    INT NOT NULL PRIMARY KEY,
  name       VARCHAR(128) NOT NULL,
  applied_at DATETIME(3) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE meta (
  meta_key   VARCHAR(64) NOT NULL PRIMARY KEY,
  meta_value TEXT NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE sessions (
  session_id     VARCHAR(24) NOT NULL PRIMARY KEY,
  user_id        VARCHAR(32) NOT NULL,
  created_at     DATETIME(3) NOT NULL,
  last_active_at DATETIME(3) NOT NULL,
  KEY ix_sessions_user (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE messages (
  id         BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  session_id VARCHAR(24) NOT NULL,
  run_id     VARCHAR(24) NULL,
  role       VARCHAR(16) NOT NULL,
  content    MEDIUMTEXT NOT NULL,
  created_at DATETIME(3) NOT NULL,
  CONSTRAINT fk_messages_session FOREIGN KEY (session_id) REFERENCES sessions(session_id),
  CONSTRAINT ck_messages_role CHECK (role IN ('user', 'assistant')),
  KEY ix_messages_session (session_id, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE runs (
  run_id              VARCHAR(24) NOT NULL PRIMARY KEY,
  session_id          VARCHAR(24) NOT NULL,
  user_id             VARCHAR(32) NOT NULL,
  status              VARCHAR(24) NOT NULL,
  active              TINYINT NOT NULL,
  active_key          VARCHAR(24) GENERATED ALWAYS AS (IF(active = 1, session_id, NULL)) STORED,
  consumer_generation INT NOT NULL DEFAULT 1,
  trigger_message_id  BIGINT NULL,
  final_message_id    BIGINT NULL,
  error_code          VARCHAR(48) NULL,
  created_at          DATETIME(3) NOT NULL,
  updated_at          DATETIME(3) NOT NULL,
  ended_at            DATETIME(3) NULL,
  CONSTRAINT fk_runs_session FOREIGN KEY (session_id) REFERENCES sessions(session_id),
  CONSTRAINT uq_runs_one_active UNIQUE (active_key),
  CONSTRAINT ck_runs_status CHECK (status IN ('QUEUED', 'IN_PROGRESS', 'REQUIRES_CONFIRMATION', 'REQUIRES_APPROVAL', 'COMPLETED', 'FAILED', 'CANCELLED', 'EXPIRED')),
  CONSTRAINT ck_runs_active CHECK (active IN (0, 1)),
  CONSTRAINT ck_runs_gen CHECK (consumer_generation >= 1),
  CONSTRAINT ck_runs_active_status CHECK (active = (status IN ('QUEUED', 'IN_PROGRESS', 'REQUIRES_CONFIRMATION', 'REQUIRES_APPROVAL'))),
  CONSTRAINT ck_runs_ended CHECK ((status IN ('COMPLETED', 'FAILED', 'CANCELLED', 'EXPIRED')) = (ended_at IS NOT NULL)),
  KEY ix_runs_session (session_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE changes (
  change_id        VARCHAR(32) NOT NULL PRIMARY KEY,
  session_id       VARCHAR(24) NOT NULL,
  run_id           VARCHAR(24) NOT NULL,
  user_id          VARCHAR(32) NOT NULL,
  domain           VARCHAR(12) NOT NULL,
  action           VARCHAR(20) NOT NULL,
  risk_tier        VARCHAR(4) NOT NULL,
  status           VARCHAR(16) NOT NULL,
  payload_json     JSON NOT NULL,
  payload_hash     CHAR(64) NOT NULL,
  snapshot_version INT NOT NULL,
  snapshot_hash    CHAR(64) NOT NULL,
  calc_id          VARCHAR(32) NULL,
  amount_cents     BIGINT NULL,
  expires_at       DATETIME(3) NOT NULL,
  apply_expires_at DATETIME(3) NULL,
  decided_by       VARCHAR(32) NULL,
  decided_at       DATETIME(3) NULL,
  created_at       DATETIME(3) NOT NULL,
  updated_at       DATETIME(3) NOT NULL,
  CONSTRAINT fk_changes_session FOREIGN KEY (session_id) REFERENCES sessions(session_id),
  CONSTRAINT fk_changes_run FOREIGN KEY (run_id) REFERENCES runs(run_id),
  CONSTRAINT ck_changes_domain CHECK (domain IN ('supply', 'aftersales')),
  CONSTRAINT ck_changes_action CHECK (
       (domain = 'supply' AND action = 'replenishment')
    OR (domain = 'aftersales' AND action IN ('refund', 'address_change'))
  ),
  CONSTRAINT ck_changes_risk CHECK (risk_tier IN ('R1', 'R2')),
  CONSTRAINT ck_changes_status CHECK (status IN ('PENDING_GATE', 'APPROVED', 'REJECTED', 'EXPIRED', 'APPLYING', 'APPLIED', 'FAILED')),
  CONSTRAINT ck_changes_amt CHECK (
       (action IN ('refund', 'replenishment') AND amount_cents IS NOT NULL)
    OR (action = 'address_change' AND amount_cents IS NULL)
  ),
  CONSTRAINT ck_changes_amt_pos CHECK (amount_cents IS NULL OR amount_cents > 0),
  CONSTRAINT ck_changes_snapshot CHECK (snapshot_version >= 1),
  CONSTRAINT ck_changes_decided CHECK (status NOT IN ('APPROVED', 'REJECTED', 'APPLYING', 'APPLIED', 'FAILED') OR decided_by IS NOT NULL),
  CONSTRAINT ck_changes_apply_exp CHECK (status NOT IN ('APPLYING', 'APPLIED', 'FAILED') OR apply_expires_at IS NOT NULL),
  KEY ix_changes_run (run_id),
  KEY ix_changes_user (user_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE gates (
  gate_id             VARCHAR(24) NOT NULL PRIMARY KEY,
  change_id           VARCHAR(32) NOT NULL,
  kind                VARCHAR(24) NOT NULL,
  status              VARCHAR(12) NOT NULL,
  decision            VARCHAR(8) NULL,
  decision_json       JSON NULL,
  decided_by          VARCHAR(32) NULL,
  decided_at          DATETIME(3) NULL,
  decided_via         VARCHAR(16) NULL,
  consumer_generation INT NOT NULL,
  payload_hash        CHAR(64) NOT NULL,
  expires_at          DATETIME(3) NOT NULL,
  created_at          DATETIME(3) NOT NULL,
  CONSTRAINT uq_gates_change UNIQUE (change_id),
  CONSTRAINT fk_gates_change FOREIGN KEY (change_id) REFERENCES changes(change_id),
  CONSTRAINT ck_gates_kind CHECK (kind IN ('user_confirm', 'approver_decision')),
  CONSTRAINT ck_gates_status CHECK (status IN ('PENDING', 'APPROVED', 'REJECTED', 'EXPIRED')),
  CONSTRAINT ck_gates_gen CHECK (consumer_generation >= 1),
  CONSTRAINT ck_gates_fields CHECK (
       (status = 'PENDING'  AND decision IS NULL     AND decision_json IS NULL AND decided_by IS NULL     AND decided_at IS NULL     AND decided_via IS NULL)
    OR (status = 'APPROVED' AND decision = 'approve'  AND decided_by IS NOT NULL AND decided_at IS NOT NULL AND decided_via IS NOT NULL)
    OR (status = 'REJECTED' AND decision = 'reject'   AND decided_by IS NOT NULL AND decided_at IS NOT NULL AND decided_via IS NOT NULL)
    OR (status = 'EXPIRED'  AND decision IS NULL     AND decision_json IS NULL AND decided_by IS NULL     AND decided_at IS NULL     AND decided_via = 'timeout_job')
  ),
  KEY ix_gates_pending (kind, status, expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TRIGGER trg_gates_terminal_immutable BEFORE UPDATE ON gates FOR EACH ROW
BEGIN
  IF OLD.status <> 'PENDING' THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'GATE_TERMINAL_IMMUTABLE';
  END IF;
END;

CREATE TRIGGER trg_gates_user_confirm_owner_only BEFORE UPDATE ON gates FOR EACH ROW
BEGIN
  IF NEW.kind = 'user_confirm'
     AND NEW.status IN ('APPROVED', 'REJECTED')
     AND COALESCE(NEW.decided_by, '') <> (SELECT user_id FROM changes WHERE change_id = NEW.change_id) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'GATE_MISMATCH';
  END IF;
END;

CREATE TRIGGER trg_gates_no_self_approval BEFORE UPDATE ON gates FOR EACH ROW
BEGIN
  IF NEW.kind = 'approver_decision'
     AND NEW.status = 'APPROVED'
     AND NEW.decided_by = (SELECT user_id FROM changes WHERE change_id = NEW.change_id) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'SELF_APPROVAL_FORBIDDEN';
  END IF;
END;

CREATE TABLE agent_runs (
  agent_run_id   VARCHAR(24) NOT NULL PRIMARY KEY,
  run_id         VARCHAR(24) NOT NULL,
  agent_role     VARCHAR(24) NOT NULL,
  status         VARCHAR(12) NOT NULL,
  model_calls    INT NOT NULL DEFAULT 0,
  tool_calls     INT NOT NULL DEFAULT 0,
  tokens         INT NOT NULL DEFAULT 0,
  elapsed_ms     INT NOT NULL DEFAULT 0,
  output_json    JSON NULL,
  error_code     VARCHAR(48) NULL,
  started_at     DATETIME(3) NOT NULL,
  ended_at       DATETIME(3) NULL,
  active_run_key VARCHAR(24) GENERATED ALWAYS AS (IF(status = 'RUNNING', run_id, NULL)) STORED,
  CONSTRAINT fk_agent_runs_run FOREIGN KEY (run_id) REFERENCES runs(run_id),
  CONSTRAINT uq_agent_runs_one_active UNIQUE (active_run_key),
  CONSTRAINT uq_agent_runs_id_role UNIQUE (agent_run_id, agent_role),
  CONSTRAINT uq_agent_runs_id_run UNIQUE (agent_run_id, run_id),
  CONSTRAINT ck_agent_runs_role CHECK (agent_role IN ('coordinator', 'supply_specialist', 'aftersales_specialist', 'executor', 'reviewer')),
  CONSTRAINT ck_agent_runs_status CHECK (status IN ('RUNNING', 'COMPLETED', 'FAILED', 'TIMEOUT', 'CANCELLED')),
  CONSTRAINT ck_agent_runs_counters CHECK (model_calls >= 0 AND tool_calls >= 0 AND tokens >= 0 AND elapsed_ms >= 0),
  CONSTRAINT ck_agent_runs_output CHECK ((status = 'COMPLETED') = (output_json IS NOT NULL)),
  CONSTRAINT ck_agent_runs_ended CHECK ((status = 'RUNNING') = (ended_at IS NULL)),
  KEY ix_agent_runs_run (run_id, started_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE delegations (
  delegation_id     VARCHAR(24) NOT NULL PRIMARY KEY,
  run_id            VARCHAR(24) NOT NULL,
  from_agent_run_id VARCHAR(24) NOT NULL,
  from_role         VARCHAR(24) NOT NULL,
  to_role           VARCHAR(24) NOT NULL,
  task_type         VARCHAR(24) NOT NULL,
  domain            VARCHAR(12) NOT NULL,
  depth             TINYINT NOT NULL DEFAULT 1,
  status            VARCHAR(12) NOT NULL,
  brief_json        JSON NOT NULL,
  brief_digest      CHAR(64) NOT NULL,
  result_json       JSON NULL,
  result_digest     CHAR(64) NULL,
  error_code        VARCHAR(48) NULL,
  created_at        DATETIME(3) NOT NULL,
  accepted_at       DATETIME(3) NULL,
  ended_at          DATETIME(3) NULL,
  CONSTRAINT fk_delegations_run FOREIGN KEY (run_id) REFERENCES runs(run_id),
  CONSTRAINT fk_delegations_from_role FOREIGN KEY (from_agent_run_id, from_role) REFERENCES agent_runs(agent_run_id, agent_role),
  CONSTRAINT fk_delegations_from_run FOREIGN KEY (from_agent_run_id, run_id) REFERENCES agent_runs(agent_run_id, run_id),
  CONSTRAINT ck_delegations_from_coordinator CHECK (from_role = 'coordinator'),
  CONSTRAINT ck_delegations_to_role CHECK (to_role IN ('supply_specialist', 'aftersales_specialist', 'executor')),
  CONSTRAINT ck_delegations_status CHECK (status IN ('PENDING', 'ACCEPTED', 'COMPLETED', 'FAILED', 'REJECTED')),
  CONSTRAINT ck_delegations_depth CHECK (depth = 1),
  CONSTRAINT ck_delegations_route CHECK (
       (to_role = 'supply_specialist'      AND task_type = 'analyze_supply'      AND domain = 'supply')
    OR (to_role = 'aftersales_specialist' AND task_type = 'analyze_aftersales' AND domain = 'aftersales')
    OR (to_role = 'executor'              AND task_type = 'execute_change'     AND domain IN ('supply', 'aftersales'))
  ),
  CONSTRAINT ck_delegations_completed CHECK ((status = 'COMPLETED') = (result_json IS NOT NULL AND result_digest IS NOT NULL)),
  CONSTRAINT ck_delegations_accepted CHECK ((status IN ('ACCEPTED', 'COMPLETED', 'FAILED')) = (accepted_at IS NOT NULL)),
  CONSTRAINT ck_delegations_ended CHECK ((status IN ('COMPLETED', 'FAILED', 'REJECTED')) = (ended_at IS NOT NULL)),
  KEY ix_delegations_run (run_id, created_at),
  KEY ix_delegations_from (from_agent_run_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE tasks (
  task_id            VARCHAR(24) NOT NULL PRIMARY KEY,
  run_id             VARCHAR(24) NOT NULL,
  change_id          VARCHAR(32) NULL,
  kind               VARCHAR(16) NOT NULL,
  status             VARCHAR(16) NOT NULL,
  blocked_reason     VARCHAR(32) NULL,
  current_attempt_id VARCHAR(24) NULL,
  created_at         DATETIME(3) NOT NULL,
  updated_at         DATETIME(3) NOT NULL,
  CONSTRAINT fk_tasks_run FOREIGN KEY (run_id) REFERENCES runs(run_id),
  CONSTRAINT fk_tasks_change FOREIGN KEY (change_id) REFERENCES changes(change_id),
  CONSTRAINT ck_tasks_kind CHECK (kind IN ('replenish', 'refund', 'address_change', 'handoff')),
  CONSTRAINT ck_tasks_status CHECK (status IN ('WAITING_GATE', 'READY', 'RUNNING', 'BLOCKED', 'COMPLETED', 'FAILED')),
  CONSTRAINT ck_tasks_blocked CHECK ((status = 'BLOCKED') = (blocked_reason IS NOT NULL)),
  KEY ix_tasks_run (run_id),
  KEY ix_tasks_change (change_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE attempts (
  attempt_id      VARCHAR(24) NOT NULL PRIMARY KEY,
  task_id         VARCHAR(24) NOT NULL,
  retry_of        VARCHAR(24) NULL,
  failure_count   INT NOT NULL DEFAULT 0,
  status          VARCHAR(16) NOT NULL,
  execution_id    VARCHAR(24) NULL,
  error_code      VARCHAR(48) NULL,
  started_at      DATETIME(3) NOT NULL,
  ended_at        DATETIME(3) NULL,
  active_task_key VARCHAR(24) GENERATED ALWAYS AS (IF(status IN ('STARTING', 'RUNNING'), task_id, NULL)) STORED,
  CONSTRAINT fk_attempts_task FOREIGN KEY (task_id) REFERENCES tasks(task_id),
  CONSTRAINT fk_attempts_retry FOREIGN KEY (retry_of) REFERENCES attempts(attempt_id),
  CONSTRAINT ck_attempts_fc CHECK (failure_count >= 0),
  CONSTRAINT ck_attempts_status CHECK (status IN ('STARTING', 'RUNNING', 'COMPLETED', 'FAILED', 'CIRCUIT_BROKEN')),
  CONSTRAINT ck_attempts_ended CHECK ((status IN ('COMPLETED', 'FAILED', 'CIRCUIT_BROKEN')) = (ended_at IS NOT NULL)),
  CONSTRAINT uq_attempts_one_active UNIQUE (active_task_key),
  KEY ix_attempts_task (task_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE executions (
  execution_id    VARCHAR(24) NOT NULL PRIMARY KEY,
  change_id       VARCHAR(32) NOT NULL,
  task_id         VARCHAR(24) NOT NULL,
  idempotency_key VARCHAR(32) NOT NULL,
  state           VARCHAR(12) NOT NULL,
  receipt_json    JSON NULL,
  verify_state    VARCHAR(12) NOT NULL DEFAULT 'PENDING',
  verify_json     JSON NULL,
  error_code      VARCHAR(48) NULL,
  attempts        INT NOT NULL DEFAULT 1,
  resend_count    TINYINT NOT NULL DEFAULT 0,
  verified_at     DATETIME(3) NULL,
  last_checked_at DATETIME(3) NULL,
  created_at      DATETIME(3) NOT NULL,
  updated_at      DATETIME(3) NOT NULL,
  CONSTRAINT uq_exec_change UNIQUE (change_id),
  CONSTRAINT uq_exec_idem UNIQUE (idempotency_key),
  CONSTRAINT fk_exec_change FOREIGN KEY (change_id) REFERENCES changes(change_id),
  CONSTRAINT ck_exec_state CHECK (state IN ('EXECUTING', 'SUCCEEDED', 'FAILED', 'UNKNOWN')),
  CONSTRAINT ck_exec_succ_receipt CHECK (state <> 'SUCCEEDED' OR receipt_json IS NOT NULL),
  CONSTRAINT ck_exec_attempts CHECK (attempts >= 1),
  CONSTRAINT ck_exec_resend CHECK (resend_count BETWEEN 0 AND 1),
  CONSTRAINT ck_exec_verify CHECK (verify_state IN ('PENDING', 'OK', 'MISMATCH'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TRIGGER trg_executions_state_guard BEFORE UPDATE ON executions FOR EACH ROW
BEGIN
  IF (OLD.state = 'SUCCEEDED' AND NEW.state <> 'SUCCEEDED')
     OR (OLD.state = 'UNKNOWN' AND NEW.state = 'FAILED') THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'EXECUTION_STATE_FORBIDDEN';
  END IF;
END;

CREATE TABLE mutation_receipts (
  caller_fingerprint CHAR(64) NOT NULL,
  request_id         VARCHAR(64) NOT NULL,
  method             VARCHAR(8) NOT NULL,
  path               VARCHAR(160) NOT NULL,
  payload_hash       CHAR(64) NOT NULL,
  status             VARCHAR(12) NOT NULL,
  response_status    SMALLINT NULL,
  response_json      JSON NULL,
  created_at         DATETIME(3) NOT NULL,
  completed_at       DATETIME(3) NULL,
  PRIMARY KEY (caller_fingerprint, request_id),
  CONSTRAINT ck_mr_status CHECK (status IN ('pending', 'completed'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE quotes (
  calc_id          VARCHAR(32) NOT NULL PRIMARY KEY,
  session_id       VARCHAR(24) NOT NULL,
  run_id           VARCHAR(24) NULL,
  user_id          VARCHAR(32) NOT NULL,
  domain           VARCHAR(12) NOT NULL,
  subject_id       VARCHAR(48) NOT NULL,
  snapshot_version INT NOT NULL,
  snapshot_hash    CHAR(64) NOT NULL,
  policy_version   VARCHAR(16) NOT NULL,
  request_json     JSON NOT NULL,
  request_hash     CHAR(64) NOT NULL,
  result_hash      CHAR(64) NOT NULL,
  result_json      JSON NOT NULL,
  amount_cents     BIGINT NULL,
  created_at       DATETIME(3) NOT NULL,
  expires_at       DATETIME(3) NOT NULL,
  CONSTRAINT ck_quotes_domain CHECK (domain IN ('supply', 'aftersales')),
  CONSTRAINT ck_quotes_amount CHECK (amount_cents IS NULL OR amount_cents >= 0),
  KEY ix_quotes_session (session_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE issued_ids (
  session_id VARCHAR(24) NOT NULL,
  id_type    VARCHAR(16) NOT NULL,
  value      VARCHAR(48) NOT NULL,
  run_id     VARCHAR(24) NULL,
  issued_at  DATETIME(3) NOT NULL,
  PRIMARY KEY (session_id, id_type, value),
  CONSTRAINT ck_issued_type CHECK (id_type IN ('sku_id', 'warehouse_id', 'order_no', 'item_id', 'calc_id', 'change_id', 'ticket_no'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE events (
  id           BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  run_id       VARCHAR(24) NOT NULL,
  session_id   VARCHAR(24) NOT NULL,
  seq          INT NOT NULL,
  at           DATETIME(3) NOT NULL,
  kind         VARCHAR(32) NOT NULL,
  payload_json JSON NOT NULL,
  CONSTRAINT uq_events_run_seq UNIQUE (run_id, seq),
  CONSTRAINT ck_events_seq CHECK (seq >= 1),
  KEY ix_events_run (run_id, seq)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TRIGGER trg_events_no_update BEFORE UPDATE ON events FOR EACH ROW
SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'APPEND_ONLY';
CREATE TRIGGER trg_events_no_delete BEFORE DELETE ON events FOR EACH ROW
SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'APPEND_ONLY';

CREATE TABLE citations (
  id         BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  owner_type VARCHAR(12) NOT NULL,
  owner_id   VARCHAR(32) NOT NULL,
  source     VARCHAR(16) NOT NULL,
  object_id  VARCHAR(48) NOT NULL,
  field      VARCHAR(48) NOT NULL,
  value      TEXT NOT NULL,
  version    VARCHAR(24) NOT NULL,
  valid      TINYINT NOT NULL,
  checked_at DATETIME(3) NOT NULL,
  CONSTRAINT ck_citations_owner CHECK (owner_type IN ('change', 'message', 'ticket')),
  CONSTRAINT ck_citations_source CHECK (source IN ('sku', 'inventory', 'sales', 'promo', 'supply_policy', 'purchase_order', 'shipping_order', 'order', 'order_item', 'policy', 'calc')),
  CONSTRAINT ck_citations_valid CHECK (valid IN (0, 1)),
  KEY ix_citations_owner (owner_type, owner_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE handoff_tickets (
  ticket_no  VARCHAR(24) NOT NULL PRIMARY KEY,
  session_id VARCHAR(24) NULL,
  run_id     VARCHAR(24) NULL,
  user_id    VARCHAR(32) NOT NULL,
  reason     VARCHAR(24) NOT NULL,
  summary    VARCHAR(500) NOT NULL,
  change_id  VARCHAR(32) NULL,
  status     VARCHAR(8) NOT NULL,
  created_at DATETIME(3) NOT NULL,
  closed_at  DATETIME(3) NULL,
  CONSTRAINT ck_handoff_reason CHECK (reason IN ('user_request', 'policy_exception', 'unknown_execution', 'model_unavailable', 'out_of_scope', 'data_incomplete', 'verify_mismatch', 'other')),
  CONSTRAINT ck_handoff_status CHECK (status IN ('OPEN', 'CLOSED'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE audit_log (
  id          BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  at          DATETIME(3) NOT NULL,
  actor       VARCHAR(32) NOT NULL,
  actor_role  VARCHAR(16) NULL,
  action      VARCHAR(48) NOT NULL,
  target      VARCHAR(48) NULL,
  run_id      VARCHAR(24) NULL,
  change_id   VARCHAR(32) NULL,
  result      VARCHAR(24) NOT NULL,
  error_code  VARCHAR(48) NULL,
  detail_json JSON NULL,
  KEY ix_control_audit_run (run_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TRIGGER trg_control_audit_no_update BEFORE UPDATE ON audit_log FOR EACH ROW
SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'APPEND_ONLY';
CREATE TRIGGER trg_control_audit_no_delete BEFORE DELETE ON audit_log FOR EACH ROW
SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'APPEND_ONLY';
