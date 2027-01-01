import type {
  CompetitorPriceComparison, CompetitorReviewComparison, CompetitorSellingPointComparison, ExecutionPreview,
  ProcurementSummary, ReplenishmentLine, RunEvent, SelectionCandidate, WorkbenchApproval, WorkbenchReceipt,
  WorkbenchVerification,
} from "./api/types";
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

export function roleLabel(role?: string | null, scene?: string | null): string {
  if (role === "replenishment" && scene === "COMPETITOR_DIFF") return "竞品分析";
  if (role === "replenishment" && scene === "PRODUCT_SELECTION") return "选品分析";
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
    case "live": return "模型模式（NVIDIA）";
    default: return mode || "—";
  }
}

export interface InterpretationModeMeta {
  mode: "rule" | "live" | "degraded";
  label: string;
  color: string;
  note: string;
}

export function interpretationModeDisplay(taskStatus?: string | null, interpretation?: unknown): InterpretationModeMeta {
  const hasLive = Boolean(
    interpretation
    && typeof interpretation === "object"
    && !Array.isArray(interpretation)
    && (interpretation as { model?: { mode?: unknown } }).model?.mode === "live",
  );
  if (taskStatus === "DEGRADED") {
    return {
      mode: "degraded",
      label: "模型解读已降级",
      color: "orange",
      note: "模型调用或结构化校验未通过，以下仅保留可核验的规则结果。",
    };
  }
  if (hasLive) {
    return {
      mode: "live",
      label: "模型模式解读",
      color: "blue",
      note: "由 NVIDIA NIM 模型基于规则结果与证据生成，并经过 A08 审校与结构校验。",
    };
  }
  return {
    mode: "rule",
    label: "规则模式解读",
    color: "default",
    note: "未调用大模型，按固定业务规则生成摘要，结果可复现。",
  };
}

export function degradedReasonLabel(reason?: string | null): string {
  switch (reason) {
    case "MODEL_TIMEOUT": return "模型响应超时，已自动使用规则结果";
    case "MODEL_UNAVAILABLE": return "模型服务暂时不可用，已自动使用规则结果";
    case "MODEL_OUTPUT_INVALID": return "模型输出格式或内容不符合要求，已自动使用规则结果";
    case "INTERPRETATION_UNGROUNDED": return "模型解读未通过证据与边界校验，已自动使用规则结果";
    case "MODEL_DECISION_MISMATCH": return "模型解读与规则结论不一致，已自动使用规则结果";
    case "MODEL_AUTH_FAILED": return "模型凭据未通过校验，已自动使用规则结果";
    case "MODEL_RATE_LIMITED": return "模型调用触发限流，已自动使用规则结果";
    case "ROUTE_LOW_CONFIDENCE": return "问题场景识别置信度不足，已回退到关键词路由";
    case "ROUTE_INVALID": return "模型路由结果不合法，已回退到关键词路由";
    default: return reason ? "模型能力降级，已保留可核验的规则结论" : "已保留可核验的规则结论";
  }
}

export function executionPreviewStatusDisplay(
  preview: Pick<ExecutionPreview, "execution_ready" | "blocking_reasons">,
): StatusMeta {
  if (preview.execution_ready) return { label: "可执行", color: "green" };
  const codes = new Set((preview.blocking_reasons ?? []).map((item) => item.code));
  if (codes.has("REPLAN_REQUIRED") || codes.has("SNAPSHOT_CHANGED")) return { label: "需重新计算", color: "orange" };
  if (codes.has("GATE_NOT_APPROVED")) return { label: "待人工审批", color: "orange" };
  if (codes.has("PROPOSAL_EXPIRED") || codes.has("GATE_EXPIRED") || codes.has("APPROVAL_APPLY_EXPIRED")) {
    return { label: "已过期", color: "gold" };
  }
  return { label: "暂不可执行", color: "red" };
}

export function previewValidityDisplay(state?: string | null): StatusMeta {
  switch (state) {
    case "VALID": return { label: "有效", color: "green" };
    case "EXPIRED": return { label: "已过期", color: "gold" };
    case "REPLAN_REQUIRED": return { label: "需重新计算", color: "orange" };
    default: return { label: state || "—", color: "default" };
  }
}

export function previewScopeBasisLabel(basis?: string | null): string {
  switch (basis) {
    case "GATE_DECISION": return "按审批决策批准范围";
    case "REQUESTED_ALL": return "按申请全部明细（待审批）";
    default: return basis || "—";
  }
}

export function previewRemainingText(seconds?: number | null): string {
  if (seconds === null || seconds === undefined) return "未设置截止时间";
  if (seconds <= 0) return "已过期";
  if (seconds < 60) return "剩余不足 1 分钟";
  const minutes = Math.floor(seconds / 60);
  const rest = seconds % 60;
  return rest > 0 ? `剩余 ${minutes} 分 ${rest} 秒` : `剩余 ${minutes} 分钟`;
}

export function previewBudgetLabel(budget?: Pick<NonNullable<ExecutionPreview["budget"]>, "budget_cents" | "budget_ok"> | null): StatusMeta {
  if (!budget || budget.budget_cents === null || budget.budget_cents === undefined) {
    return { label: "预算口径不可用", color: "default" };
  }
  return budget.budget_ok ? { label: "预算内", color: "green" } : { label: "超预算", color: "red" };
}

export function previewSupplierRiskDisplay(status?: string | null): StatusMeta {
  switch (status) {
    case "SCORED": return { label: "已评分", color: "green" };
    case "INSUFFICIENT_SAMPLE": return { label: "样本不足 · 不评分", color: "gold" };
    case "INSUFFICIENT_TIMING": return { label: "缺少时间戳 · 不评分", color: "gold" };
    case "NOT_FOUND": return { label: "无评分卡 · 不评分", color: "default" };
    default: return { label: status || "暂无评分", color: "default" };
  }
}

export function previewPlanChangeLabel(change?: string | null): StatusMeta {
  switch (change) {
    case "UNCHANGED": return { label: "无变化", color: "default" };
    case "CHANGED": return { label: "有变化", color: "orange" };
    case "ADDED": return { label: "新增", color: "blue" };
    case "REMOVED": return { label: "移除", color: "red" };
    default: return { label: change || "—", color: "default" };
  }
}

export function sceneLabel(scene?: string | null): string {
  const labels: Record<string, string> = {
    REPLENISHMENT: "补货建议",
    REPLENISHMENT_PLAN: "补货规划",
    FULFILLMENT: "履约风险",
    VOC: "客户之声",
    CONTRIBUTION: "经营贡献",
    COMPETITOR_DIFF: "竞品差异",
    PRODUCT_SELECTION: "选品评估",
    JOINT: "联合分析",
    KNOWLEDGE: "知识问答",
    GRAPH: "图关系查询",
  };
  return scene ? (labels[scene] ?? scene) : "—";
}

export interface SceneExample {
  question: string;
  knowledgeQuery?: string;
}

export interface SceneGuide {
  summary: string;
  placeholder: string;
  tip: string;
  examples: SceneExample[];
}

