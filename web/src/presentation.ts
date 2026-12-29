import type { WorkbenchApproval, WorkbenchReceipt, WorkbenchVerification } from "./api/types";
import { parseBackendTime } from "./api/client";

export interface StatusMeta {
  label: string;
  color: string;
}

export const ACTION_LABELS: Record<string, string> = {
  replenishment: "补货申请",
  refund: "退款申请",
  address_change: "修改地址申请",
  internal_ticket: "内部工单",
};

export const WRITE_ACTION_LABELS: Record<string, string> = {
  create_purchase_order_draft: "采购单草稿",
  create_shipping_order: "头程运输单",
  refund: "退款",
  address_change: "改址",
  create_internal_ticket: "内部工单",
};

export const TRANSPORT_LABELS: Record<string, string> = {
  air: "空运",
  sea: "海运",
  rail: "铁运",
  truck: "陆运",
  express: "快递",
};

export function actionLabel(action?: string | null, provided?: string | null): string {
  if (provided) return provided;
  if (!action) return "未知动作";
  return ACTION_LABELS[action] ?? action;
}

export function writeActionLabel(code: string): string {
  return WRITE_ACTION_LABELS[code] ?? code;
}

export function approvalWriteLabels(a: Pick<WorkbenchApproval, "action" | "write_actions" | "write_action_labels">): string[] {
  if (a.write_action_labels?.length) return a.write_action_labels;
  return (a.write_actions ?? []).map(writeActionLabel);
}

export function approvalExpired(a: Pick<WorkbenchApproval, "status" | "expires_at" | "apply_expires_at">, now = Date.now()): boolean {
  const gateMs = parseBackendTime(a.expires_at);
  const applyMs = parseBackendTime(a.apply_expires_at);
  const gateExpired = gateMs !== null ? gateMs <= now : false;
  if (a.status === "PENDING") return gateExpired;
  if (a.status === "APPROVED") {
    if (gateExpired) return true;
    if (applyMs !== null && applyMs <= now) return true;
  }
  return false;
}

export type QueueBucket = "pending" | "approved" | "closed";

export function approvalBucket(a: Pick<WorkbenchApproval, "status" | "change_status" | "expires_at" | "apply_expires_at">, now = Date.now()): QueueBucket {
  if (a.status === "PENDING") return approvalExpired(a, now) ? "closed" : "pending";
  if (a.status === "APPROVED" && a.change_status === "APPROVED" && !approvalExpired(a, now)) return "approved";
  return "closed";
}

export function approvalStatusDisplay(a: Pick<WorkbenchApproval, "status" | "change_status" | "expires_at" | "apply_expires_at">): StatusMeta {
  if (a.status === "APPROVED" && a.change_status === "APPLIED") return { label: "已执行", color: "green" };
  if (a.status === "APPROVED" && approvalExpired(a)) return { label: "执行窗口已过期", color: "default" };
  if (a.status === "APPROVED") return { label: "已批准 · 待执行", color: "green" };
  if (a.status === "PENDING") {
    return approvalExpired(a) ? { label: "已过期", color: "default" } : { label: "待审批", color: "orange" };
  }
  if (a.status === "REJECTED") return { label: "已拒绝", color: "red" };
  if (a.status === "EXPIRED") return { label: "已过期", color: "default" };
  return { label: a.status, color: "default" };
}

export function approvedAmountCents(a: Pick<WorkbenchApproval, "action" | "amount_cents" | "approved_sku_ids" | "staged_items">): number | null {
  if (a.action === "replenishment" && a.approved_sku_ids?.length && a.staged_items?.length) {
    const approved = new Set(a.approved_sku_ids);
    const sum = a.staged_items
      .filter((item) => approved.has(String(item.sku_id ?? "")))
      .reduce((acc, item) => acc + Number(item.est_cost_cents ?? 0), 0);
    if (sum > 0) return sum;
  }
  return a.amount_cents ?? null;
}

export function isPartialApproval(a: Pick<WorkbenchApproval, "action" | "approved_sku_ids" | "staged_sku_ids" | "staged_items">): boolean {
  if (a.action !== "replenishment" || !a.approved_sku_ids?.length) return false;
  const total = a.staged_sku_ids?.length ?? a.staged_items?.length ?? 0;
  return total > 0 && a.approved_sku_ids.length < total;
}

export function approvedScopeText(a: WorkbenchApproval): string {
  const total = a.staged_sku_ids?.length ?? a.staged_items?.length ?? 0;
  if (a.status === "REJECTED") return "已拒绝";
  if (a.approved_sku_ids?.length) {
    if (total > 0 && a.approved_sku_ids.length >= total) return `全部批准（${total} 个 SKU）`;
    return `部分批准：${a.approved_sku_ids.join("、")}`;
  }
  if (a.status === "APPROVED") return total > 0 ? `全部批准（${total} 个 SKU）` : "全部批准";
  if (a.action === "replenishment") return total > 0 ? `待审批：${total} 个 SKU` : "待审批";
  return "—";
}

export function gateStatusDisplay(status?: string | null): StatusMeta {
  switch (status) {
    case "PENDING": return { label: "待审批", color: "orange" };
    case "APPROVED": return { label: "已批准", color: "green" };
    case "REJECTED": return { label: "已拒绝", color: "red" };
    case "EXPIRED": return { label: "已过期", color: "default" };
    default: return { label: status || "—", color: "default" };
  }
}

