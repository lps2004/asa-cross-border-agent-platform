-- migrations/trade/0001_init.sql
-- schema: asa_trade | writer: TradeService (account asa_trade)
-- source: docs/04_数据库设计说明书.md §5.2 (v0.3 frozen); append-only, do not edit after apply.

-- schema: asa_trade（写者：TradeService，账号 asa_trade）
CREATE TABLE schema_migrations (
  version    INT NOT NULL PRIMARY KEY,
  name       VARCHAR(128) NOT NULL,
  applied_at DATETIME(3) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE meta (
  meta_key   VARCHAR(64) NOT NULL PRIMARY KEY,
  meta_value TEXT NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE sequences (
  name      VARCHAR(64) NOT NULL PRIMARY KEY,
  seq_value INT NOT NULL,
  CONSTRAINT ck_sequences_value CHECK (seq_value >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE policies (
  version      VARCHAR(16) NOT NULL PRIMARY KEY,
  payload_json JSON NOT NULL,
  active       TINYINT NOT NULL,
  active_flag  TINYINT GENERATED ALWAYS AS (IF(active = 1, 1, NULL)) STORED,
  created_at   DATETIME(3) NOT NULL,
  CONSTRAINT ck_policies_active CHECK (active IN (0, 1)),
  CONSTRAINT uq_policies_active UNIQUE (active_flag)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE serviceable_regions (
  id       INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  province VARCHAR(32) NOT NULL,
  city     VARCHAR(32) NOT NULL,
  district VARCHAR(32) NOT NULL,
  CONSTRAINT uq_regions UNIQUE (province, city, district)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE addresses (
  id          BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  customer_id VARCHAR(32) NOT NULL,
  recipient   VARCHAR(64) NOT NULL,
  phone       VARCHAR(32) NOT NULL,
  province    VARCHAR(32) NOT NULL,
  city        VARCHAR(32) NOT NULL,
  district    VARCHAR(32) NOT NULL,
  detail      VARCHAR(255) NOT NULL,
  created_at  DATETIME(3) NOT NULL,
  KEY ix_addresses_customer (customer_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE orders (
  id                    BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  order_no              VARCHAR(32) NOT NULL,
  customer_id           VARCHAR(32) NOT NULL,
  status                VARCHAR(16) NOT NULL,
  goods_amount_cents    BIGINT NOT NULL,
  freight_cents         BIGINT NOT NULL,
  discount_cents        BIGINT NOT NULL,
  paid_amount_cents     BIGINT NOT NULL,
  paid_at               DATETIME(3) NOT NULL,
  shipped_at            DATETIME(3) NULL,
  delivered_at          DATETIME(3) NULL,
  address_id            BIGINT NOT NULL,
  address_changed_count INT NOT NULL DEFAULT 0,
  snapshot_version      INT NOT NULL DEFAULT 1,
  created_at            DATETIME(3) NOT NULL,
  updated_at            DATETIME(3) NOT NULL,
  CONSTRAINT uq_orders_order_no UNIQUE (order_no),
  CONSTRAINT fk_orders_address FOREIGN KEY (address_id) REFERENCES addresses(id),
  CONSTRAINT ck_orders_status CHECK (status IN ('PAID', 'SHIPPED', 'DELIVERED', 'CANCELLED')),
  CONSTRAINT ck_orders_nonneg CHECK (goods_amount_cents >= 0 AND freight_cents >= 0 AND discount_cents >= 0 AND paid_amount_cents >= 0),
  CONSTRAINT ck_orders_paid CHECK (paid_amount_cents = goods_amount_cents - discount_cents + freight_cents),
  CONSTRAINT ck_orders_versions CHECK (snapshot_version >= 1 AND address_changed_count >= 0),
  CONSTRAINT ck_orders_status_time CHECK (
       (status = 'PAID'      AND shipped_at IS NULL     AND delivered_at IS NULL)
    OR (status = 'SHIPPED'   AND shipped_at IS NOT NULL AND delivered_at IS NULL)
    OR (status = 'DELIVERED' AND shipped_at IS NOT NULL AND delivered_at IS NOT NULL)
    OR (status = 'CANCELLED')
  ),
  KEY ix_orders_customer (customer_id, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE order_items (
  id                   BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  order_id             BIGINT NOT NULL,
  line_no              INT NOT NULL,
  sku                  VARCHAR(48) NOT NULL,
  title                VARCHAR(128) NOT NULL,
  category             VARCHAR(16) NOT NULL,
  qty                  INT NOT NULL,
  unit_price_cents     BIGINT NOT NULL,
  discount_share_cents BIGINT NOT NULL,
  returned_qty         INT NOT NULL DEFAULT 0,
  opened               TINYINT NOT NULL,
  final_sale           TINYINT NOT NULL,
  cross_border         TINYINT NOT NULL,
  delivered_at         DATETIME(3) NULL,
  CONSTRAINT uq_items_order_line UNIQUE (order_id, line_no),
  CONSTRAINT fk_items_order FOREIGN KEY (order_id) REFERENCES orders(id),
  CONSTRAINT ck_items_category CHECK (category IN ('standard', 'apparel', 'electronics', 'beauty', 'final_sale', 'cross_border')),
  CONSTRAINT ck_items_qty CHECK (qty > 0 AND returned_qty BETWEEN 0 AND qty),
  CONSTRAINT ck_items_money CHECK (unit_price_cents >= 0 AND discount_share_cents >= 0),
  CONSTRAINT ck_items_flags CHECK (opened IN (0, 1) AND final_sale IN (0, 1) AND cross_border IN (0, 1)),
  CONSTRAINT ck_items_category_flags CHECK (
       (category = 'final_sale' AND final_sale = 1) OR (category <> 'final_sale' AND final_sale = 0)
  ),
  CONSTRAINT ck_items_category_flags2 CHECK (
       (category = 'cross_border' AND cross_border = 1) OR (category <> 'cross_border' AND cross_border = 0)
  ),
  KEY ix_items_order (order_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE refunds (
  id                   BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  refund_no            VARCHAR(32) NOT NULL,
  idempotency_key      VARCHAR(32) NOT NULL,
  order_id             BIGINT NOT NULL,
  goods_refund_cents   BIGINT NOT NULL,
  freight_refund_cents BIGINT NOT NULL,
  amount_cents         BIGINT NOT NULL,
  lines_json           JSON NOT NULL,
  reason_code          VARCHAR(16) NOT NULL,
  policy_version       VARCHAR(16) NOT NULL,
  snapshot_version     INT NOT NULL,
  request_hash         CHAR(64) NOT NULL,
  operator             VARCHAR(32) NOT NULL,
  via                  VARCHAR(32) NOT NULL DEFAULT 'after_sales_agent',
  created_at           DATETIME(3) NOT NULL,
  CONSTRAINT uq_refunds_no UNIQUE (refund_no),
  CONSTRAINT uq_refunds_idem UNIQUE (idempotency_key),
  CONSTRAINT fk_refunds_order FOREIGN KEY (order_id) REFERENCES orders(id),
  CONSTRAINT ck_refunds_amount CHECK (
       amount_cents > 0 AND goods_refund_cents >= 0 AND freight_refund_cents >= 0
       AND amount_cents = goods_refund_cents + freight_refund_cents
  ),
  CONSTRAINT ck_refunds_reason CHECK (reason_code IN ('no_reason', 'quality', 'damaged', 'wrong_item')),
  KEY ix_refunds_order (order_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TRIGGER trg_refunds_no_update BEFORE UPDATE ON refunds FOR EACH ROW
SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'APPEND_ONLY';
CREATE TRIGGER trg_refunds_no_delete BEFORE DELETE ON refunds FOR EACH ROW
SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'APPEND_ONLY';

CREATE TABLE address_changes (
  id               BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  change_no        VARCHAR(32) NOT NULL,
  idempotency_key  VARCHAR(32) NOT NULL,
  order_id         BIGINT NOT NULL,
  old_address_id   BIGINT NOT NULL,
  new_address_id   BIGINT NOT NULL,
  old_address_json JSON NOT NULL,
  new_address_json JSON NOT NULL,
  request_hash     CHAR(64) NOT NULL,
  operator         VARCHAR(32) NOT NULL,
  via              VARCHAR(32) NOT NULL DEFAULT 'after_sales_agent',
  created_at       DATETIME(3) NOT NULL,
  CONSTRAINT uq_ac_no UNIQUE (change_no),
  CONSTRAINT uq_ac_idem UNIQUE (idempotency_key),
  CONSTRAINT uq_ac_order UNIQUE (order_id),
  CONSTRAINT fk_ac_order FOREIGN KEY (order_id) REFERENCES orders(id),
  CONSTRAINT fk_ac_old_addr FOREIGN KEY (old_address_id) REFERENCES addresses(id),
  CONSTRAINT fk_ac_new_addr FOREIGN KEY (new_address_id) REFERENCES addresses(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TRIGGER trg_address_changes_no_update BEFORE UPDATE ON address_changes FOR EACH ROW
SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'APPEND_ONLY';
CREATE TRIGGER trg_address_changes_no_delete BEFORE DELETE ON address_changes FOR EACH ROW
SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'APPEND_ONLY';

-- 交易侧幂等回执：有行 = 已提交成功（SUCCEEDED）；无行 = NOT_FOUND；FAILED 只记在控制库
CREATE TABLE executions (
  idempotency_key VARCHAR(32) NOT NULL PRIMARY KEY,
  kind            VARCHAR(16) NOT NULL,
  order_id        BIGINT NOT NULL,
  request_hash    CHAR(64) NOT NULL,
  receipt_json    JSON NOT NULL,
  created_at      DATETIME(3) NOT NULL,
  CONSTRAINT ck_trade_exec_kind CHECK (kind IN ('refund', 'address_change')),
  CONSTRAINT fk_trade_exec_order FOREIGN KEY (order_id) REFERENCES orders(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE audit_log (
  id               BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  at               DATETIME(3) NOT NULL,
  actor            VARCHAR(32) NOT NULL,
  on_behalf_of     VARCHAR(32) NULL,
  via              VARCHAR(32) NOT NULL,
  action           VARCHAR(48) NOT NULL,
  target           VARCHAR(48) NOT NULL,
  idempotency_key  VARCHAR(32) NULL,
  args_digest      CHAR(64) NOT NULL,
  result           VARCHAR(16) NOT NULL,
  error_code       VARCHAR(48) NULL,
  snapshot_version INT NULL,
  detail_json      JSON NULL,
  CONSTRAINT ck_trade_audit_result CHECK (result IN ('SUCCEEDED', 'REJECTED', 'REPLAYED', 'CONFLICT')),
  KEY ix_trade_audit_target (target)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TRIGGER trg_trade_audit_no_update BEFORE UPDATE ON audit_log FOR EACH ROW
SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'APPEND_ONLY';
CREATE TRIGGER trg_trade_audit_no_delete BEFORE DELETE ON audit_log FOR EACH ROW
SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'APPEND_ONLY';

CREATE OR REPLACE VIEW v_order_financials AS
SELECT o.order_no,
       o.paid_amount_cents,
       COALESCE((SELECT SUM(r.amount_cents) FROM refunds r WHERE r.order_id = o.id), 0) AS refunded_cents,
       o.paid_amount_cents - COALESCE((SELECT SUM(r.amount_cents) FROM refunds r WHERE r.order_id = o.id), 0) AS remaining_cents
FROM orders o;