const SCENE_GUIDES: Record<string, SceneGuide> = {
  REPLENISHMENT: {
    summary: "回答当前仓库哪些 SKU 需要补货、建议数量、运输方式和预计成本，并说明预算是否足够。",
    placeholder: "例如：WH-US-01 本周哪些 SKU 需要补货？请说明建议数量和预计成本。",
    tip: "建议写清：仓库 + 时间范围（如本周）+ 想看的指标（补货量 / 预算 / 运输 / 在途）。",
    examples: [
      { question: "{warehouse} 本周哪些 SKU 需要补货？请说明建议数量、运输方式和预计成本。" },
      { question: "{warehouse} 当前补货计划的总成本是多少？是否在预算内？" },
    ],
  },
  REPLENISHMENT_PLAN: {
    summary: "只读生成补货规划报告：严格采用 SP-2027-04-v5 工作台正建议，并叠加供应商履约风险、阻断 SKU 与预算结论；不改写补货数量，不冻结、不审批、不执行。",
    placeholder: "例如：WH-US-01 的补货规划是什么？请说明 v5 基准建议、预算结论和供应商履约风险。",
    tip: "建议写清：仓库 + 补货规划 + 想看的风险（预算 / 供应商履约 / 阻断 SKU）；该场景只读，提交后不会生成采购单或变更申请。",
    examples: [
      { question: "{warehouse} 的补货规划是什么？请结合 v5 基准建议和供应商履约风险说明。" },
      { question: "{warehouse} 的补货规划是否需要关注阻断 SKU、预算或供应商异常？" },
    ],
  },
  FULFILLMENT: {
    summary: "回答当前仓库有哪些订单超过承诺时效仍未出库，以及履约风险订单数量。",
    placeholder: "例如：WH-US-01 当前有哪些超过承诺时效仍未出库的风险订单？",
    tip: "建议写清：仓库 + 履约风险 / 承诺时效 / 未出库，系统会按当前快照评估。",
    examples: [
      { question: "{warehouse} 当前有哪些超过承诺时效仍未出库的风险订单？" },
      { question: "{warehouse} 本周履约风险订单有多少单？" },
    ],
  },
  VOC: {
    summary: "回答当前的客户投诉率、投诉订单数和签收订单数；投诉按订单去重，内部工单不计入。",
    placeholder: "例如：WH-US-01 当前客户投诉率是多少？涉及多少投诉订单？",
    tip: "建议围绕：投诉率 / 客诉 / 投诉订单 / 签收订单 提问；不要把它当成开放式评论摘要。",
    examples: [
      { question: "{warehouse} 当前客户投诉率是多少？投诉订单和签收订单各多少？" },
      { question: "{warehouse} 最近的客诉情况怎么样？内部工单是否计入投诉？" },
    ],
  },
  CONTRIBUTION: {
    summary: "回答当前经营贡献、退款后贡献和费用影响，所有金额按 Decimal 口径计算。",
    placeholder: "例如：WH-US-01 当前经营贡献是多少？退款后贡献有何变化？",
    tip: "建议写清：仓库 + 想看的指标（贡献毛利 / 退款后贡献 / 广告费）。",
    examples: [
      { question: "{warehouse} 当前经营贡献和退款后贡献是多少？" },
      { question: "{warehouse} 广告费和退款对经营贡献有什么影响？" },
    ],
  },
  PRODUCT_SELECTION: {
    summary: "基于仓库内合成演示市场快照，按固定权重评估候选商品的推荐档位、估算毛利率与数据缺口；只输出评估建议，不改价、不上架、不下架、不补货、不审批、不执行。",
    placeholder: "例如：WH-US-01 的选品评估结果是什么？请按候选档位说明值得优先考虑的商品和数据缺口。",
    tip: "建议写清：仓库 + 选品评估 / 新品机会 / 卖什么；结果是演示快照上的规则排序，缺少数据的维度不会补造分数，只建议不改商品。",
    examples: [
      { question: "{warehouse} 的选品评估结果是什么？请按候选档位说明值得优先考虑的商品和数据缺口。" },
      { question: "{warehouse} 有哪些新品机会？请说明演示市场快照口径、候选推荐和依据限制。" },
    ],
  },
  COMPETITOR_DIFF: {
    summary: "基于仓库内合成演示市场快照与自有卖点档案，对比已确认同款竞品的价格、评论与卖点差异，并给出需要人工确认的调整建议；低置信度匹配暂缓计入对比，不自动改价、上架、下架、补货、审批或执行。",
    placeholder: "例如：WH-US-01 的竞品差异和调整建议是什么？请按 SKU 说明价格定位、卖点差异和待人工确认事项。",
    tip: "建议写清：仓库 + 竞品差异 / 竞品对比 / 调整建议；数据来自演示快照（非真实抓取），低置信度匹配不会进入结论，全部建议只读且需要人工确认。",
    examples: [
      { question: "{warehouse} 的竞品差异和调整建议是什么？请按 SKU 说明价格定位、卖点差异和待人工确认事项。" },
      { question: "{warehouse} 的竞品对比结果如何？请说明哪些竞品数据置信度不足，以及建议人工确认的调整动作。" },
    ],
  },
  JOINT: {
    summary: "把补货、履约、客户之声和经营贡献四个领域联合起来，给出综合摘要与优先建议。",
    placeholder: "例如：请联合分析 WH-US-01 的补货、履约、客户之声和经营贡献，并给出优先建议。",
    tip: "适合问需要跨领域判断的问题；如果只关心单个指标，选对应场景会更聚焦。",
    examples: [
      { question: "请联合分析 {warehouse} 的补货、履约、客户之声和经营贡献，并给出优先建议。" },
      { question: "{warehouse} 当前最需要优先处理的经营问题是什么？请综合补货、履约、客诉和利润说明。" },
    ],
  },
  KNOWLEDGE: {
    summary: "只基于已授权知识库回答补货策略、安全库存、退货政策等制度与 SOP，并列出引用；知识库没有答案时会明确失败，不会编造。",
    placeholder: "例如：退货政策有哪些要求？",
    tip: "问题尽量写出具体主题（如退货政策 / 安全库存 / 预算上限）；检索词留空时会默认使用问题本身。",
    examples: [
      { question: "退货政策有哪些要求？", knowledgeQuery: "退货政策" },
      { question: "补货策略中安全库存和预算上限是怎么规定的？", knowledgeQuery: "补货策略 安全库存 预算" },
    ],
  },
  GRAPH: {
    summary: "在固定快照图上查询白名单实体之间的关系，只读、最多 3 跳；问题里必须带实体编号。",
    placeholder: "例如：SKU-1001 关联哪些供应商？",
    tip: "必须包含 SKU-1001、SUP-01、WH-US-01、PO-… 或 SO-… 中的一个编号；一次只问一类关系，例如供应商、仓库、采购单或订单。",
    examples: [
      { question: "查询 SKU-1001 到供应商的关系路径" },
      { question: "查询 SKU-1001 关联的订单关系路径" },
      { question: "查询供应商 SUP-01 供应的 SKU 关系" },
    ],
  },
};

export function analysisSceneGuide(scene?: string | null): SceneGuide {
  return SCENE_GUIDES[scene ?? ""] ?? SCENE_GUIDES.REPLENISHMENT;
}

export function renderSceneExample(example: SceneExample, warehouseId?: string | null): SceneExample {
  const warehouse = warehouseId?.trim() || "WH-US-01";
  return {
    question: example.question.split("{warehouse}").join(warehouse),
    ...(example.knowledgeQuery ? { knowledgeQuery: example.knowledgeQuery } : {}),
  };
}

export interface AnalysisQuestionFeedback {
  code: "MISSING_ENTITY" | "GRAPH_WRITE" | "UNSUPPORTED_TOPIC" | "OTHER_SCENE" | "TOO_GENERIC";
  title: string;
  detail: string;
  suggestedScene?: string;
}