export function changeStatusDisplay(status?: string | null): StatusMeta {
  switch (status) {
    case "PENDING_GATE": return { label: "待审批", color: "orange" };
    case "APPROVED": return { label: "待执行", color: "green" };
    case "APPLIED": return { label: "已执行", color: "green" };
    case "REJECTED": return { label: "已拒绝", color: "red" };
    case "EXPIRED": return { label: "已过期", color: "default" };
    case "UNKNOWN": return { label: "结果待确认", color: "orange" };
    case "FAILED": return { label: "执行失败", color: "red" };
    default: return { label: status || "—", color: "default" };
  }
}

export function executionStateDisplay(state?: string | null): StatusMeta {
  switch (state) {
    case "SUCCEEDED": return { label: "执行成功", color: "green" };
    case "UNKNOWN": return { label: "结果待确认", color: "orange" };
    case "FAILED": return { label: "执行失败", color: "red" };
    case "EXECUTING": return { label: "执行中", color: "processing" };
    case "PENDING": return { label: "待执行", color: "default" };
    default: return { label: state || "未执行", color: "default" };
  }
}

export function verifyStateDisplay(state?: string | null): StatusMeta {
  if (!state) return { label: "未核对", color: "default" };
  if (["OK", "MATCH", "VERIFIED", "PASS"].includes(state)) return { label: "核对通过", color: "green" };
  if (["MISMATCH", "FAILED", "FAIL", "VERIFY_MISMATCH"].includes(state)) return { label: "核对不一致", color: "red" };
  if (state === "PENDING") return { label: "待核对", color: "gold" };
  return { label: state, color: "gold" };
}

export function receiptStateDisplay(state?: string | null): StatusMeta {
  switch (state) {
    case "SUCCEEDED": return { label: "执行成功", color: "green" };
    case "UNKNOWN": return { label: "结果待确认", color: "orange" };
    case "FAILED": return { label: "执行失败", color: "red" };
    case "EXECUTING": return { label: "执行中", color: "processing" };
    case "PENDING": return { label: "待执行", color: "default" };
    default: return { label: state || "—", color: "default" };
  }
}

export function transportLabel(value?: string | null): string {
  if (!value) return "—";
  return TRANSPORT_LABELS[value] ?? value;
}

export function riskDisplay(tier?: string | null): StatusMeta {
  if (tier === "HIGH") return { label: `${tier} · 高风险`, color: "red" };
  if (tier === "R3") return { label: `${tier} · 高风险`, color: "red" };
  return { label: tier || "—", color: "blue" };
}

const IDENTIFIER_LABELS: Record<string, string> = {
  purchase_orders: "采购单",
  shipping_orders: "头程运输单",
  refund_no: "退款单号",
  change_no: "改址单号",
  ticket_no: "内部工单号",
};

export function receiptRawIdentifiers(receipt: unknown): Array<{ label: string; value: string }> {
  if (!receipt || typeof receipt !== "object") return [];
  const raw = receipt as Record<string, unknown>;
  const ids: Record<string, unknown> = {};
  if (Array.isArray(raw.purchase_orders)) {
    ids.purchase_orders = raw.purchase_orders
      .filter((x): x is Record<string, unknown> => Boolean(x) && typeof x === "object")
      .map((x) => x.po_no).filter(Boolean);
  }
  if (Array.isArray(raw.shipping_orders)) {
    ids.shipping_orders = raw.shipping_orders
      .filter((x): x is Record<string, unknown> => Boolean(x) && typeof x === "object")
      .map((x) => x.shipping_no).filter(Boolean);
  }
  for (const key of ["refund_no", "change_no", "ticket_no"]) {
    if (raw[key]) ids[key] = raw[key];
  }
  return identifierEntries(ids);
}

export function identifierEntries(identifiers: unknown): Array<{ label: string; value: string }> {
  if (!identifiers || typeof identifiers !== "object") return [];
  const out: Array<{ label: string; value: string }> = [];
  for (const [key, raw] of Object.entries(identifiers as Record<string, unknown>)) {
    const label = IDENTIFIER_LABELS[key] ?? key;
    if (Array.isArray(raw)) {
      const values = raw.filter((x) => x !== null && x !== undefined && x !== "").map(String);
      if (values.length) out.push({ label, value: values.join("、") });
    } else if (raw !== null && raw !== undefined && raw !== "") {
      out.push({ label, value: String(raw) });
    }
  }
  return out;
}

export interface VerifySummary {
  total: number;
  passed: number;
  ok: boolean;
  items: Array<{ ok: boolean; code: string; name: string }>;
}

export function summarizeVerify(verify: unknown): VerifySummary | null {
  if (!verify || typeof verify !== "object") return null;
  const checks = (verify as Record<string, unknown>).checks;
  if (!Array.isArray(checks)) return null;
  const items = checks.filter((c): c is Record<string, unknown> => Boolean(c) && typeof c === "object").map((c, idx) => ({
    ok: Boolean(c.ok),
    code: String(c.code ?? `#${idx + 1}`),
    name: String(c.name ?? "核对项"),
  }));
  const passed = items.filter((x) => x.ok).length;
  return { total: items.length, passed, ok: items.length > 0 && passed === items.length, items };
}

export function receiptBusinessSummary(r: WorkbenchReceipt): string {
  const state = receiptStateDisplay(r.state).label;
  const verify = verifyStateDisplay(r.verify_state).label;
  return `${actionLabel(r.action, r.action_label)} · ${state} · ${verify}`;
}

export function verificationBusinessSummary(v: WorkbenchVerification): string {
  const summary = summarizeVerify(v.verify);
  const state = verifyStateDisplay(v.verify_state).label;
  if (!summary) return state;
  return `${state}（${summary.passed}/${summary.total} 项通过）`;
}
