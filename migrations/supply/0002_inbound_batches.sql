-- migrations/supply/0002_inbound_batches.sql
-- schema: asa_supply | writer: SupplyService (account asa_supply)
-- SP-2027-02-v3: batch-level in-transit inventory with ETA dates.
-- A snapshot is immutable once written; rows are inserted only when a new
-- inventory snapshot version is created. No append-only trigger is needed:
-- runtime services never mutate this table.

CREATE TABLE inventory_inbound_batches (
  snapshot_version INT NOT NULL,
  batch_id         VARCHAR(32) NOT NULL,
  sku_id           VARCHAR(24) NOT NULL,
  warehouse_id     VARCHAR(16) NOT NULL,
  qty              INT NOT NULL,
  eta_date         DATE NOT NULL,
  transport_mode   VARCHAR(8) NULL,
  source_ref       VARCHAR(128) NULL,
  status           VARCHAR(16) NOT NULL DEFAULT 'IN_TRANSIT',
  PRIMARY KEY (snapshot_version, batch_id),
  KEY ix_inbound_batches_sku_eta (snapshot_version, sku_id, eta_date),
  CONSTRAINT fk_inbound_batches_snapshot FOREIGN KEY (snapshot_version)
    REFERENCES inventory_snapshots(snapshot_version),
  CONSTRAINT fk_inbound_batches_sku FOREIGN KEY (sku_id) REFERENCES skus(sku_id),
  CONSTRAINT fk_inbound_batches_wh FOREIGN KEY (warehouse_id) REFERENCES warehouses(warehouse_id),
  CONSTRAINT ck_inbound_batches_qty CHECK (qty > 0),
  CONSTRAINT ck_inbound_batches_transport CHECK (transport_mode IS NULL OR transport_mode IN ('sea', 'air')),
  CONSTRAINT ck_inbound_batches_status CHECK (status IN ('IN_TRANSIT'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;