const SCENE_KEYWORDS: Record<string, string[]> = {
  REPLENISHMENT: ["补货", "断货", "库存", "安全库存", "采购", "预算", "在途", "运输", "补货量"],
  REPLENISHMENT_PLAN: ["补货规划", "补货方案", "怎么补货", "如何补货", "规划补货", "补货计划"],
  FULFILLMENT: ["履约", "发货", "出库", "承诺", "时效", "延迟", "超时", "风险订单"],
  VOC: ["投诉", "客诉", "差评", "满意度", "签收", "voc", "complaint"],
  CONTRIBUTION: ["贡献", "毛利", "利润", "广告费", "退款", "费用", "成本"],
  COMPETITOR_DIFF: ["竞品差异", "竞品对比", "竞品分析", "竞品调整", "调整建议", "竞争分析", "竞品", "competitor diff", "competitor"],
  PRODUCT_SELECTION: ["选品评估", "选品", "产品布局", "新品机会", "卖什么", "product selection", "selection candidates"],
  JOINT: ["联合", "综合", "跨领域", "跨系统", "优先", "经营问题", "补货", "履约", "投诉", "贡献"],
  KNOWLEDGE: ["政策", "规则", "sop", "流程", "标准", "策略", "安全库存", "退货", "预算", "怎么规定", "有哪些要求"],
  GRAPH: ["供应商", "仓库", "采购单", "订单", "关系", "关联", "路径", "sku", "sup", "wh", "po", "so"],
};

function matchesScene(scene: string, text: string): boolean {
  return (SCENE_KEYWORDS[scene] ?? []).some((keyword) => text.includes(keyword.toLowerCase()));
}

