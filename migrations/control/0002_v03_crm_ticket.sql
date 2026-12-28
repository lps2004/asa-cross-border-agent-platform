-- migrations/control/0002_v03_crm_ticket.sql
-- schema: asa_control | v0.3: extend changes.domain/action and tasks.kind for crm/internal_ticket
-- source: docs/04_数据库设计说明书.md §13.3; unqualified table names so it applies to main and test schemas.

ALTER TABLE changes DROP CHECK ck_changes_domain;
ALTER TABLE changes ADD CONSTRAINT ck_changes_domain CHECK (domain IN ('supply','aftersales','crm'));

ALTER TABLE changes DROP CHECK ck_changes_action;
ALTER TABLE changes ADD CONSTRAINT ck_changes_action CHECK (
     (domain = 'supply'    AND action = 'replenishment')
  OR (domain = 'aftersales' AND action IN ('refund','address_change'))
  OR (domain = 'crm'       AND action = 'internal_ticket')
);

ALTER TABLE changes DROP CHECK ck_changes_amt;
ALTER TABLE changes ADD CONSTRAINT ck_changes_amt CHECK (
     (action IN ('refund','replenishment') AND amount_cents IS NOT NULL)
  OR (action IN ('address_change','internal_ticket') AND amount_cents IS NULL)
);

ALTER TABLE tasks DROP CHECK ck_tasks_kind;
ALTER TABLE tasks ADD CONSTRAINT ck_tasks_kind CHECK (kind IN ('replenish','refund','address_change','internal_ticket','handoff'));
