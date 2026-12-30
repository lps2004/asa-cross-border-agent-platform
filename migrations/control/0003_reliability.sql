-- migrations/control/0003_reliability.sql
-- M18 reliability storage: HTTP idempotency records and transactional outbox events.
CREATE TABLE idempotency_records (
  scope_key         CHAR(64) NOT NULL PRIMARY KEY,
  tenant_id         VARCHAR(24) NOT NULL,
  env_id            VARCHAR(24) NOT NULL,
  principal_id      VARCHAR(32) NOT NULL,
  method            VARCHAR(8) NOT NULL,
  path              VARCHAR(255) NOT NULL,
  idempotency_key   VARCHAR(128) NOT NULL,
  request_hash      CHAR(64) NOT NULL,
  status            VARCHAR(12) NOT NULL,
  response_status   INT NULL,
  response_body     MEDIUMTEXT NULL,
  created_at        DATETIME(3) NOT NULL,
  updated_at        DATETIME(3) NOT NULL,
  expires_at        DATETIME(3) NOT NULL,
  CONSTRAINT ck_idem_status CHECK (status IN ('PROCESSING', 'COMPLETED')),
  KEY ix_idem_expires (expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE outbox_events (
  event_id        VARCHAR(36) NOT NULL PRIMARY KEY,
  tenant_id       VARCHAR(24) NOT NULL,
  env_id          VARCHAR(24) NOT NULL,
  event_type      VARCHAR(64) NOT NULL,
  aggregate_type  VARCHAR(32) NOT NULL,
  aggregate_id    VARCHAR(64) NOT NULL,
  payload_json    JSON NOT NULL,
  status          VARCHAR(16) NOT NULL,
  attempts        INT NOT NULL DEFAULT 0,
  next_attempt_at DATETIME(3) NOT NULL,
  lease_until     DATETIME(3) NULL,
  last_error      VARCHAR(500) NULL,
  created_at      DATETIME(3) NOT NULL,
  updated_at      DATETIME(3) NOT NULL,
  sent_at         DATETIME(3) NULL,
  CONSTRAINT ck_outbox_status CHECK (status IN ('PENDING', 'PROCESSING', 'SENT', 'DEAD_LETTER')),
  CONSTRAINT ck_outbox_attempts CHECK (attempts >= 0),
  KEY ix_outbox_due (status, next_attempt_at),
  KEY ix_outbox_agg (aggregate_type, aggregate_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