export function analysisQuestionFeedback(scene?: string | null, question?: string | null): AnalysisQuestionFeedback | null {
  const currentScene = scene && SCENE_GUIDES[scene] ? scene : "REPLENISHMENT";
  const text = String(question ?? "").trim();
  if (!text) return null;
  const lower = text.toLowerCase();
  const guide = analysisSceneGuide(currentScene);

  if (currentScene === "GRAPH") {
    if (/(删除|修改|创建|写入|merge|delete|create|set\s)/i.test(lower)) {
      return {
        code: "GRAPH_WRITE",
        title: "图关系查询为只读",
        detail: "不能创建、修改或删除图谱关系；请改为查询类问题，并写出实体编号。",
      };
    }
    if (!/\b(?:SKU|SUP|SO|PO|WH)-[A-Za-z0-9-]+\b/i.test(text)) {
      return {
        code: "MISSING_ENTITY",
        title: "图关系查询需要包含具体实体编号",
        detail: "请写出 SKU-1001、SUP-01、WH-US-01、PO-… 或 SO-… 中的至少一个编号，否则服务端会因缺少查询锚点而拒绝。",
      };
    }
  }

  if (/促销日|促销日历/.test(text)) {
    return {
      code: "UNSUPPORTED_TOPIC",
      title: "当前问答场景不能直接查询促销日历",
      detail: "可以改问补货建议（报告会用「促销备货」分类间接体现），或切换知识问答查询促销政策；系统不会凭空返回促销日期。",
    };
  }

  if (currentScene !== "KNOWLEDGE" && matchesScene("GRAPH", lower) && /\b(?:SKU|SUP|SO|PO|WH)-[A-Za-z0-9-]+\b/i.test(text) && !matchesScene(currentScene, lower)) {
    const otherSceneHint = ["VOC", "FULFILLMENT", "CONTRIBUTION", "COMPETITOR_DIFF", "PRODUCT_SELECTION", "KNOWLEDGE", "REPLENISHMENT_PLAN", "REPLENISHMENT", "JOINT"]
      .some((candidate) => candidate !== currentScene && matchesScene(candidate, lower));
    if (!otherSceneHint) {
      return {
        code: "OTHER_SCENE",
        title: "看起来更像「图关系查询」场景",
        detail: `问题里有实体编号和关系词，当前选的是「${sceneLabel(currentScene)}」；切换场景后可按图查询模板回答。`,
        suggestedScene: "GRAPH",
      };
    }
  }

  if (!matchesScene(currentScene, lower)) {
    for (const candidate of ["VOC", "FULFILLMENT", "CONTRIBUTION", "COMPETITOR_DIFF", "PRODUCT_SELECTION", "KNOWLEDGE", "REPLENISHMENT_PLAN", "REPLENISHMENT", "JOINT", "GRAPH"]) {
      if (candidate !== currentScene && matchesScene(candidate, lower)) {
        return {
          code: "OTHER_SCENE",
          title: `看起来更像「${sceneLabel(candidate)}」场景`,
          detail: `当前选的是「${sceneLabel(currentScene)}」，系统会按所选场景回答；建议切换场景后再提交，或按当前场景改写问题。`,
          suggestedScene: candidate,
        };
      }
    }
    return {
      code: "TOO_GENERIC",
      title: "问题可能不够具体",
      detail: `${guide.summary} 建议补充仓库、对象和想看的指标，或直接点上方示例填入后再改。`,
    };
  }

  return null;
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

export function formatCurrencyCents(value?: number | null, currency = "USD"): string {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
  const amount = Number(value) / 100;
  if (currency === "USD") {
    return `$${amount.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  }
  if (currency === "CNY") {
    return `¥${amount.toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  }
  return `${currency} ${amount.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

export function formatRateBps(bps?: number | null): string {
  if (bps === null || bps === undefined || Number.isNaN(Number(bps))) return "—";
  return `${(Number(bps) / 100).toFixed(1)}%`;
}

export function formatBps(bps?: number | null): string {
  if (bps === null || bps === undefined || Number.isNaN(Number(bps))) return "—";
  const value = Number(bps) / 100;
  return `${value.toFixed(2)}%`;
}

export const SELECTION_RECOMMENDATION_LABELS: Record<string, string> = {
  PRIORITIZE: "优先考虑",
  TEST: "小范围测试",
  WATCH: "持续观察",
  AVOID: "暂不推荐",
  INCOMPLETE: "数据不足",
};

export function selectionRecommendationDisplay(recommendation?: string | null): StatusMeta {
  switch (recommendation) {
    case "PRIORITIZE": return { label: SELECTION_RECOMMENDATION_LABELS.PRIORITIZE, color: "green" };
    case "TEST": return { label: SELECTION_RECOMMENDATION_LABELS.TEST, color: "blue" };
    case "WATCH": return { label: SELECTION_RECOMMENDATION_LABELS.WATCH, color: "gold" };
    case "AVOID": return { label: SELECTION_RECOMMENDATION_LABELS.AVOID, color: "red" };
    case "INCOMPLETE": return { label: SELECTION_RECOMMENDATION_LABELS.INCOMPLETE, color: "default" };
    default: return { label: recommendation || "—", color: "default" };
  }
}

export const SELECTION_DIMENSION_LABELS: Record<string, string> = {
  demand: "需求",
  competition: "竞争",
  margin: "利润",
  supply: "供应",
  risk: "售后",
};

export function selectionDimensionLabel(dimension?: string | null): string {
  if (!dimension) return "—";
  return SELECTION_DIMENSION_LABELS[dimension] ?? dimension;
}

export function selectionPriceBasisLabel(basis?: string | null): string {
  switch (basis) {
    case "OWN_WINDOW_NET_AVG": return "近窗口自有净均价";
    case "MARKET_SNAPSHOT": return "演示市场快照价";
    default: return basis || "—";
  }
}

export function selectionCostBasisLabel(basis?: string | null): string {
  switch (basis) {
    case "SUPPLY_SKU_UNIT_COST": return "库存快照 SKU 单位成本";
    case "MARKET_ESTIMATED_LANDED_COST": return "演示快照估算到岸成本";
    default: return basis || "—";
  }
}

export function selectionGapLabel(gap?: string | null): string {
  const code = String(gap ?? "").split(":")[0].trim();
  switch (code) {
    case "NO_SALES_IN_WINDOW": return "窗口内无销量";
    case "MISSING_UNIT_COST":
    case "MISSING_SKU_UNIT_COST": return "缺少单位成本";
    case "MISSING_REFERENCE_PRICE": return "缺少有效参考价";
    case "MISSING_ESTIMATED_LANDED_COST": return "缺少估算到岸成本";
    case "UNMAPPED_SKU_LINES": return "存在无法映射的订单行";
    case "SKU_NOT_IN_WAREHOUSE": return "候选 SKU 不在当前仓库";
    case "NO_OWN_SALES_REVIEW_PROXY": return "缺少自有销量（用评论数代理）";
    case "NO_AFTERSALES_SAMPLE": return "缺少售后样本";
    case "SUPPLY_SCORECARD_INSUFFICIENT": return "供应商评分样本不足";
    case "SUPPLY_SCORECARD_UNAVAILABLE": return "供应商评分不可用";
    default: return code || "—";
  }
}

export function selectionGapDetail(gap?: string | null): string {
  const raw = String(gap ?? "");
  const idx = raw.indexOf(":");
  if (idx < 0) return "";
  return raw.slice(idx + 1).trim()
    .replace(/INSUFFICIENT_SAMPLE/g, "样本不足")
    .replace(/INSUFFICIENT_TIMING/g, "履约时间样本不足")
    .replace(/NO_SCORECARD/g, "无评分记录");
}

export function supplierScorecardStatusLabel(status?: string | null): string {
  switch (status) {
    case "SCORED": return "已评分";
    case "INSUFFICIENT_SAMPLE": return "样本不足";
    case "INSUFFICIENT_TIMING": return "履约时间样本不足";
    case "NO_SCORECARD": return "无评分记录";
    case "NO_MATCHED_SKU": return "未匹配 SKU";
    case "UNKNOWN": return "状态未知";
    default: return status ? friendlyStatusLabel(status) : "—";
  }
}

export function snapshotSourceTypeLabel(sourceType?: string | null): string {
  switch (sourceType) {
    case "DEMO_PUBLIC_SNAPSHOT": return "合成演示市场快照";
    case "DEMO_OWN_PRODUCT_PROFILE": return "合成演示自有商品档案";
    default: return sourceType || "来源未标注";
  }
}

export function citationSourceTypeLabel(type?: string | null): string {
  const raw = String(type ?? "").trim();
  const normalized = raw.toLowerCase();
  if (normalized === "sku") return "商品档案";
  if (normalized === "snapshot") return "库存与市场快照";
  if (normalized === "market" || normalized === "market_snapshot") return "市场快照";
  if (normalized === "inventory") return "库存快照";
  if (normalized === "operations") return "经营数据";
  if (normalized === "supplier") return "供应商评分卡";
  if (normalized === "own_profile") return "自有卖点档案";
  if (normalized === "doc" || raw.toUpperCase().startsWith("DOC-")) return "政策与文档";
  if (normalized === "sql") return "查询血缘";
  if (normalized === "metric") return "指标口径";
  if (normalized === "graph") return "关系图谱";
  if (normalized === "kb" || normalized === "knowledge") return "知识库";
  if (normalized === "supply_policy") return "供应策略";
  return raw || "其他来源";
}

export function productCategoryLabel(category?: string | null): string {
  const raw = String(category ?? "").trim();
  if (!raw) return "";
  const map: Record<string, string> = {
    home_storage: "家居收纳",
    kitchen: "厨房用品",
    outdoor: "户外运动",
    pet: "宠物用品",
    electronics: "3C 配件",
    beauty: "美妆个护",
    travel: "旅行用品",
    other: "其他商品",
    final_sale: "清仓款",
    standard: "标准款",
    promo: "促销款",
  };
  return map[raw.toLowerCase()] ?? raw;
}

const REPORT_TEXT_REPLACEMENTS: Array<[RegExp, string]> = [
  [/\bSELLING_POINT_AMPLIFY\b/g, "放大自有独有卖点"],
  [/\bSELLING_POINT_TEST\b/g, "测试竞品侧重卖点"],
  [/\bPRICE_ADVANTAGE\b/g, "保持价格优势"],
  [/\bCONFIRM_MATCH\b/g, "确认匹配"],
  [/\bPRICE_REVIEW\b/g, "评估价格响应"],
  [/\bMARGIN_GUARD\b/g, "守住毛利安全线"],
  [/\bPROMO_CHECK\b/g, "核对竞品促销"],
  [/\bREVIEW_BENCHMARK\b/g, "参考口碑基线"],
  [/\bSTOCKOUT_RISK\b/g, "断货风险"],
  [/\bSLOW_MOVING\b/g, "慢动/无销"],
  [/\bPROMO_STOCK\b/g, "促销备货"],
  [/\bPRIORITIZE\b/g, "优先考虑"],
  [/\bINCOMPLETE\b/g, "数据不足"],
  [/\bREGULAR\b/g, "常规补货"],
  [/\bPREMIUM\b/g, "高于竞品中位价"],
  [/\bPARITY\b/g, "与竞品中位价接近"],
  [/\bHEALTHY\b/g, "库存健康"],
  [/\bUNKNOWN\b/g, "数据不足"],
  [/\bWATCH\b/g, "持续观察"],
  [/\bVALUE\b/g, "低于竞品中位价"],
  [/\bAVOID\b/g, "暂不推荐"],
  [/\bTEST\b/g, "小范围测试"],
  [/\binventory_available_total\b/g, "可用库存总数"],
  [/\bqty\b/g, "件"],
  [/运输\s+air\b/gi, "运输方式：空运"],
  [/运输\s+sea\b/gi, "运输方式：海运"],
  [/运输\s+rail\b/gi, "运输方式：铁路"],
  [/运输\s+express\b/gi, "运输方式：快递"],
  [/\s*SP-\d{4}-\d{2}-(v\d+)/g, " 策略 $1"],
];

export function reportBusinessText(text?: string | null): string {
  if (!text) return "";
  let out = String(text);
  for (const [pattern, replacement] of REPORT_TEXT_REPLACEMENTS) {
    out = out.replace(pattern, replacement);
  }
  return out;
}

export function selectionRecommendationSummary(counts?: Record<string, number> | null): string {
  if (!counts) return "—";
  const order = ["PRIORITIZE", "TEST", "WATCH", "AVOID", "INCOMPLETE"];
  const parts = order
    .filter((key) => Number(counts[key] ?? 0) > 0)
    .map((key) => `${SELECTION_RECOMMENDATION_LABELS[key] ?? key} ${Number(counts[key])}`);
  const extra = Object.keys(counts).filter((key) => !order.includes(key) && Number(counts[key] ?? 0) > 0);
  for (const key of extra) parts.push(`${key} ${Number(counts[key])}`);
  return parts.length > 0 ? parts.join(" · ") : "暂无候选";
}

type SelectionReasonInput = Pick<
  SelectionCandidate,
  "recommendation" | "score_total" | "margin_rate_bps" | "score_breakdown"
>;

export function selectionRecommendationReason(candidate: SelectionReasonInput): string {
  const total = candidate.score_total;
  const marginScore = candidate.score_breakdown?.margin ?? null;
  const rate = candidate.margin_rate_bps;
  if (
    candidate.recommendation === "INCOMPLETE"
    || total === null
    || total === undefined
    || rate === null
    || rate === undefined
    || marginScore === null
    || marginScore === undefined
  ) {
    return "关键字段缺失（参考价、成本或利润维度），暂不评分，标记为「数据不足」。";
  }
  const rateText = formatBps(rate);
  if (rate < 2000) {
    return `估算毛利率 ${rateText} 低于 20% 门槛，按规则暂不推荐。`;
  }
  if (candidate.recommendation === "PRIORITIZE") {
    return `综合 ${total} 分达到 75 分，利润维度 ${marginScore} 分达到 60 分，且估算毛利率 ${rateText} 不低于 20%，命中「优先考虑」。`;
  }
  if (candidate.recommendation === "TEST") {
    return `综合 ${total} 分达到 60 分，利润维度 ${marginScore} 分达到 45 分，且估算毛利率 ${rateText} 不低于 20%；未同时达到优先档（综合 ≥ 75 且利润 ≥ 60），命中「小范围测试」。`;
  }
  if (candidate.recommendation === "WATCH") {
    return `综合 ${total} 分达到 45 分，但未达到小范围测试门槛（综合 ≥ 60 且利润维度 ≥ 45），命中「持续观察」。`;
  }
  if (candidate.recommendation === "AVOID") {
    return `综合 ${total} 分低于 45 分，且估算毛利率 ${rateText} 不低于 20%，按规则暂不推荐。`;
  }
  return `综合 ${total} 分；请以完整报告中的档位说明为准。`;
}

export function selectionReasonSummary(candidate: SelectionReasonInput): string {
  const total = candidate.score_total;
  const marginScore = candidate.score_breakdown?.margin ?? null;
  const rate = candidate.margin_rate_bps;
  if (
    candidate.recommendation === "INCOMPLETE"
    || total === null
    || total === undefined
    || rate === null
    || rate === undefined
    || marginScore === null
    || marginScore === undefined
  ) {
    return "关键字段缺失，暂不评分";
  }
  const rateText = formatBps(rate);
  if (rate < 2000) return `毛利率 ${rateText} 低于 20% 门槛`;
  if (candidate.recommendation === "PRIORITIZE") {
    return `综合 ${total} ≥ 75 · 利润 ${marginScore} ≥ 60 · 毛利率 ${rateText}`;
  }
  if (candidate.recommendation === "TEST") {
    return `综合 ${total} ≥ 60 · 利润 ${marginScore} ≥ 45 · 毛利率 ${rateText}`;
  }
  if (candidate.recommendation === "WATCH") {
    return `综合 ${total} ≥ 45 · 未达测试档（需 ≥ 60 且利润 ≥ 45）`;
  }
  if (candidate.recommendation === "AVOID") {
    return `综合 ${total} 低于 45 分`;
  }
  return `综合 ${total} 分`;
}

export function selectionDimensionSummary(
  candidate: Pick<SelectionCandidate, "score_breakdown">,
): string {
  return ["demand", "competition", "margin", "supply", "risk"]
    .map((dimension) => {
      const score = candidate.score_breakdown?.[dimension];
      return `${selectionDimensionLabel(dimension)} ${score === null || score === undefined ? "未评分" : score}`;
    })
    .join(" · ");
}

const SELECTION_REASON_REPLACEMENTS: Array<[RegExp, string]> = [
  [/\bOWN_WINDOW_NET_AVG\b/g, "近窗口自有净均价"],
  [/\bSUPPLY_SKU_UNIT_COST\b/g, "库存快照单位成本"],
  [/\bMARKET_ESTIMATED_LANDED_COST\b/g, "演示快照估算到岸成本"],
  [/\bINSUFFICIENT_SAMPLE\b/g, "样本不足"],
  [/\bINSUFFICIENT_TIMING\b/g, "履约时间样本不足"],
  [/\bNO_SCORECARD\b/g, "无评分记录"],
  [/\bNO_SUPPLIER\b/g, "缺少供应商信息"],
  [/\bNO_MATCHED_SKU\b/g, "未匹配 SKU"],
  [/\bfinal_sale\b/g, "清仓款"],
  [/\bstandard\b/g, "标准款"],
  [/\bpromo\b/g, "促销款"],
];

export function selectionReasonText(text?: string | null, currency = "USD"): string {
  if (!text) return "";
  let out = String(text);
  out = out.replace(
    /(参考价|成本)\s+(\d+)\s*分/g,
    (_match, label: string, cents: string) => `${label} ${formatCurrencyCents(Number(cents), currency)}`,
  );
  out = out.replace(
    /准时率\s+(\d+)\s*bps/gi,
    (_match, bps: string) => `准时率 ${formatBps(Number(bps))}`,
  );
  out = out.replace(/（([a-z_]+)）/g, (match, code: string) => {
    const mapped = productCategoryLabel(code);
    return mapped && mapped !== code ? `（${mapped}）` : match;
  });
  for (const [pattern, replacement] of SELECTION_REASON_REPLACEMENTS) {
    out = out.replace(pattern, replacement);
  }
  return out;
}

export function signedBpsText(value?: number | null): string {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
  const pct = Number(value) / 100;
  return `${pct > 0 ? "+" : ""}${pct.toFixed(2)}%`;
}

export interface CompetitorMatchOfferLike {
  offer_id: string;
  competitor_name: string;
  platform_label: string;
  match_confidence: number;
}

export interface CompetitorMatchInput {
  confirmed_offers: CompetitorMatchOfferLike[];
  pending_match_offers: Array<Pick<CompetitorMatchOfferLike, "offer_id" | "match_confidence">>;
}

export interface CompetitorMatchSummary {
  headline: string;
  detail: string;
}

export function competitorMatchSummary(row: CompetitorMatchInput, threshold: number): CompetitorMatchSummary {
  const confirmed = row.confirmed_offers ?? [];
  const pending = row.pending_match_offers ?? [];
  const thresholdText = threshold.toFixed(2);
  if (confirmed.length > 0) {
    const sorted = [...confirmed].sort((a, b) => Number(b.match_confidence) - Number(a.match_confidence));
    const top = sorted[0];
    const topConfidence = Number(top.match_confidence).toFixed(2);
    return {
      headline: `已确认 ${confirmed.length} 条 · 最高置信度 ${topConfidence}${pending.length > 0 ? ` · 待确认 ${pending.length} 条` : ""}`,
      detail: `${top.competitor_name} · ${top.platform_label} · ${top.offer_id} · ${topConfidence} ≥ ${thresholdText}`,
    };
  }
  if (pending.length > 0) {
    const sorted = [...pending].sort((a, b) => Number(b.match_confidence) - Number(a.match_confidence));
    const topConfidence = Number(sorted[0].match_confidence).toFixed(2);
    return {
      headline: `暂无已确认竞品 · 待人工确认 ${pending.length} 条`,
      detail: `最高置信度 ${topConfidence} 低于阈值 ${thresholdText}，暂不计入对比`,
    };
  }
  return { headline: "暂无已确认或待确认竞品", detail: "不参与价格、评论与卖点对比" };
}

export function competitorMatchReasonLines(row: CompetitorMatchInput, threshold: number): string[] {
  const thresholdText = threshold.toFixed(2);
  const confirmed = row.confirmed_offers ?? [];
  const pending = row.pending_match_offers ?? [];
  const lines = [
    `判定口径：市场快照中的匹配 SKU 属于当前仓库活跃 SKU，且匹配置信度 ≥ ${thresholdText} 才计为已确认竞品。置信度来自演示快照输入，系统不重算，也不抓取真实竞品内部信息。`,
  ];
  if (confirmed.length > 0) {
    const list = [...confirmed]
      .sort((a, b) => Number(b.match_confidence) - Number(a.match_confidence))
      .map((offer) => `${offer.offer_id}（${offer.competitor_name} · ${offer.platform_label}，置信度 ${Number(offer.match_confidence).toFixed(2)}）`)
      .join("、");
    lines.push(`已确认 ${confirmed.length} 条：${list}，不低于阈值 ${thresholdText}，参与价格、评论与卖点对比。`);
  } else {
    lines.push(`已确认 0 条：没有达到置信度阈值 ${thresholdText} 的竞品，暂不比较价格、评论与卖点。`);
  }
  if (pending.length > 0) {
    const list = [...pending]
      .sort((a, b) => Number(b.match_confidence) - Number(a.match_confidence))
      .map((offer) => `${offer.offer_id}（置信度 ${Number(offer.match_confidence).toFixed(2)}）`)
      .join("、");
    lines.push(`待人工确认 ${pending.length} 条：${list}，低于阈值 ${thresholdText}，暂不计入结论。`);
  }
  return lines;
}

export interface CompetitorCoreDiffInput {
  own_reference_price_cents: number | null;
  own_reference_price_basis: string;
  positioning: string;
  price_comparison: Pick<
    CompetitorPriceComparison,
    "status" | "lowest_price_cents" | "highest_price_cents" | "median_price_cents" | "own_vs_lowest_bps" | "own_vs_median_bps"
  >;
  review_comparison: Pick<
    CompetitorReviewComparison,
    "status" | "average_rating_x100" | "total_review_count" | "own_rating_available"
  >;
  selling_point_comparison: Pick<
    CompetitorSellingPointComparison,
    "status" | "own_selling_points" | "competitor_points" | "common_points" | "unique_to_own" | "competitor_exclusive_points"
  >;
}

export interface CompetitorCoreDiff {
  price: string;
  review: string;
  sellingPoint: string;
  sentence: string;
}

export function competitorCoreDiff(row: CompetitorCoreDiffInput, currency = "USD"): CompetitorCoreDiff {
  const price = row.price_comparison;
  const review = row.review_comparison;
  const selling = row.selling_point_comparison;
  if (price.status === "NO_CONFIRMED_OFFER") {
    return {
      price: "无已确认竞品",
      review: "无已确认竞品",
      sellingPoint: "无已确认竞品",
      sentence: "当前没有已确认竞品，暂无法比较价格、评论与卖点；请先人工确认低置信度匹配，或仅作为新品观察。",
    };
  }
  const positioning = competitorPositioningDisplay(row.positioning).label;
  let priceText: string;
  let priceSentence: string;
  if (price.status === "MISSING_OWN_PRICE" || row.own_reference_price_cents === null) {
    priceText = price.lowest_price_cents !== null && price.highest_price_cents !== null
      ? `竞品价格带 ${formatCurrencyCents(price.lowest_price_cents, currency)} ~ ${formatCurrencyCents(price.highest_price_cents, currency)} · 我方参考价缺失`
      : "我方参考价缺失，暂无法计算价差";
    priceSentence = priceText;
  } else {
    const vsLowest = signedBpsText(price.own_vs_lowest_bps);
    const vsMedian = signedBpsText(price.own_vs_median_bps);
    priceText = `较最低价 ${vsLowest} · 较中位价 ${vsMedian}`;
    priceSentence = `我方参考价 ${formatCurrencyCents(row.own_reference_price_cents, currency)}，较竞品最低价 ${vsLowest}、较中位价 ${vsMedian}，定位「${positioning}」`;
  }
  const rating = review.average_rating_x100 === null ? "—" : (review.average_rating_x100 / 100).toFixed(2);
  const reviewCount = review.total_review_count === null ? "—" : String(review.total_review_count);
  const reviewText = review.status === "NO_CONFIRMED_OFFER"
    ? "无已确认竞品口碑"
    : `均分 ${rating} · 评论 ${reviewCount} 条${review.own_rating_available ? "" : "（我方暂无同口径评分）"}`;
  let sellingText: string;
  let sellingSentence: string;
  if (selling.status === "NO_CONFIRMED_OFFER") {
    sellingText = "无已确认竞品卖点";
    sellingSentence = "没有已确认竞品卖点可比较";
  } else if (selling.status === "NO_CONFIRMED_POINTS") {
    sellingText = "已确认竞品缺少卖点字段";
    sellingSentence = "已确认竞品缺少卖点字段，无法对比";
  } else if (selling.status === "MISSING_OWN_PROFILE" || selling.own_selling_points.length === 0) {
    sellingText = `已确认竞品卖点 ${selling.competitor_points.length} 个 · 缺少自有卖点档案`;
    sellingSentence = "缺少自有卖点档案，无法判断共有与独有卖点";
  } else {
    const commonCount = selling.common_points.length;
    const uniqueCount = selling.unique_to_own.length;
    const exclusiveCount = selling.competitor_exclusive_points.length;
    sellingText = `共有 ${commonCount} · 我方独有 ${uniqueCount} · 竞品侧重未覆盖 ${exclusiveCount}`;
    const commonNames = commonCount > 0 ? `（${selling.common_points.join("、")}）` : "";
    const uniqueNames = uniqueCount > 0 ? `（${selling.unique_to_own.join("、")}）` : "";
    const exclusiveNames = exclusiveCount > 0
      ? `；竞品侧重但我方未覆盖：${selling.competitor_exclusive_points.map((item) => item.point).join("、")}`
      : "";
    sellingSentence = `卖点共有 ${commonCount} 项${commonNames}，我方独有 ${uniqueCount} 项${uniqueNames}${exclusiveNames}`;
  }
  const sentenceParts = [priceSentence];
  if (review.status !== "NO_CONFIRMED_OFFER") {
    sentenceParts.push(`竞品均分 ${rating}、${reviewCount} 条评论${review.own_rating_available ? "" : "（我方暂无同口径评分）"}`);
  }
  sentenceParts.push(sellingSentence);
  return {
    price: priceText,
    review: reviewText,
    sellingPoint: sellingText,
    sentence: `${sentenceParts.join("；")}。`,
  };
}

export const COMPETITOR_POSITIONING_LABELS: Record<string, string> = {
  PREMIUM: "高于竞品中位价",
  PARITY: "与竞品中位价接近",
  VALUE: "低于竞品中位价",
  UNKNOWN: "数据不足",
};

export function competitorPositioningDisplay(positioning?: string | null): StatusMeta {
  switch (positioning) {
    case "PREMIUM": return { label: COMPETITOR_POSITIONING_LABELS.PREMIUM, color: "orange" };
    case "PARITY": return { label: COMPETITOR_POSITIONING_LABELS.PARITY, color: "blue" };
    case "VALUE": return { label: COMPETITOR_POSITIONING_LABELS.VALUE, color: "green" };
    case "UNKNOWN": return { label: COMPETITOR_POSITIONING_LABELS.UNKNOWN, color: "default" };
    default: return { label: positioning || "—", color: "default" };
  }
}

export const COMPETITOR_SUGGESTION_LABELS: Record<string, string> = {
  CONFIRM_MATCH: "确认匹配",
  PRICE_REVIEW: "评估价格响应",
  PRICE_ADVANTAGE: "保持价格优势",
  MARGIN_GUARD: "守住毛利安全线",
  PROMO_CHECK: "核对竞品促销",
  REVIEW_BENCHMARK: "参考口碑基线",
  SELLING_POINT_TEST: "测试竞品侧重卖点",
  SELLING_POINT_AMPLIFY: "放大自有独有卖点",
};

export function competitorSuggestionLabel(code?: string | null): string {
  if (!code) return "—";
  return COMPETITOR_SUGGESTION_LABELS[code] ?? code;
}

export function competitorPriorityDisplay(priority?: string | null): StatusMeta {
  switch (priority) {
    case "HIGH": return { label: "高优先级", color: "red" };
    case "MEDIUM": return { label: "中优先级", color: "orange" };
    case "LOW": return { label: "低优先级", color: "default" };
    default: return { label: priority || "—", color: "default" };
  }
}

export function competitorMatchStatusDisplay(status?: string | null): StatusMeta {
  switch (status) {
    case "CONFIRMED": return { label: "已确认匹配", color: "green" };
    case "NEEDS_CONFIRMATION": return { label: "待人工确认", color: "orange" };
    case "UNMATCHED": return { label: "未匹配", color: "default" };
    default: return { label: status || "—", color: "default" };
  }
}

export function competitorGapLabel(gap?: string | null): string {
  const code = String(gap ?? "").split(":")[0].trim();
  switch (code) {
    case "NO_CONFIRMED_OFFER": return "无已确认竞品";
    case "MISSING_OWN_SALES_PRICE": return "缺少我方参考价";
    case "MISSING_SKU_UNIT_COST": return "缺少单位成本";
    case "MISSING_OWN_SELLING_POINTS": return "缺少自有卖点档案";
    case "RATING_BASELINE_MISSING": return "缺少我方评分基线";
    case "NO_CONFIRMED_SELLING_POINTS": return "竞品缺少卖点";
    default: return code || "—";
  }
}

export function competitorSuggestionSummary(counts?: Record<string, number> | null): string {
  if (!counts) return "暂无建议";
  const order = Object.keys(COMPETITOR_SUGGESTION_LABELS);
  const parts = order
    .filter((code) => Number(counts[code] ?? 0) > 0)
    .map((code) => `${COMPETITOR_SUGGESTION_LABELS[code]} ${Number(counts[code])}`);
  const extra = Object.keys(counts).filter((code) => !order.includes(code) && Number(counts[code] ?? 0) > 0);
  for (const code of extra) parts.push(`${code} ${Number(counts[code])}`);
  return parts.length > 0 ? parts.join(" · ") : "暂无建议";
}

export function competitorPrioritySummary(counts?: Record<string, number> | null): string {
  if (!counts) return "—";
  return [
    `高优先级 ${Number(counts.HIGH ?? 0)}`,
    `中优先级 ${Number(counts.MEDIUM ?? 0)}`,
    `低优先级 ${Number(counts.LOW ?? 0)}`,
  ].join(" · ");
}

export function procurementArrivalDisplay(status?: string | null): StatusMeta {
  switch (status) {
    case "RECEIVED": return { label: "已到齐", color: "green" };
    case "PARTIAL_RECEIVED": return { label: "部分到货", color: "orange" };
    case "ORDERED": return { label: "待收货", color: "default" };
    default: return { label: status || "—", color: "default" };
  }
}

export function procurementReasonLabel(code?: string | null): string {
  switch (code) {
    case "PENDING_INSPECTION": return "待检未完成";
    case "QUALITY_DISCREPANCY": return "质检差异";
    case "SHORT_RECEIVED": return "短收";
    case "OVER_RECEIVED": return "超收";
    default: return code || "—";
  }
}

export function procurementReasonText(reasons?: string[] | null): string {
  if (!reasons || reasons.length === 0) return "—";
  return reasons.map(procurementReasonLabel).join("、");
}

export function supplierScoreDisplay(status?: string | null): StatusMeta {
  switch (status) {
    case "SCORED": return { label: "已评分", color: "green" };
    case "INSUFFICIENT_SAMPLE": return { label: "样本不足", color: "default" };
    case "INSUFFICIENT_TIMING": return { label: "缺少时间戳", color: "default" };
    default: return { label: status || "—", color: "default" };
  }
}

/** 补货工作台只读提示项：只陈述采购履约读模型中的事实，不参与 v5 计算。 */
export function procurementSupplierRiskItems(summary: ProcurementSummary): string[] {
  const items: string[] = [];
  if (summary.overdue_po_count > 0) items.push(`逾期未到齐 ${summary.overdue_po_count} 单`);
  if (summary.qc_exception_po_count > 0) items.push(`质检异常 ${summary.qc_exception_po_count} 单`);
  if (summary.insufficient_supplier_count > 0) items.push(`样本不足暂不评分 ${summary.insufficient_supplier_count} 家`);
  if (summary.insufficient_timing_supplier_count > 0) items.push(`缺少时间戳 ${summary.insufficient_timing_supplier_count} 家`);
  return items;
}

/* ==========================================================================
 * 分析处理进度：面向业务用户的事件翻译与状态文案
 * ========================================================================== */

export interface TimelineEventView {
  key: string;
  title: string;
  detail: string;
  tone: "info" | "success" | "warning" | "danger" | "neutral";
  statusLabel: string;
  at: string | null;
  seq: number;
  seqEnd: number;
  eventCount: number;
}

export interface TimelineStatusView {
  label: string;
  color: string;
  summary: string;
}

function runEventPayload(event: RunEvent): Record<string, unknown> {
  return event.payload && typeof event.payload === "object" && !Array.isArray(event.payload)
    ? event.payload as Record<string, unknown>
    : {};
}

function runEventText(value: unknown): string {
  if (value === null || value === undefined) return "";
  return typeof value === "string" ? value.trim() : String(value);
}

const ANALYSIS_TERMINAL_STATUSES = new Set(["COMPLETED", "DEGRADED", "BLOCKED", "FAILED"]);

export function modeDescription(mode?: string | null): string {
  switch (mode) {
    case "rule":
      return "规则模式：按固定业务规则生成结论，不调用大模型，结果可复现。";
    case "scripted":
      return "脚本模式：按预设脚本返回结果，用于稳定性验证。";
    case "live":
      return "模型模式：调用 NVIDIA NIM 真实模型生成受控解读，并经过 A08 审校与规则校验；模型失败时自动降级回规则结果。";
    default:
      return "";
  }
}

export function timelineStreamStatusDisplay(input: {
  taskStatus?: string | null;
  connected: boolean;
  reconnecting: boolean;
  ended: boolean;
  error: string | null;
  eventCount: number;
  live: boolean;
}): TimelineStatusView {
  const { taskStatus, connected, reconnecting, ended, error, eventCount, live } = input;
  const countText = eventCount > 0 ? `共收到 ${eventCount} 条处理记录` : "处理记录加载中…";

  if (taskStatus && ANALYSIS_TERMINAL_STATUSES.has(taskStatus)) {
    if (error && eventCount === 0) {
      return { label: "处理记录加载失败", color: "orange", summary: "请点击页面右上角「刷新」重试" };
    }
    if (taskStatus === "FAILED" || taskStatus === "BLOCKED") {
      return { label: "分析未完成", color: "red", summary: countText };
    }
    if (taskStatus === "DEGRADED") {
      return { label: "分析已完成（降级结果）", color: "orange", summary: countText };
    }
    return { label: "分析已完成", color: "green", summary: countText };
  }

  if (!live) {
    return {
      label: eventCount > 0 ? "处理记录已加载" : "尚无处理记录",
      color: "default",
      summary: eventCount > 0 ? countText : "提交分析后会自动显示处理进度",
    };
  }
  if (connected) {
    return {
      label: "实时更新中",
      color: "blue",
      summary: eventCount > 0 ? `已接收 ${eventCount} 条处理记录` : "等待处理记录",
    };
  }
  if (reconnecting) {
    return {
      label: "连接中断，正在重试…",
      color: "orange",
      summary: eventCount > 0 ? `已接收 ${eventCount} 条处理记录` : "正在重新连接处理进度",
    };
  }
  if (ended) {
    return { label: "处理已结束", color: "green", summary: countText };
  }
  if (error) {
    return { label: "实时进度获取失败", color: "red", summary: "请点击页面右上角「刷新」重试" };
  }
  return { label: "正在连接实时进度…", color: "default", summary: "连接建立后会自动显示处理记录" };
}

export function summarizeEventBusiness(event: RunEvent, fallbackScene?: string | null): Pick<TimelineEventView, "title" | "detail" | "tone" | "statusLabel"> {
  const p = runEventPayload(event);
  const role = runEventText(p.role);
  const eventScene = runEventText(p.scene) || runEventText(fallbackScene);
  const roleName = role ? roleLabel(role, eventScene) : "处理角色";

  switch (event.kind) {
    case "run.started": {
      const scene = eventScene;
      const warehouse = runEventText(p.warehouse_id);
      const detail = [
        scene ? `场景：${sceneLabel(scene)}` : "",
        warehouse ? `仓库：${warehouse}` : "",
      ].filter(Boolean).join(" · ");
      return {
        title: "开始分析",
        detail: detail || "分析任务已提交，系统开始处理。",
        tone: "info",
        statusLabel: "开始",
      };
    }
    case "agent.started": {
      return {
        title: role === "coordinator" ? "协调者开始分派任务" : `${roleName}开始处理`,
        detail: role ? "该处理环节已开始。" : "处理环节已启动。",
        tone: "info",
        statusLabel: "已开始",
      };
    }
    case "agent.completed": {
      const status = runEventText(p.status).toUpperCase();
      if (status === "FAILED" || status === "BLOCKED") {
        return {
          title: `${roleName}未完成`,
          detail: "该处理环节执行失败，请展开技术明细查看原因。",
          tone: "danger",
          statusLabel: "未完成",
        };
      }
      if (status === "SKIPPED") {
        return {
          title: `${roleName}已跳过`,
          detail: "当前场景不需要执行该处理环节。",
          tone: "neutral",
          statusLabel: "已跳过",
        };
      }
      if (status && status !== "COMPLETED") {
        return {
          title: `${roleName}处理结束`,
          detail: "该处理环节已结束。",
          tone: "neutral",
          statusLabel: "已结束",
        };
      }
      return {
        title: role === "coordinator" ? "协调者完成调度" : `${roleName}完成`,
        detail: "该处理环节已完成。",
        tone: "success",
        statusLabel: "已完成",
      };
    }
    case "review_result": {
      const verdict = runEventText(p.verdict).toUpperCase();
      if (verdict === "PASS") {
        return {
          title: "质量复核通过",
          detail: "分析结论符合交付要求。",
          tone: "success",
          statusLabel: "通过",
        };
      }
      if (verdict === "FAIL") {
        return {
          title: "质量复核未通过",
          detail: "需要修订或人工确认后再交付。",
          tone: "danger",
          statusLabel: "未通过",
        };
      }
      return {
        title: "质量复核完成",
        detail: "复核已结束，结论待确认。",
        tone: "warning",
        statusLabel: "待确认",
      };
    }
    case "evidence.recorded": {
      const count = Number(p.artifact_count);
      return {
        title: "已记录分析证据",
        detail: Number.isFinite(count) && count > 0 ? `共记录 ${count} 项证据，可用于报告引用。` : "证据已保存，可用于报告引用。",
        tone: "info",
        statusLabel: "已记录",
      };
    }
    case "run.completed": {
      const status = runEventText(p.status).toUpperCase() || "COMPLETED";
      const degraded = p.degraded === true || status === "DEGRADED";
      if (degraded) {
        return {
          title: "分析完成（降级结果）",
          detail: "仅保留可核验的规则结论，不应作为完整成功结果使用。",
          tone: "warning",
          statusLabel: "已降级",
        };
      }
      if (status === "BLOCKED" || status === "FAILED") {
        return {
          title: "分析未完成",
          detail: "未生成可交付报告，请查看复核结论或技术明细。",
          tone: "danger",
          statusLabel: "未完成",
        };
      }
      const verdict = runEventText(p.verdict).toUpperCase();
      return {
        title: "分析完成",
        detail: verdict === "PASS" ? "质量复核通过，已生成分析报告。" : "已生成分析报告。",
        tone: "success",
        statusLabel: "已完成",
      };
    }
    case "run.failed": {
      const message = runEventText(p.message);
      return {
        title: "分析失败",
        detail: message || "系统未能完成本次分析，请展开技术明细查看失败原因。",
        tone: "danger",
        statusLabel: "失败",
      };
    }
    case "model.degraded": {
      const reason = runEventText(p.reason);
      return {
        title: "模型能力降级",
        detail: reason ? `降级原因：${reason}` : "已保留可核验的规则结论。",
        tone: "warning",
        statusLabel: "已降级",
      };
    }
    case "budget.exhausted": {
      return {
        title: "分析预算耗尽",
        detail: "已达到时间或调用次数上限，本次分析提前结束。",
        tone: "warning",
        statusLabel: "已结束",
      };
    }
    default:
      return {
        title: "处理步骤已更新",
        detail: "系统记录了新的处理进展。",
        tone: "neutral",
        statusLabel: "已记录",
      };
  }
}

export function buildBusinessTimeline(events: RunEvent[], scene?: string | null): TimelineEventView[] {
  const ordered = [...events].sort((a, b) => (a.seq - b.seq) || ((a.id ?? 0) - (b.id ?? 0)));
  const items: TimelineEventView[] = [];
  const completedByAgent = new Map<string, number>();

  for (const event of ordered) {
    if (event.kind === "agent.completed") {
      const p = runEventPayload(event);
      const role = runEventText(p.role);
      const status = runEventText(p.status).toUpperCase() || "COMPLETED";
      const agentKey = `${role}:${status}`;
      const existingIndex = completedByAgent.get(agentKey);
      if (existingIndex !== undefined) {
        const existing = items[existingIndex];
        existing.eventCount += 1;
        existing.seqEnd = Math.max(existing.seqEnd, event.seq);
        existing.at = event.at ?? existing.at;
        existing.detail = `共记录 ${existing.eventCount} 次完成情况。`;
        continue;
      }
    }
    const base = summarizeEventBusiness(event, scene);
    const item: TimelineEventView = {
      key: `${event.id ?? "seq"}-${event.seq}-${event.kind}`,
      ...base,
      at: event.at ?? null,
      seq: event.seq,
      seqEnd: event.seq,
      eventCount: 1,
    };
    if (event.kind === "agent.completed") {
      const p = runEventPayload(event);
      const role = runEventText(p.role);
      const status = runEventText(p.status).toUpperCase() || "COMPLETED";
      completedByAgent.set(`${role}:${status}`, items.length);
    }
    items.push(item);
  }
  return items;
}