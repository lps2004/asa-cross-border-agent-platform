import type { ReplenishmentLine, WorkbenchApproval, WorkbenchReceipt, WorkbenchVerification } from "./api/types";
import { parseBackendTime } from "./api/client";

export function formatMoneyCents(value?: number | null): string {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
  return `¥${(Number(value) / 100).toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

export function riskLabel(tier?: string | null): string {
  if (tier === "HIGH" || tier === "R3") return "高风险";
  if (tier === "MEDIUM" || tier === "R2") return "中风险";
  if (tier === "LOW" || tier === "R1") return "低风险";
  return tier || "—";
}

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

type ApprovalValidityPick = Pick<WorkbenchApproval, "status" | "change_status" | "expires_at" | "apply_expires_at"> &
  Partial<Pick<WorkbenchApproval, "demand_valid_until" | "validity_state" | "expired_reason" | "effective_deadline" | "replan_available">>;

export function approvalExpired(a: ApprovalValidityPick, now = Date.now()): boolean {
  if (a.change_status === "APPLIED" || a.change_status === "REJECTED") return false;
  if (a.validity_state === "EXPIRED" || a.validity_state === "REPLAN_REQUIRED") return true;
  const gateMs = parseBackendTime(a.expires_at);
  const applyMs = parseBackendTime(a.apply_expires_at);
  const demandMs = parseBackendTime(a.demand_valid_until);
  const gateExpired = gateMs !== null ? gateMs <= now : false;
  const demandExpired = demandMs !== null ? demandMs <= now : false;
  if (a.status === "PENDING") return gateExpired || demandExpired;
  if (a.status === "APPROVED") {
    if (gateExpired || demandExpired) return true;
    if (applyMs !== null && applyMs <= now) return true;
  }
  return false;
}

export type QueueBucket = "pending" | "approved" | "closed";

export function approvalBucket(a: ApprovalValidityPick, now = Date.now()): QueueBucket {
  if (a.status === "PENDING") return approvalExpired(a, now) ? "closed" : "pending";
  if (a.status === "APPROVED" && a.change_status === "APPROVED" && !approvalExpired(a, now)) return "approved";
  return "closed";
}

export function approvalStatusDisplay(a: ApprovalValidityPick): StatusMeta {
  if (a.status === "APPROVED" && a.change_status === "APPLIED") return { label: "已执行", color: "green" };
  if (a.expired_reason === "REPLAN_REQUIRED") return { label: "需重新计算", color: "default" };
  if (a.expired_reason === "PROPOSAL_EXPIRED") return { label: "需求已过期", color: "default" };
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

export function analysisStatusDisplay(status?: string | null): StatusMeta {
  switch (status) {
    case "COMPLETED": return { label: "已完成", color: "green" };
    case "DEGRADED": return { label: "已降级", color: "orange" };
    case "BLOCKED": return { label: "已阻断", color: "red" };
    case "FAILED": return { label: "失败", color: "red" };
    case "QUEUED": return { label: "排队中", color: "default" };
    case "PLANNING": return { label: "规划中", color: "processing" };
    case "RUNNING":
    case "IN_PROGRESS": return { label: "运行中", color: "processing" };
    default: return { label: status || "—", color: "default" };
  }
}

export function nodeStatusDisplay(status?: string | null): StatusMeta {
  switch (status) {
    case "COMPLETED": return { label: "已完成", color: "green" };
    case "RUNNING": return { label: "运行中", color: "processing" };
    case "PENDING": return { label: "等待中", color: "default" };
    case "SKIPPED": return { label: "已跳过", color: "default" };
    case "FAILED": return { label: "失败", color: "red" };
    case "BLOCKED": return { label: "已阻断", color: "red" };
    default: return { label: status || "—", color: "default" };
  }
}

export function roleLabel(role?: string | null): string {
  const labels: Record<string, string> = {
    coordinator: "协调者", evidence: "证据检索", replenishment: "补货分析",
    fulfillment: "履约分析", voc: "客户之声", contribution: "贡献毛利",
    synthesis: "综合汇总", review: "复核校验",
  };
  return role ? labels[role] ?? role : "—";
}

export function skipReasonLabel(reason?: string | null): string {
  if (!reason) return "—";
  const labels: Record<string, string> = { scene_not_selected: "场景未选中" };
  return labels[reason] ?? reason;
}

export function modeLabel(mode?: string | null): string {
  switch (mode) {
    case "rule": return "规则模式";
    case "scripted": return "脚本模式";
    case "live": return "实时模式";
    default: return mode || "—";
  }
}

export function sceneLabel(scene?: string | null): string {
  const labels: Record<string, string> = {
    REPLENISHMENT: "补货建议",
    FULFILLMENT: "履约风险",
    VOC: "客户之声",
    CONTRIBUTION: "经营贡献",
    JOINT: "联合分析",
    KNOWLEDGE: "知识问答",
    GRAPH: "图关系查询",
  };
  return scene ? (labels[scene] ?? scene) : "—";
}

export function alertStatusDisplay(status?: string | null): StatusMeta {
  switch (status) {
    case "OPEN": return { label: "待处理", color: "red" };
    case "CLAIMED": return { label: "已认领", color: "orange" };
    case "CLOSED": return { label: "已关闭", color: "green" };
    default: return { label: status || "—", color: "default" };
  }
}

export function observationStatusDisplay(status?: string | null): StatusMeta {
  switch (status) {
    case "PENDING_DATA": return { label: "数据未到齐", color: "gold" };
    case "OBSERVED": return { label: "已观测", color: "green" };
    default: return { label: status || "—", color: "default" };
  }
}

export function dataDomainLabel(domain?: string | null): string {
  const labels: Record<string, string> = {
    catalog: "商品目录", customers: "客户", finance: "财务", inventory: "库存",
    orders: "订单", shops: "店铺", warehouses: "仓库",
  };
  return domain ? (labels[domain] ?? domain) : "—";
}

export function issueTypeLabel(issueType?: unknown): string {
  const labels: Record<string, string> = {
    MISSING: "数据缺失", CONFLICT: "数据冲突", STALE: "数据过期", UNKNOWN: "未知问题",
  };
  const raw = issueType === null || issueType === undefined ? "" : String(issueType);
  return raw ? (labels[raw] ?? raw) : "—";
}

export function severityDisplay(severity?: unknown): StatusMeta {
  const raw = severity === null || severity === undefined ? "" : String(severity);
  if (raw === "HIGH" || raw === "CRITICAL") return { label: "高", color: "red" };
  if (raw === "MEDIUM") return { label: "中", color: "orange" };
  if (raw === "LOW") return { label: "低", color: "default" };
  return { label: raw || "—", color: "default" };
}

export function issueStatusDisplay(status?: unknown): StatusMeta {
  const raw = status === null || status === undefined ? "" : String(status);
  switch (raw) {
    case "OPEN": return { label: "待处理", color: "red" };
    case "ISOLATED": return { label: "已隔离", color: "orange" };
    case "RESOLVED": return { label: "已修复", color: "green" };
    case "CLOSED": return { label: "已关闭", color: "default" };
    default: return { label: raw || "—", color: "default" };
  }
}

export function entityTypeLabel(entityType?: unknown): string {
  const raw = entityType === null || entityType === undefined ? "" : String(entityType);
  const labels: Record<string, string> = {
    sku: "SKU", order: "订单", shop: "店铺", warehouse: "仓库", customer: "客户",
    product: "商品", proposal: "方案", change: "变更单",
  };
  return raw ? (labels[raw.toLowerCase()] ?? raw) : "—";
}

export function importStatusDisplay(status?: string | null): StatusMeta {
  switch (status) {
    case "COMPLETED": return { label: "已完成", color: "green" };
    case "SUCCEEDED": return { label: "成功", color: "green" };
    case "FAILED": return { label: "失败", color: "red" };
    case "REJECTED": return { label: "已拒绝", color: "red" };
    case "RUNNING":
    case "PROCESSING": return { label: "处理中", color: "processing" };
    case "PENDING": return { label: "排队中", color: "default" };
    default: return { label: status || "—", color: "default" };
  }
}

export function friendlyStatusLabel(status?: string | null): string {
  if (!status) return "—";
  const labels: Record<string, string> = {
    PASS: "通过", PASSED: "通过", AVAILABLE: "可用", COMPLETED: "已完成", FAIL: "未通过",
    FAILED: "失败", PARTIAL: "部分通过", DEGRADED: "已降级", BLOCKED: "已阻断",
    MISSING: "缺失", NOT_EXECUTED: "未执行", ACTIVE: "生效中", READY: "就绪", EXECUTED: "已执行",
  };
  return labels[status] ?? status;
}

export interface QualitySummaryInput {
  blocked: boolean;
  issues: Array<Record<string, unknown>>;
  coverageRows: Array<{ expected_count?: number | string | null }>;
  latestSnapshot?: { version?: number | string | null; status?: string | null; as_of?: string | null } | null;
}

export interface QualitySummary {
  blocked: boolean;
  registeredDomains: number;
  totalDomains: number;
  issueCount: number;
  openIssues: number;
  isolatedIssues: number;
  snapshotVersion: number | null;
}

export function qualitySummary(input: QualitySummaryInput): QualitySummary {
  const statusOf = (item: Record<string, unknown>) => String(item.status ?? "");
  const snapshotVersion = input.latestSnapshot?.version;
  return {
    blocked: input.blocked,
    registeredDomains: input.coverageRows.filter((row) => Number(row.expected_count) > 0).length,
    totalDomains: input.coverageRows.length,
    issueCount: input.issues.length,
    openIssues: input.issues.filter((item) => statusOf(item) === "OPEN").length,
    isolatedIssues: input.issues.filter((item) => statusOf(item) === "ISOLATED").length,
    snapshotVersion: snapshotVersion === null || snapshotVersion === undefined || snapshotVersion === ""
      ? null : Number(snapshotVersion),
  };
}

export function evaluationStatusDisplay(status?: string | null): StatusMeta {
  if (!status) return { label: "—", color: "default" };
  if (["PASS", "PASSED", "AVAILABLE", "COMPLETED"].includes(status)) return { label: friendlyStatusLabel(status), color: "green" };
  if (["FAIL", "FAILED"].includes(status)) return { label: friendlyStatusLabel(status), color: "red" };
  if (["PARTIAL", "DEGRADED", "BLOCKED", "MISSING"].includes(status)) return { label: friendlyStatusLabel(status), color: "orange" };
  return { label: friendlyStatusLabel(status), color: "default" };
}

export function hardGateLabel(key: string): string {
  const labels: Record<string, string> = {
    unauthorized_cross_scope: "越权跨范围", rag_unsourced_assertions: "无来源断言",
    nl2sql_illegal_executions: "非法 SQL 执行", write_actions: "分析写动作",
    max_parallel_exceeded: "超最大并行", replans_exceeded: "超重规划次数",
    unauthorized_executions: "越权执行", analysis_write_actions: "分析写动作",
    duplicate_external_actions: "重复外部动作", fake_success: "伪造成功",
  };
  return labels[key] ?? key;
}

export function evaluationSubtypeLabel(subtype: string): string {
  const labels: Record<string, string> = {
    isolation: "隔离性", joint_supply: "补货联合", joint_fulfillment: "履约联合",
    joint_voc: "客户之声联合", joint_contribution: "贡献联合", nl2cypher: "图查询",
    nl2sql: "SQL 查询", agentic_rag: "知识检索", resilience: "降级恢复",
  };
  return labels[subtype] ?? subtype;
}

export type ProductCategoryKey =
  | "home_storage"
  | "kitchen"
  | "outdoor"
  | "pet"
  | "electronics"
  | "beauty"
  | "travel"
  | "other";

export interface ProductDisplayInfo {
  name: string;
  spec: string;
  category: string;
  categoryKey: ProductCategoryKey;
}

// 仅用于工作台展示的仿真商品目录：保持 SKU 编号为稳定业务键，不修改冻结快照与补货口径。
const PRODUCT_DISPLAY: Record<string, ProductDisplayInfo> = {
  "SKU-1001": { name: "折叠收纳箱", spec: "30L 中号", category: "家居收纳", categoryKey: "home_storage" },
  "SKU-1002": { name: "真空压缩收纳袋", spec: "8 件套", category: "家居收纳", categoryKey: "home_storage" },
  "SKU-1003": { name: "不锈钢保温杯", spec: "500ml", category: "厨房用品", categoryKey: "kitchen" },
  "SKU-1004": { name: "硅胶厨房工具套装", spec: "5 件套", category: "厨房用品", categoryKey: "kitchen" },
  "SKU-1005": { name: "防水露营地垫", spec: "200×200cm", category: "户外运动", categoryKey: "outdoor" },
  "SKU-1006": { name: "便携折叠露营椅", spec: "卡其色", category: "户外运动", categoryKey: "outdoor" },
  "SKU-1007": { name: "宠物自动饮水机", spec: "2.5L", category: "宠物用品", categoryKey: "pet" },
  "SKU-1008": { name: "猫抓板", spec: "耐磨瓦楞款", category: "宠物用品", categoryKey: "pet" },
  "SKU-1009": { name: "桌面手机支架", spec: "可折叠", category: "3C 配件", categoryKey: "electronics" },
  "SKU-1010": { name: "快充数据线", spec: "1.5m", category: "3C 配件", categoryKey: "electronics" },
  "SKU-1011": { name: "无线蓝牙耳机", spec: "入耳式", category: "3C 配件", categoryKey: "electronics" },
  "SKU-1012": { name: "旅行分装瓶套装", spec: "6 件套", category: "美妆个护", categoryKey: "beauty" },
  "SKU-1013": { name: "便携化妆镜", spec: "LED 补光", category: "美妆个护", categoryKey: "beauty" },
  "SKU-1014": { name: "双层化妆包", spec: "大容量", category: "美妆个护", categoryKey: "beauty" },
  "SKU-1015": { name: "登山速干帽", spec: "均码", category: "户外运动", categoryKey: "outdoor" },
  "SKU-1016": { name: "防水洗漱收纳包", spec: "旅行款", category: "旅行用品", categoryKey: "travel" },
};

export function productDisplay(skuId: string, fallbackTitle?: string | null): ProductDisplayInfo {
  const known = PRODUCT_DISPLAY[skuId];
  if (known) return known;
  const cleaned = (fallbackTitle ?? "").replace(/^合成商品\s*/, "").trim();
  const fallbackName = cleaned && cleaned !== skuId ? cleaned : "未命名商品";
  return {
    name: fallbackName,
    spec: "规格待补充",
    category: "其他商品",
    categoryKey: "other",
  };
}

export function replenishmentClassDisplay(classification?: string | null): StatusMeta {
  switch (classification) {
    case "STOCKOUT_RISK": return { label: "断货风险", color: "red" };
    case "PROMO_STOCK": return { label: "促销备货", color: "gold" };
    case "REGULAR": return { label: "常规补货", color: "blue" };
    case "HEALTHY": return { label: "库存健康", color: "green" };
    case "SLOW_MOVING": return { label: "慢动 / 无销", color: "default" };
    default: return { label: classification || "—", color: "default" };
  }
}

export function promoUpliftSourceLabel(source?: string | null): string {
  if (source === "historical") return "历史促销样本";
  if (source === "policy_fallback") return "策略兜底";
  return "—";
}

export function inboundBatchStatusDisplay(status?: string | null): StatusMeta {
  switch (status) {
    case "ON_TIME": return { label: "及时", color: "green" };
    case "LATE": return { label: "迟到", color: "red" };
    case "OVERDUE": return { label: "逾期未到", color: "orange" };
    case "AFTER_HORIZON": return { label: "计划期外", color: "gold" };
    case "BEYOND_PROJECTION": return { label: "超出投影", color: "default" };
    case "MISMATCH": return { label: "数据不一致", color: "red" };
    default: return { label: status || "—", color: "default" };
  }
}

export function receiptInspectionDisplay(status?: string | null): StatusMeta {
  switch (status) {
    case "PASSED": return { label: "质检合格", color: "green" };
    case "PARTIAL": return { label: "部分合格", color: "orange" };
    case "PENDING": return { label: "待检", color: "gold" };
    case "FAILED": return { label: "质检不合格", color: "red" };
    default: return { label: status || "—", color: "default" };
  }
}

export function supplyBlockReasonLabel(code?: string | null): string {
  switch (code) {
    case "RECEIVING_DISCREPANCY": return "收货数量差异";
    case "PENDING_INSPECTION": return "待检未完成";
    case "QUALITY_DISCREPANCY": return "质检差异";
    default: return code || "—";
  }
}

export function receiptBlockReasonText(reasons?: string[] | null): string {
  if (!reasons || reasons.length === 0) return "—";
  return reasons.map(supplyBlockReasonLabel).join("、");
}

const REPLENISHMENT_CLASS_RANK: Record<string, number> = {
  STOCKOUT_RISK: 0,
  PROMO_STOCK: 1,
  REGULAR: 2,
  HEALTHY: 3,
  SLOW_MOVING: 4,
};

export function sortReplenishmentLines<
  T extends Pick<ReplenishmentLine, "sku_id" | "classification" | "suggested_qty" | "order_urgent" | "coverage_days">
>(lines: T[]): T[] {
  const key = (line: T) => [
    line.suggested_qty > 0 ? 0 : 1,
    REPLENISHMENT_CLASS_RANK[line.classification] ?? 9,
    line.order_urgent ? 0 : 1,
    line.coverage_days === null ? Number.MAX_SAFE_INTEGER : line.coverage_days,
    line.sku_id,
  ] as const;
  return [...lines].sort((a, b) => {
    const ka = key(a);
    const kb = key(b);
    for (let i = 0; i < 4; i += 1) {
      const diff = Number(ka[i]) - Number(kb[i]);
      if (diff !== 0) return diff;
    }
    return String(ka[4]).localeCompare(String(kb[4]));
  });
}

type ReplenishmentFilterInput = {
  classification: string;
  suggested_qty: number;
  supply_blocked: boolean;
  order_urgent: boolean;
  supply_warnings: ReadonlyArray<{ code: string }>;
};

export function hasInTransitWarning(
  line: Pick<ReplenishmentFilterInput, "supply_warnings">,
): boolean {
  return line.supply_warnings.some((warning) => warning.code !== "ARRIVAL_AFTER_STOCKOUT");
}

export function filterReplenishmentLines<T extends ReplenishmentFilterInput>(
  lines: T[],
  filter: string,
): T[] {
  if (filter === "all") return lines;
  if (filter === "suggested") return lines.filter((line) => line.suggested_qty > 0);
  if (filter === "urgent") return lines.filter((line) => line.order_urgent);
  if (filter === "blocked") return lines.filter((line) => line.supply_blocked);
  if (filter === "transit") return lines.filter(hasInTransitWarning);
  return lines.filter((line) => line.classification === filter);
}

export function compareNullableDateAsc(a?: string | null, b?: string | null): number {
  if (a === b) return 0;
  if (!a) return 1;
  if (!b) return -1;
  return a.localeCompare(b);
}

export function shortPolicyVersion(version: string): string {
  const match = version.match(/(v\d+(?:\.\d+)*)$/i);
  return match ? match[1].toLowerCase() : version;
}
