-- schema: asa_control | M19 v5 replenishment demand validity columns (nullable, no backfill)
ALTER TABLE changes
  ADD COLUMN demand_valid_until DATETIME(3) NULL,
  ADD COLUMN supersedes_change_id VARCHAR(64) NULL,
  ADD KEY ix_changes_demand_valid (status, demand_valid_until);
