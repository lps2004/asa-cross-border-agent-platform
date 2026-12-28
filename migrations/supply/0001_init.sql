-- migrations/supply/0001_init.sql
-- schema: asa_supply | writer: SupplyService (account asa_supply)
-- source: docs/04_数据库设计说明书.md §4.2 (v0.3 frozen); append-only, do not edit after apply.

-- schema: asa_supply（写者：SupplyService，账号 asa_supply）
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
  CONSTRAINT ck_supply_sequences_value CHECK (seq_value >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE warehouses (
  warehouse_id VARCHAR(16) NOT NULL PRIMARY KEY,
  name         VARCHAR(64) NOT NULL,
  country      VARCHAR(32) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE suppliers (
  supplier_id VARCHAR(16) NOT NULL PRIMARY KEY,
  name        VARCHAR(64) NOT NULL,
  country     VARCHAR(32) NOT NULL,
  currency    CHAR(3) NOT NULL DEFAULT 'USD'
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE skus (
  sku_id           VARCHAR(24) NOT NULL PRIMARY KEY,
  title            VARCHAR(128) NOT NULL,
  category         VARCHAR(16) NOT NULL,
  warehouse_id     VARCHAR(16) NOT NULL,
  supplier_id      VARCHAR(16) NOT NULL,
  unit_cost_cents  BIGINT NOT NULL,
  moq              INT NOT NULL,
  pack_size        INT NOT NULL,
  active           TINYINT NOT NULL DEFAULT 1,
  CONSTRAINT fk_skus_wh FOREIGN KEY (warehouse_id) REFERENCES warehouses(warehouse_id),
  CONSTRAINT fk_skus_supplier FOREIGN KEY (supplier_id) REFERENCES suppliers(supplier_id),
  CONSTRAINT ck_skus_cost CHECK (unit_cost_cents > 0),
  CONSTRAINT ck_skus_moq CHECK (moq > 0 AND pack_size > 0),
  CONSTRAINT ck_skus_active CHECK (active IN (0, 1))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE supply_policies (
  version     VARCHAR(16) NOT NULL PRIMARY KEY,
  payload_json JSON NOT NULL,
  active      TINYINT NOT NULL,
  active_flag TINYINT GENERATED ALWAYS AS (IF(active = 1, 1, NULL)) STORED,
  created_at  DATETIME(3) NOT NULL,
  CONSTRAINT ck_supply_policies_active CHECK (active IN (0, 1)),
  CONSTRAINT uq_supply_policies_active UNIQUE (active_flag)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE inventory_snapshots (
  snapshot_version INT NOT NULL PRIMARY KEY,
  as_of            DATETIME(3) NOT NULL,
  snapshot_hash    CHAR(64) NOT NULL,
  created_at       DATETIME(3) NOT NULL,
  CONSTRAINT ck_inv_snap_ver CHECK (snapshot_version >= 1)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE inventory_items (
  snapshot_version INT NOT NULL,
  sku_id           VARCHAR(24) NOT NULL,
  on_hand_qty      INT NOT NULL,
  in_transit_qty   INT NOT NULL,
  reserved_qty     INT NOT NULL,
  PRIMARY KEY (snapshot_version, sku_id),
  CONSTRAINT fk_inv_items_snapshot FOREIGN KEY (snapshot_version) REFERENCES inventory_snapshots(snapshot_version),
  CONSTRAINT fk_inv_items_sku FOREIGN KEY (sku_id) REFERENCES skus(sku_id),
  CONSTRAINT ck_inv_items_nonneg CHECK (on_hand_qty >= 0 AND in_transit_qty >= 0 AND reserved_qty >= 0 AND reserved_qty <= on_hand_qty)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE sales_history (
  sku_id     VARCHAR(24) NOT NULL,
  sale_date  DATE NOT NULL,
  qty        INT NOT NULL,
  promo_flag TINYINT NOT NULL DEFAULT 0,
  PRIMARY KEY (sku_id, sale_date),
  CONSTRAINT fk_sales_sku FOREIGN KEY (sku_id) REFERENCES skus(sku_id),
  CONSTRAINT ck_sales_qty CHECK (qty >= 0),
  CONSTRAINT ck_sales_promo CHECK (promo_flag IN (0, 1))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE promo_calendar (
  id         BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  sku_id     VARCHAR(24) NOT NULL,
  promo_date DATE NOT NULL,
  promo_name VARCHAR(64) NOT NULL,
  CONSTRAINT uq_promo_sku_date UNIQUE (sku_id, promo_date),
  CONSTRAINT fk_promo_sku FOREIGN KEY (sku_id) REFERENCES skus(sku_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE purchase_orders (
  id                    BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  po_no                 VARCHAR(32) NOT NULL,
  idempotency_key       VARCHAR(32) NOT NULL,
  change_id             VARCHAR(32) NOT NULL,
  supplier_id           VARCHAR(16) NOT NULL,
  warehouse_id          VARCHAR(16) NOT NULL,
  currency              CHAR(3) NOT NULL DEFAULT 'USD',
  total_amount_cents    BIGINT NOT NULL,
  status                VARCHAR(12) NOT NULL DEFAULT 'DRAFT',
  expected_arrival_date DATE NOT NULL,
  request_hash          CHAR(64) NOT NULL,
  operator              VARCHAR(32) NOT NULL,
  via                   VARCHAR(32) NOT NULL DEFAULT 'replenish_agent',
  created_at            DATETIME(3) NOT NULL,
  CONSTRAINT uq_po_no UNIQUE (po_no),
  CONSTRAINT uq_po_idem_supplier UNIQUE (idempotency_key, supplier_id),
  CONSTRAINT fk_po_supplier FOREIGN KEY (supplier_id) REFERENCES suppliers(supplier_id),
  CONSTRAINT fk_po_wh FOREIGN KEY (warehouse_id) REFERENCES warehouses(warehouse_id),
  CONSTRAINT ck_po_total CHECK (total_amount_cents > 0),
  CONSTRAINT ck_po_status CHECK (status IN ('DRAFT'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TRIGGER trg_po_no_update BEFORE UPDATE ON purchase_orders FOR EACH ROW
SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'APPEND_ONLY';
CREATE TRIGGER trg_po_no_delete BEFORE DELETE ON purchase_orders FOR EACH ROW
SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'APPEND_ONLY';

CREATE TABLE purchase_order_lines (
  id                BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  purchase_order_id BIGINT NOT NULL,
  line_no           INT NOT NULL,
  sku_id            VARCHAR(24) NOT NULL,
  qty               INT NOT NULL,
  unit_cost_cents   BIGINT NOT NULL,
  line_amount_cents BIGINT NOT NULL,
  CONSTRAINT uq_po_lines_order_line UNIQUE (purchase_order_id, line_no),
  CONSTRAINT fk_po_lines_po FOREIGN KEY (purchase_order_id) REFERENCES purchase_orders(id),
  CONSTRAINT fk_po_lines_sku FOREIGN KEY (sku_id) REFERENCES skus(sku_id),
  CONSTRAINT ck_po_lines_qty CHECK (qty > 0),
  CONSTRAINT ck_po_lines_cost CHECK (unit_cost_cents > 0),
  CONSTRAINT ck_po_lines_amount CHECK (line_amount_cents = qty * unit_cost_cents)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TRIGGER trg_po_lines_no_update BEFORE UPDATE ON purchase_order_lines FOR EACH ROW
SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'APPEND_ONLY';
CREATE TRIGGER trg_po_lines_no_delete BEFORE DELETE ON purchase_order_lines FOR EACH ROW
SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'APPEND_ONLY';

CREATE TABLE shipping_orders (
  id               BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  shipping_no      VARCHAR(32) NOT NULL,
  idempotency_key  VARCHAR(32) NOT NULL,
  change_id        VARCHAR(32) NOT NULL,
  supplier_id      VARCHAR(16) NOT NULL,
  warehouse_id     VARCHAR(16) NOT NULL,
  transport_mode   VARCHAR(8) NOT NULL,
  status           VARCHAR(12) NOT NULL DEFAULT 'DRAFT',
  eta_date         DATE NOT NULL,
  request_hash     CHAR(64) NOT NULL,
  operator         VARCHAR(32) NOT NULL,
  via              VARCHAR(32) NOT NULL DEFAULT 'replenish_agent',
  created_at       DATETIME(3) NOT NULL,
  CONSTRAINT uq_shipping_no UNIQUE (shipping_no),
  CONSTRAINT uq_shipping_idem_group UNIQUE (idempotency_key, supplier_id, transport_mode),
  CONSTRAINT fk_shipping_supplier FOREIGN KEY (supplier_id) REFERENCES suppliers(supplier_id),
  CONSTRAINT fk_shipping_wh FOREIGN KEY (warehouse_id) REFERENCES warehouses(warehouse_id),
  CONSTRAINT ck_shipping_mode CHECK (transport_mode IN ('sea', 'air')),
  CONSTRAINT ck_shipping_status CHECK (status IN ('DRAFT'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TRIGGER trg_shipping_no_update BEFORE UPDATE ON shipping_orders FOR EACH ROW
SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'APPEND_ONLY';
CREATE TRIGGER trg_shipping_no_delete BEFORE DELETE ON shipping_orders FOR EACH ROW
SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'APPEND_ONLY';

CREATE TABLE shipping_order_lines (
  id                BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  shipping_order_id BIGINT NOT NULL,
  line_no           INT NOT NULL,
  sku_id            VARCHAR(24) NOT NULL,
  qty               INT NOT NULL,
  CONSTRAINT uq_shipping_lines_order_line UNIQUE (shipping_order_id, line_no),
  CONSTRAINT fk_shipping_lines_order FOREIGN KEY (shipping_order_id) REFERENCES shipping_orders(id),
  CONSTRAINT fk_shipping_lines_sku FOREIGN KEY (sku_id) REFERENCES skus(sku_id),
  CONSTRAINT ck_shipping_lines_qty CHECK (qty > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TRIGGER trg_shipping_lines_no_update BEFORE UPDATE ON shipping_order_lines FOR EACH ROW
SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'APPEND_ONLY';
CREATE TRIGGER trg_shipping_lines_no_delete BEFORE DELETE ON shipping_order_lines FOR EACH ROW
SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'APPEND_ONLY';

-- 补货侧幂等回执：有行 = 已提交成功（SUCCEEDED）；无行 = NOT_FOUND；FAILED 只记在控制库
CREATE TABLE replenish_executions (
  idempotency_key VARCHAR(32) NOT NULL PRIMARY KEY,
  change_id       VARCHAR(32) NOT NULL,
  request_hash    CHAR(64) NOT NULL,
  receipt_json    JSON NOT NULL,
  created_at      DATETIME(3) NOT NULL,
  CONSTRAINT uq_replenish_exec_change UNIQUE (change_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TRIGGER trg_replenish_exec_no_update BEFORE UPDATE ON replenish_executions FOR EACH ROW
SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'APPEND_ONLY';
CREATE TRIGGER trg_replenish_exec_no_delete BEFORE DELETE ON replenish_executions FOR EACH ROW
SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'APPEND_ONLY';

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
  CONSTRAINT ck_supply_audit_result CHECK (result IN ('SUCCEEDED', 'REJECTED', 'REPLAYED', 'CONFLICT')),
  KEY ix_supply_audit_target (target)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TRIGGER trg_supply_audit_no_update BEFORE UPDATE ON audit_log FOR EACH ROW
SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'APPEND_ONLY';
CREATE TRIGGER trg_supply_audit_no_delete BEFORE DELETE ON audit_log FOR EACH ROW
SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'APPEND_ONLY';
