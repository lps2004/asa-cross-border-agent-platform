-- migrations/supply/0003_warehouse_read_facts.sql
-- schema: asa_supply | writer: SupplyService (account asa_supply)
-- M16 read-only warehouse facts:
--   1) stock buckets frozen_qty / unusable_qty on immutable snapshots;
--   2) snapshot schema/source metadata so old schema-1 hashes stay valid;
--   3) snapshot-scoped receiving/QC facts for discrepancy checks.
-- Existing snapshot rows keep defaults (schema=1, buckets=0); no history rewrite.

ALTER TABLE inventory_snapshots
  ADD COLUMN snapshot_schema TINYINT NOT NULL DEFAULT 1 AFTER snapshot_hash,
  ADD COLUMN source_system VARCHAR(16) NULL AFTER snapshot_schema,
  ADD COLUMN source_ref VARCHAR(160) NULL AFTER source_system,
  ADD CONSTRAINT ck_inv_snap_schema CHECK (snapshot_schema IN (1, 2));

ALTER TABLE inventory_items
  ADD COLUMN frozen_qty INT NOT NULL DEFAULT 0 AFTER reserved_qty,
  ADD COLUMN unusable_qty INT NOT NULL DEFAULT 0 AFTER frozen_qty,
  ADD CONSTRAINT ck_inv_items_buckets CHECK (
    frozen_qty >= 0
    AND unusable_qty >= 0
    AND reserved_qty + frozen_qty + unusable_qty <= on_hand_qty
  );

CREATE TABLE inventory_receipt_facts (
  snapshot_version   INT NOT NULL,
  receipt_id         VARCHAR(48) NOT NULL,
  sku_id             VARCHAR(24) NOT NULL,
  warehouse_id       VARCHAR(16) NOT NULL,
  purchase_order_ref VARCHAR(64) NULL,
  expected_qty       INT NOT NULL,
  received_qty       INT NOT NULL,
  qualified_qty      INT NOT NULL,
  inspection_status  VARCHAR(16) NOT NULL,
  source_ref         VARCHAR(128) NULL,
  source_updated_at  DATETIME(3) NULL,
  PRIMARY KEY (snapshot_version, receipt_id),
  KEY ix_receipt_facts_sku (snapshot_version, sku_id),
  CONSTRAINT fk_receipt_facts_snapshot FOREIGN KEY (snapshot_version)
    REFERENCES inventory_snapshots(snapshot_version),
  CONSTRAINT fk_receipt_facts_sku FOREIGN KEY (sku_id) REFERENCES skus(sku_id),
  CONSTRAINT fk_receipt_facts_wh FOREIGN KEY (warehouse_id) REFERENCES warehouses(warehouse_id),
  CONSTRAINT ck_receipt_facts_qty CHECK (
    expected_qty >= 0
    AND received_qty >= 0
    AND qualified_qty >= 0
    AND qualified_qty <= received_qty
  ),
  CONSTRAINT ck_receipt_facts_status CHECK (
    inspection_status IN ('PENDING', 'PASSED', 'PARTIAL', 'FAILED')
  )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;