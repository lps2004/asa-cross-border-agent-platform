-- migrations/intel/0003_auth.sql
-- M18 authentication storage: credentials, rotating refresh-token families, login throttling.
CREATE TABLE auth_credentials (
  credential_id  VARCHAR(32) NOT NULL PRIMARY KEY,
  tenant_id      VARCHAR(24) NOT NULL,
  user_id        VARCHAR(24) NOT NULL,
  username       VARCHAR(64) NOT NULL,
  password_hash  VARCHAR(255) NOT NULL,
  status         VARCHAR(12) NOT NULL DEFAULT 'ACTIVE',
  created_at     DATETIME(3) NOT NULL,
  updated_at     DATETIME(3) NOT NULL,
  CONSTRAINT uq_auth_cred_username UNIQUE (username),
  CONSTRAINT ck_auth_cred_status CHECK (status IN ('ACTIVE', 'DISABLED')),
  CONSTRAINT fk_auth_cred_user FOREIGN KEY (user_id) REFERENCES users(user_id),
  KEY ix_auth_cred_user (tenant_id, user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE auth_refresh_tokens (
  token_id        VARCHAR(32) NOT NULL PRIMARY KEY,
  family_id       VARCHAR(32) NOT NULL,
  tenant_id       VARCHAR(24) NOT NULL,
  user_id         VARCHAR(24) NOT NULL,
  env_id          VARCHAR(24) NOT NULL,
  token_hash      CHAR(64) NOT NULL,
  status          VARCHAR(12) NOT NULL,
  expires_at      DATETIME(3) NOT NULL,
  created_at      DATETIME(3) NOT NULL,
  rotated_at      DATETIME(3) NULL,
  replaced_by     VARCHAR(32) NULL,
  revoked_reason  VARCHAR(64) NULL,
  CONSTRAINT uq_auth_refresh_hash UNIQUE (token_hash),
  CONSTRAINT ck_auth_refresh_status CHECK (status IN ('ACTIVE', 'ROTATED', 'REVOKED', 'EXPIRED')),
  CONSTRAINT fk_auth_refresh_user FOREIGN KEY (user_id) REFERENCES users(user_id),
  KEY ix_auth_refresh_family (family_id),
  KEY ix_auth_refresh_user (tenant_id, user_id),
  KEY ix_auth_refresh_expires (expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE auth_login_attempts (
  attempt_key        VARCHAR(160) NOT NULL PRIMARY KEY,
  failures           INT NOT NULL DEFAULT 0,
  window_started_at  DATETIME(3) NOT NULL,
  locked_until       DATETIME(3) NULL,
  updated_at         DATETIME(3) NOT NULL,
  CONSTRAINT ck_auth_attempts_nonneg CHECK (failures >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
