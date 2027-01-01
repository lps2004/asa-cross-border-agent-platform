import { describe, expect, it } from "vitest";
import {
  analysisQuestionFeedback,
  analysisSceneGuide,
  approvalBucket,
  approvalExpired,
  approvalStatusDisplay,
  buildBusinessTimeline,
  citationSourceTypeLabel,
  compareNullableDateAsc,
  competitorCoreDiff,
  competitorGapLabel,
  competitorMatchReasonLines,
  competitorMatchStatusDisplay,
  competitorMatchSummary,
  competitorPositioningDisplay,
  competitorPriorityDisplay,
  competitorPrioritySummary,
  competitorSuggestionLabel,
  competitorSuggestionSummary,
  evaluationStatusDisplay,
  executionPreviewStatusDisplay,
  filterReplenishmentLines,
  formatBps,
  formatCurrencyCents,
  formatMoneyCents,
  formatRateBps,
  friendlyStatusLabel,
  inboundBatchStatusDisplay,
  modeDescription,
  previewBudgetLabel,
  previewPlanChangeLabel,
  previewRemainingText,
  previewScopeBasisLabel,
  previewSupplierRiskDisplay,
  previewValidityDisplay,
  productCategoryLabel,
  reportBusinessText,
  procurementArrivalDisplay,
  procurementReasonText,
  procurementSupplierRiskItems,
  productDisplay,
  promoUpliftSourceLabel,
  qualitySummary,
  receiptBlockReasonText,
  receiptInspectionDisplay,
  replenishmentClassDisplay,
  roleLabel,
  sceneLabel,
  selectionCostBasisLabel,
  selectionDimensionLabel,
  selectionDimensionSummary,
  selectionGapDetail,
  selectionGapLabel,
  selectionPriceBasisLabel,
  selectionReasonSummary,
  selectionReasonText,
  selectionRecommendationDisplay,
  selectionRecommendationReason,
  selectionRecommendationSummary,
  shortPolicyVersion,
  signedBpsText,
  skipReasonLabel,
  snapshotSourceTypeLabel,
  sortReplenishmentLines,
  summarizeEventBusiness,
  supplierScorecardStatusLabel,
  supplyBlockReasonLabel,
  timelineStreamStatusDisplay,
} from "./presentation";
import type { RunEvent } from "./api/types";

describe("presentation helpers", () => {
  it("formats money in yuan", () => {
    expect(formatMoneyCents(134000)).toBe("¥1,340.00");
    expect(formatMoneyCents(null)).toBe("—");
  });

  it("maps business statuses and roles to Chinese labels", () => {
    expect(friendlyStatusLabel("READY")).toBe("就绪");
    expect(friendlyStatusLabel("BLOCKED")).toBe("已阻断");
    expect(evaluationStatusDisplay("PASS")).toEqual({ label: "通过", color: "green" });
    expect(roleLabel("replenishment")).toBe("补货分析");
    expect(roleLabel("replenishment", "REPLENISHMENT")).toBe("补货分析");
    expect(roleLabel("replenishment", "COMPETITOR_DIFF")).toBe("竞品分析");
    expect(roleLabel("replenishment", "PRODUCT_SELECTION")).toBe("选品分析");
    expect(skipReasonLabel("scene_not_selected")).toBe("场景未选中");
    expect(roleLabel("custom_role")).toBe("custom_role");
  });

  it("summarizes quality health without inventing coverage", () => {
    const summary = qualitySummary({
      blocked: true,
      issues: [{ status: "OPEN" }, { status: "ISOLATED" }, { status: "RESOLVED" }],
      coverageRows: [{ expected_count: 0 }, { expected_count: 12 }, { expected_count: "5" }],
      latestSnapshot: { version: 1, status: "READY", as_of: "2026-12-29T00:00:00" },
    });
    expect(summary).toEqual({
      blocked: true,
      registeredDomains: 2,
      totalDomains: 3,
      issueCount: 3,
      openIssues: 1,
      isolatedIssues: 1,
      snapshotVersion: 1,
    });
    expect(qualitySummary({
      blocked: false,
      issues: [],
      coverageRows: [],
      latestSnapshot: null,
    }).snapshotVersion).toBeNull();
  });

  it("maps every canonical SKU to readable demo product metadata and keeps a safe fallback", () => {
    expect(productDisplay("SKU-1001", "合成商品 SKU-1001")).toEqual({
      name: "折叠收纳箱",
      spec: "30L 中号",
      category: "家居收纳",
      categoryKey: "home_storage",
    });
    expect(productDisplay("SKU-1007", "合成商品 SKU-1007")).toMatchObject({
      name: "宠物自动饮水机",
      category: "宠物用品",
    });
    const canonical = Array.from({ length: 16 }, (_, i) => productDisplay(`SKU-${1001 + i}`));
    expect(canonical.every((item) => item.name !== "未命名商品" && item.spec !== "规格待补充")).toBe(true);
    expect(productDisplay("SKU-9999", "合成商品 SKU-9999")).toMatchObject({
      name: "未命名商品",
      spec: "规格待补充",
      category: "其他商品",
      categoryKey: "other",
    });
    expect(productDisplay("SKU-9999", "折叠桌").name).toBe("折叠桌");
  });

  it("maps replenishment classes and sorts actionable SKUs first", () => {
    expect(replenishmentClassDisplay("STOCKOUT_RISK")).toEqual({ label: "断货风险", color: "red" });
    expect(replenishmentClassDisplay("PROMO_STOCK")).toEqual({ label: "促销备货", color: "gold" });
    expect(replenishmentClassDisplay("custom")).toEqual({ label: "custom", color: "default" });
    expect(promoUpliftSourceLabel("historical")).toBe("历史促销样本");
    expect(promoUpliftSourceLabel("policy_fallback")).toBe("策略兜底");
    expect(promoUpliftSourceLabel("other")).toBe("—");
    expect(inboundBatchStatusDisplay("ON_TIME")).toEqual({ label: "及时", color: "green" });
    expect(inboundBatchStatusDisplay("LATE")).toEqual({ label: "迟到", color: "red" });
    expect(inboundBatchStatusDisplay("OVERDUE")).toEqual({ label: "逾期未到", color: "orange" });
    expect(inboundBatchStatusDisplay("MISMATCH")).toEqual({ label: "数据不一致", color: "red" });
    expect(inboundBatchStatusDisplay("OTHER")).toEqual({ label: "OTHER", color: "default" });
    expect(receiptInspectionDisplay("PASSED")).toEqual({ label: "质检合格", color: "green" });
    expect(receiptInspectionDisplay("PARTIAL")).toEqual({ label: "部分合格", color: "orange" });
    expect(receiptInspectionDisplay("PENDING")).toEqual({ label: "待检", color: "gold" });
    expect(receiptInspectionDisplay("FAILED")).toEqual({ label: "质检不合格", color: "red" });
    expect(receiptInspectionDisplay("OTHER")).toEqual({ label: "OTHER", color: "default" });
    expect(supplyBlockReasonLabel("RECEIVING_DISCREPANCY")).toBe("收货数量差异");
    expect(supplyBlockReasonLabel("PENDING_INSPECTION")).toBe("待检未完成");
    expect(supplyBlockReasonLabel("QUALITY_DISCREPANCY")).toBe("质检差异");
    expect(supplyBlockReasonLabel("OTHER")).toBe("OTHER");
    expect(receiptBlockReasonText(["RECEIVING_DISCREPANCY", "QUALITY_DISCREPANCY"])).toBe("收货数量差异、质检差异");
    expect(receiptBlockReasonText(["QUALITY_DISCREPANCY"])).toBe("质检差异");
    expect(receiptBlockReasonText([])).toBe("—");

    const rows = [
      { sku_id: "SKU-1015", classification: "SLOW_MOVING", suggested_qty: 0, order_urgent: false, coverage_days: null },
      { sku_id: "SKU-1013", classification: "HEALTHY", suggested_qty: 0, order_urgent: false, coverage_days: 25 },
      { sku_id: "SKU-1005", classification: "PROMO_STOCK", suggested_qty: 10, order_urgent: false, coverage_days: 19 },
      { sku_id: "SKU-1001", classification: "STOCKOUT_RISK", suggested_qty: 40, order_urgent: true, coverage_days: 6 },
      { sku_id: "SKU-1009", classification: "REGULAR", suggested_qty: 20, order_urgent: false, coverage_days: 15 },
    ];
    expect(sortReplenishmentLines(rows).map((r) => r.sku_id)).toEqual([
      "SKU-1001", "SKU-1005", "SKU-1009", "SKU-1013", "SKU-1015",
    ]);
  });

  it("filters replenishment lines by risk shortcut and classification", () => {
    const rows = [
      {
        sku_id: "SKU-1001", classification: "STOCKOUT_RISK", suggested_qty: 40,
        supply_blocked: false, order_urgent: true,
        supply_warnings: [{ code: "LATE_IN_TRANSIT" }],
      },
      {
        sku_id: "SKU-1002", classification: "STOCKOUT_RISK", suggested_qty: 0,
        supply_blocked: true, order_urgent: false,
        supply_warnings: [{ code: "PENDING_INSPECTION" }],
      },
      {
        sku_id: "SKU-1003", classification: "HEALTHY", suggested_qty: 0,
        supply_blocked: false, order_urgent: false,
        supply_warnings: [{ code: "ARRIVAL_AFTER_STOCKOUT" }],
      },
      {
        sku_id: "SKU-1004", classification: "PROMO_STOCK", suggested_qty: 10,
        supply_blocked: false, order_urgent: false,
        supply_warnings: [],
      },
    ];
    expect(filterReplenishmentLines(rows, "all").map((r) => r.sku_id)).toEqual([
      "SKU-1001", "SKU-1002", "SKU-1003", "SKU-1004",
    ]);
    expect(filterReplenishmentLines(rows, "suggested").map((r) => r.sku_id)).toEqual(["SKU-1001", "SKU-1004"]);
    expect(filterReplenishmentLines(rows, "urgent").map((r) => r.sku_id)).toEqual(["SKU-1001"]);
    expect(filterReplenishmentLines(rows, "blocked").map((r) => r.sku_id)).toEqual(["SKU-1002"]);
    expect(filterReplenishmentLines(rows, "transit").map((r) => r.sku_id)).toEqual(["SKU-1001", "SKU-1002"]);
    expect(filterReplenishmentLines(rows, "HEALTHY").map((r) => r.sku_id)).toEqual(["SKU-1003"]);
    expect(filterReplenishmentLines(rows, "unknown")).toEqual([]);
  });

  it("sorts nullable dates with missing dates last and shortens policy versions", () => {
    expect(["2027-01-05", null, "2026-12-31"].sort(compareNullableDateAsc)).toEqual([
      "2026-12-31", "2027-01-05", null,
    ]);
    expect(compareNullableDateAsc(undefined, "2026-12-31")).toBeGreaterThan(0);
    expect(compareNullableDateAsc("2026-12-31", null)).toBeLessThan(0);
    expect(shortPolicyVersion("SP-2027-03-v4")).toBe("v4");
    expect(shortPolicyVersion("CUSTOM-V12.3")).toBe("v12.3");
    expect(shortPolicyVersion("draft")).toBe("draft");
  });

  it("separates demand expiry, replan-required drift and apply-window expiry", () => {
    const now = Date.parse("2026-12-31T10:00:00Z");
    const future = "2099-01-01T00:00:00Z";
    const past = "2000-01-01T00:00:00Z";
    const pending = {
      status: "PENDING", change_status: "PENDING_GATE", expires_at: future, apply_expires_at: null,
      demand_valid_until: past, validity_state: "EXPIRED", expired_reason: "PROPOSAL_EXPIRED",
    };
    expect(approvalExpired(pending, now)).toBe(true);
    expect(approvalBucket(pending, now)).toBe("closed");
    expect(approvalStatusDisplay(pending)).toEqual({ label: "需求已过期", color: "default" });

    const valid = {
      status: "PENDING", change_status: "PENDING_GATE", expires_at: future, apply_expires_at: null,
      demand_valid_until: future, validity_state: "VALID", expired_reason: null,
    };
    expect(approvalExpired(valid, now)).toBe(false);
    expect(approvalBucket(valid, now)).toBe("pending");
    expect(approvalStatusDisplay(valid)).toEqual({ label: "待审批", color: "orange" });

    const drift = {
      status: "EXPIRED", change_status: "EXPIRED", expires_at: future, apply_expires_at: null,
      demand_valid_until: future, validity_state: "REPLAN_REQUIRED", expired_reason: "REPLAN_REQUIRED",
    };
    expect(approvalExpired(drift, now)).toBe(true);
    expect(approvalStatusDisplay(drift)).toEqual({ label: "需重新计算", color: "default" });

    const applied = {
      status: "APPROVED", change_status: "APPLIED", expires_at: past, apply_expires_at: past,
      demand_valid_until: past, validity_state: "EXPIRED", expired_reason: "PROPOSAL_EXPIRED",
    };
    expect(approvalExpired(applied, now)).toBe(false);
    expect(approvalStatusDisplay(applied)).toEqual({ label: "已执行", color: "green" });
  });

  it("formats procurement currency, rates and arrival status", () => {
    expect(formatCurrencyCents(123456, "USD")).toBe("$1,234.56");
    expect(formatCurrencyCents(123456, "CNY")).toBe("¥1,234.56");
    expect(formatCurrencyCents(123456, "EUR")).toBe("EUR 1,234.56");
    expect(formatCurrencyCents(null, "USD")).toBe("—");
    expect(formatRateBps(6667)).toBe("66.7%");
    expect(formatRateBps(10000)).toBe("100.0%");
    expect(formatRateBps(null)).toBe("—");
    expect(procurementArrivalDisplay("ORDERED")).toEqual({ label: "待收货", color: "default" });
    expect(procurementArrivalDisplay("PARTIAL_RECEIVED")).toEqual({ label: "部分到货", color: "orange" });
    expect(procurementArrivalDisplay("RECEIVED")).toEqual({ label: "已到齐", color: "green" });
    expect(procurementReasonText(["SHORT_RECEIVED", "OVER_RECEIVED", "QUALITY_DISCREPANCY"])).toBe("短收、超收、质检差异");
    expect(procurementReasonText([])).toBe("—");
  });

  it("presents execution preview states, scope, validity, budget and supplier risk with text labels", () => {
    expect(executionPreviewStatusDisplay({ execution_ready: true, blocking_reasons: [] })).toEqual({ label: "可执行", color: "green" });
    expect(executionPreviewStatusDisplay({
      execution_ready: false, blocking_reasons: [{ code: "REPLAN_REQUIRED", message: "计划已变化" }],
    })).toEqual({ label: "需重新计算", color: "orange" });
    expect(executionPreviewStatusDisplay({
      execution_ready: false, blocking_reasons: [{ code: "GATE_NOT_APPROVED", message: "待审批" }],
    })).toEqual({ label: "待人工审批", color: "orange" });
    expect(executionPreviewStatusDisplay({
      execution_ready: false, blocking_reasons: [{ code: "PROPOSAL_EXPIRED", message: "需求已过期" }],
    })).toEqual({ label: "已过期", color: "gold" });
    expect(executionPreviewStatusDisplay({
      execution_ready: false, blocking_reasons: [{ code: "APPROVAL_MISMATCH", message: "范围不一致" }],
    })).toEqual({ label: "暂不可执行", color: "red" });
    expect(previewValidityDisplay("VALID")).toEqual({ label: "有效", color: "green" });
    expect(previewValidityDisplay("EXPIRED")).toEqual({ label: "已过期", color: "gold" });
    expect(previewValidityDisplay("REPLAN_REQUIRED")).toEqual({ label: "需重新计算", color: "orange" });
    expect(previewScopeBasisLabel("GATE_DECISION")).toBe("按审批决策批准范围");
    expect(previewScopeBasisLabel("REQUESTED_ALL")).toBe("按申请全部明细（待审批）");
    expect(previewScopeBasisLabel("CUSTOM")).toBe("CUSTOM");
    expect(previewRemainingText(900)).toBe("剩余 15 分钟");
    expect(previewRemainingText(89)).toBe("剩余 1 分 29 秒");
    expect(previewRemainingText(30)).toBe("剩余不足 1 分钟");
    expect(previewRemainingText(0)).toBe("已过期");
    expect(previewRemainingText(null)).toBe("未设置截止时间");
    expect(previewBudgetLabel({ budget_cents: 500000, budget_ok: true })).toEqual({ label: "预算内", color: "green" });
    expect(previewBudgetLabel({ budget_cents: 500000, budget_ok: false })).toEqual({ label: "超预算", color: "red" });
    expect(previewBudgetLabel({ budget_cents: null, budget_ok: null })).toEqual({ label: "预算口径不可用", color: "default" });
    expect(previewSupplierRiskDisplay("SCORED")).toEqual({ label: "已评分", color: "green" });
    expect(previewSupplierRiskDisplay("INSUFFICIENT_SAMPLE")).toEqual({ label: "样本不足 · 不评分", color: "gold" });
    expect(previewSupplierRiskDisplay("INSUFFICIENT_TIMING")).toEqual({ label: "缺少时间戳 · 不评分", color: "gold" });
    expect(previewSupplierRiskDisplay("NOT_FOUND")).toEqual({ label: "无评分卡 · 不评分", color: "default" });
    expect(previewPlanChangeLabel("CHANGED")).toEqual({ label: "有变化", color: "orange" });
    expect(previewPlanChangeLabel("ADDED")).toEqual({ label: "新增", color: "blue" });
    expect(previewPlanChangeLabel("REMOVED")).toEqual({ label: "移除", color: "red" });
    expect(previewPlanChangeLabel("UNCHANGED")).toEqual({ label: "无变化", color: "default" });
  });

  it("adds the replenishment-planning scene guide without changing legacy scene labels", () => {
    expect(sceneLabel("REPLENISHMENT_PLAN")).toBe("补货规划");
    expect(sceneLabel("REPLENISHMENT")).toBe("补货建议");
    const guide = analysisSceneGuide("REPLENISHMENT_PLAN");
    expect(guide.summary).toContain("v5");
    expect(guide.summary).toContain("供应商履约");
    expect(guide.summary).toContain("只读");
    expect(guide.examples).toHaveLength(2);
    expect(guide.examples.every((item) => item.question.includes("{warehouse}"))).toBe(true);
    expect(analysisQuestionFeedback("REPLENISHMENT_PLAN", "请为 WH-US-01 做一份补货规划，结合供应商履约风险")).toBeNull();
  });

  it("maps M22 product selection labels, basis, gaps and scene guide", () => {
    expect(formatBps(3450)).toBe("34.50%");
    expect(formatBps(-125)).toBe("-1.25%");
    expect(formatBps(null)).toBe("—");
    expect(selectionRecommendationDisplay("PRIORITIZE")).toEqual({ label: "优先考虑", color: "green" });
    expect(selectionRecommendationDisplay("TEST")).toEqual({ label: "小范围测试", color: "blue" });
    expect(selectionRecommendationDisplay("WATCH")).toEqual({ label: "持续观察", color: "gold" });
    expect(selectionRecommendationDisplay("AVOID")).toEqual({ label: "暂不推荐", color: "red" });
    expect(selectionRecommendationDisplay("INCOMPLETE")).toEqual({ label: "数据不足", color: "default" });
    expect(selectionRecommendationDisplay("UNKNOWN")).toEqual({ label: "UNKNOWN", color: "default" });
    expect(selectionDimensionLabel("demand")).toBe("需求");
    expect(selectionDimensionLabel("risk")).toBe("售后");
    expect(selectionDimensionLabel("other")).toBe("other");
    expect(selectionPriceBasisLabel("OWN_WINDOW_NET_AVG")).toBe("近窗口自有净均价");
    expect(selectionPriceBasisLabel("MARKET_SNAPSHOT")).toBe("演示市场快照价");
    expect(selectionCostBasisLabel("SUPPLY_SKU_UNIT_COST")).toBe("库存快照 SKU 单位成本");
    expect(selectionCostBasisLabel("MARKET_ESTIMATED_LANDED_COST")).toBe("演示快照估算到岸成本");
    expect(selectionGapLabel("MISSING_UNIT_COST: 缺少成本")).toBe("缺少单位成本");
    expect(selectionGapLabel("MISSING_SKU_UNIT_COST: 匹配 SKU 缺少成本")).toBe("缺少单位成本");
    expect(selectionGapLabel("MISSING_REFERENCE_PRICE")).toBe("缺少有效参考价");
    expect(selectionGapLabel("MISSING_ESTIMATED_LANDED_COST")).toBe("缺少估算到岸成本");
    expect(selectionGapLabel("NO_SALES_IN_WINDOW")).toBe("窗口内无销量");
    expect(selectionGapLabel("SKU_NOT_IN_WAREHOUSE: 未匹配")).toBe("候选 SKU 不在当前仓库");
    expect(selectionGapLabel("NO_OWN_SALES_REVIEW_PROXY: 无自有销量")).toBe("缺少自有销量（用评论数代理）");
    expect(selectionGapLabel("NO_AFTERSALES_SAMPLE: 无样本")).toBe("缺少售后样本");
    expect(selectionGapLabel("SUPPLY_SCORECARD_INSUFFICIENT: 供应商 SUP-01")).toBe("供应商评分样本不足");
    expect(selectionGapLabel("SUPPLY_SCORECARD_UNAVAILABLE: 无评分历史")).toBe("供应商评分不可用");
    expect(selectionGapDetail("SUPPLY_SCORECARD_INSUFFICIENT: 供应商 SUP-01 评分卡状态 INSUFFICIENT_SAMPLE，不填补分数"))
      .toBe("供应商 SUP-01 评分卡状态 样本不足，不填补分数");
    expect(selectionGapDetail("NO_OWN_SALES_REVIEW_PROXY: 无自有销量，使用市场评论数代理"))
      .toBe("无自有销量，使用市场评论数代理");
    expect(selectionGapDetail("NO_SALES_IN_WINDOW")).toBe("");
    expect(supplierScorecardStatusLabel("SCORED")).toBe("已评分");
    expect(supplierScorecardStatusLabel("INSUFFICIENT_SAMPLE")).toBe("样本不足");
    expect(supplierScorecardStatusLabel("INSUFFICIENT_TIMING")).toBe("履约时间样本不足");
    expect(supplierScorecardStatusLabel("NO_SCORECARD")).toBe("无评分记录");
    expect(supplierScorecardStatusLabel("NO_MATCHED_SKU")).toBe("未匹配 SKU");
    expect(supplierScorecardStatusLabel(null)).toBe("—");
    expect(snapshotSourceTypeLabel("DEMO_PUBLIC_SNAPSHOT")).toBe("合成演示市场快照");
    expect(snapshotSourceTypeLabel("DEMO_OWN_PRODUCT_PROFILE")).toBe("合成演示自有商品档案");
    expect(snapshotSourceTypeLabel("OTHER")).toBe("OTHER");
    expect(citationSourceTypeLabel("sku")).toBe("商品档案");
    expect(citationSourceTypeLabel("snapshot")).toBe("库存与市场快照");
    expect(citationSourceTypeLabel("DOC-SUP-T1")).toBe("政策与文档");
    expect(citationSourceTypeLabel("supply_policy")).toBe("供应策略");
    expect(citationSourceTypeLabel("sql")).toBe("查询血缘");
    expect(selectionRecommendationSummary({ PRIORITIZE: 2, TEST: 1, WATCH: 0, AVOID: 1, INCOMPLETE: 3 }))
      .toBe("优先考虑 2 · 小范围测试 1 · 暂不推荐 1 · 数据不足 3");
    expect(selectionRecommendationSummary({})).toBe("暂无候选");

    expect(sceneLabel("PRODUCT_SELECTION")).toBe("选品评估");
    const guide = analysisSceneGuide("PRODUCT_SELECTION");
    expect(guide.summary).toContain("演示市场快照");
    expect(guide.summary).toContain("只输出评估建议");
    expect(guide.summary).toContain("不补货");
    expect(guide.tip).toContain("只建议不改商品");
    expect(guide.examples).toHaveLength(2);
    expect(guide.examples.every((item) => item.question.includes("{warehouse}"))).toBe(true);
    expect(analysisQuestionFeedback("PRODUCT_SELECTION", "WH-US-01 的选品评估结果是什么？请说明候选档位和数据缺口")).toBeNull();
    expect(analysisQuestionFeedback("REPLENISHMENT", "WH-US-01 有哪些新品机会？")?.suggestedScene).toBe("PRODUCT_SELECTION");
  });

  it("maps M23 competitor diff labels, priorities, gaps and scene guide", () => {
    expect(competitorPositioningDisplay("PREMIUM")).toEqual({ label: "高于竞品中位价", color: "orange" });
    expect(competitorPositioningDisplay("PARITY")).toEqual({ label: "与竞品中位价接近", color: "blue" });
    expect(competitorPositioningDisplay("VALUE")).toEqual({ label: "低于竞品中位价", color: "green" });
    expect(competitorPositioningDisplay("UNKNOWN")).toEqual({ label: "数据不足", color: "default" });
    expect(competitorPositioningDisplay("OTHER")).toEqual({ label: "OTHER", color: "default" });
    expect(competitorSuggestionLabel("CONFIRM_MATCH")).toBe("确认匹配");
    expect(competitorSuggestionLabel("PRICE_REVIEW")).toBe("评估价格响应");
    expect(competitorSuggestionLabel("PRICE_ADVANTAGE")).toBe("保持价格优势");
    expect(competitorSuggestionLabel("MARGIN_GUARD")).toBe("守住毛利安全线");
    expect(competitorSuggestionLabel("PROMO_CHECK")).toBe("核对竞品促销");
    expect(competitorSuggestionLabel("REVIEW_BENCHMARK")).toBe("参考口碑基线");
    expect(competitorSuggestionLabel("SELLING_POINT_TEST")).toBe("测试竞品侧重卖点");
    expect(competitorSuggestionLabel("SELLING_POINT_AMPLIFY")).toBe("放大自有独有卖点");
    expect(competitorSuggestionLabel("OTHER_CODE")).toBe("OTHER_CODE");
    expect(competitorPriorityDisplay("HIGH")).toEqual({ label: "高优先级", color: "red" });
    expect(competitorPriorityDisplay("MEDIUM")).toEqual({ label: "中优先级", color: "orange" });
    expect(competitorPriorityDisplay("LOW")).toEqual({ label: "低优先级", color: "default" });
    expect(competitorMatchStatusDisplay("CONFIRMED")).toEqual({ label: "已确认匹配", color: "green" });
    expect(competitorMatchStatusDisplay("NEEDS_CONFIRMATION")).toEqual({ label: "待人工确认", color: "orange" });
    expect(competitorMatchStatusDisplay("UNMATCHED")).toEqual({ label: "未匹配", color: "default" });
    expect(competitorGapLabel("NO_CONFIRMED_OFFER: 仅有低置信度匹配")).toBe("无已确认竞品");
    expect(competitorGapLabel("MISSING_OWN_SALES_PRICE: 无销量")).toBe("缺少我方参考价");
    expect(competitorGapLabel("MISSING_SKU_UNIT_COST: 缺少成本")).toBe("缺少单位成本");
    expect(competitorGapLabel("MISSING_OWN_SELLING_POINTS: 无档案")).toBe("缺少自有卖点档案");
    expect(competitorGapLabel("RATING_BASELINE_MISSING: 缺评分")).toBe("缺少我方评分基线");
    expect(competitorGapLabel("NO_CONFIRMED_SELLING_POINTS: 无卖点")).toBe("竞品缺少卖点");
    expect(competitorSuggestionSummary({ CONFIRM_MATCH: 2, PRICE_REVIEW: 6, MARGIN_GUARD: 0, REVIEW_BENCHMARK: 8 }))
      .toBe("确认匹配 2 · 评估价格响应 6 · 参考口碑基线 8");
    expect(competitorSuggestionSummary({})).toBe("暂无建议");
    expect(competitorPrioritySummary({ HIGH: 2, MEDIUM: 7, LOW: 19 })).toBe("高优先级 2 · 中优先级 7 · 低优先级 19");

    expect(sceneLabel("COMPETITOR_DIFF")).toBe("竞品差异");
    const guide = analysisSceneGuide("COMPETITOR_DIFF");
    expect(guide.summary).toContain("演示市场快照");
    expect(guide.summary).toContain("人工确认");
    expect(guide.summary).toContain("不自动改价");
    expect(guide.tip).toContain("非真实抓取");
    expect(guide.examples).toHaveLength(2);
    expect(guide.examples.every((item) => item.question.includes("{warehouse}"))).toBe(true);
    expect(analysisQuestionFeedback("COMPETITOR_DIFF", "WH-US-01 的竞品差异和调整建议是什么？")).toBeNull();
    expect(analysisQuestionFeedback("REPLENISHMENT", "WH-US-01 的竞品对比结果如何？")?.suggestedScene).toBe("COMPETITOR_DIFF");
  });

  it("builds replenishment supplier risk hints only from real procurement counts", () => {
    const summary = {
      po_total: 4, ordered_count: 1, partial_received_count: 1, received_count: 2,
      open_order_count: 2, overdue_po_count: 2, qc_exception_po_count: 1, qty_discrepancy_po_count: 1,
      unlinked_receipt_count: 0, open_order_amount_cents: 0, ordered_qty_total: 0, received_qty_total: 0,
      in_transit_batch_count: 0, in_transit_qty_total: 0, supplier_count: 2, scored_supplier_count: 0,
      insufficient_supplier_count: 1, insufficient_timing_supplier_count: 1, completed_po_count: 0,
      on_time_po_count: 0, late_po_count: 0, timing_unknown_po_count: 0, on_time_rate_bps: null,
    };
    expect(procurementSupplierRiskItems(summary)).toEqual([
      "逾期未到齐 2 单", "质检异常 1 单", "样本不足暂不评分 1 家", "缺少时间戳 1 家",
    ]);
    expect(procurementSupplierRiskItems({
      ...summary,
      overdue_po_count: 0, qc_exception_po_count: 0, insufficient_supplier_count: 0, insufficient_timing_supplier_count: 0,
    })).toEqual([]);
  });

  it("translates analysis run events into readable business progress without exposing raw event codes", () => {
    expect(modeDescription("rule")).toContain("不调用大模型");
    expect(modeDescription("live")).toContain("真实模型");
    expect(modeDescription("other")).toBe("");

    const events: RunEvent[] = [
      { id: 929, seq: 1, kind: "run.started", at: "2026-12-31T13:32:31", payload: { scene: "GRAPH", warehouse_id: "WH-US-01" } },
      { id: 930, seq: 2, kind: "agent.started", at: "2026-12-31T13:32:31", payload: { role: "coordinator" } },
      { id: 931, seq: 3, kind: "agent.completed", at: "2026-12-31T13:32:34", payload: { role: "coordinator", status: "COMPLETED" } },
      { id: 932, seq: 4, kind: "review_result", at: "2026-12-31T13:32:34", payload: { verdict: "PASS" } },
      { id: 933, seq: 5, kind: "evidence.recorded", at: "2026-12-31T13:32:34", payload: { artifact_count: 1, artifact_ids: ["ART-1"] } },
      { id: 934, seq: 6, kind: "agent.completed", at: "2026-12-31T13:32:34", payload: { role: "coordinator", status: "COMPLETED" } },
      { id: 935, seq: 7, kind: "agent.completed", at: "2026-12-31T13:32:34", payload: { role: "evidence", status: "COMPLETED" } },
      { id: 938, seq: 10, kind: "run.completed", at: "2026-12-31T13:32:34", payload: { status: "COMPLETED", verdict: "PASS", report_id: "RPT-1" } },
    ];
    const timeline = buildBusinessTimeline(events);
    expect(timeline.map((item) => item.title)).toEqual([
      "开始分析",
      "协调者开始分派任务",
      "协调者完成调度",
      "质量复核通过",
      "已记录分析证据",
      "证据检索完成",
      "分析完成",
    ]);
    expect(timeline[0].detail).toBe("场景：图关系查询 · 仓库：WH-US-01");
    expect(timeline[1].statusLabel).toBe("已开始");
    expect(timeline[2].eventCount).toBe(2);
    expect(timeline[2].seqEnd).toBe(6);
    expect(timeline[2].detail).toContain("共记录 2 次完成情况");
    expect(timeline[4].detail).toContain("共记录 1 项证据");
    expect(timeline[6].detail).toContain("已生成分析报告");
    expect(timeline.map((item) => `${item.title}${item.detail}`).join(" ")).not.toMatch(/run\.|agent\.|artifact_count|verdict|scene=/);

    expect(summarizeEventBusiness({ seq: 1, kind: "run.failed", payload: {} })).toMatchObject({
      title: "分析失败",
      tone: "danger",
    });
    expect(summarizeEventBusiness({ seq: 1, kind: "run.completed", payload: { status: "DEGRADED" } })).toMatchObject({
      title: "分析完成（降级结果）",
      tone: "warning",
    });
    expect(summarizeEventBusiness({ seq: 1, kind: "custom.event", payload: {} })).toMatchObject({
      title: "处理步骤已更新",
      tone: "neutral",
    });
    expect(summarizeEventBusiness({
      seq: 1, kind: "agent.started", payload: { role: "replenishment", scene: "COMPETITOR_DIFF" },
    })).toMatchObject({ title: "竞品分析开始处理" });
    expect(buildBusinessTimeline([{
      seq: 1, kind: "agent.completed", payload: { role: "replenishment", status: "COMPLETED" },
    }], "COMPETITOR_DIFF")[0]).toMatchObject({ title: "竞品分析完成", statusLabel: "已完成" });
    expect(buildBusinessTimeline([{
      seq: 1, kind: "agent.completed", payload: { role: "replenishment", status: "COMPLETED" },
    }], "PRODUCT_SELECTION")[0]).toMatchObject({ title: "选品分析完成", statusLabel: "已完成" });
  });

  it("translates raw report enums into business wording while keeping identifiers", () => {
    expect(reportBusinessText("候选 OFR-US-009 档位 PRIORITIZE，匹配 SKU-1005，总分 83。"))
      .toBe("候选 OFR-US-009 档位 优先考虑，匹配 SKU-1005，总分 83。");
    expect(reportBusinessText("SKU-1001 分类 STOCKOUT_RISK，建议补货 30 件，运输 air，预计成本 36000 分。"))
      .toContain("断货风险");
    expect(reportBusinessText("SKU-1001 分类 STOCKOUT_RISK，建议补货 30 件，运输 air，预计成本 36000 分。"))
      .toContain("运输方式：空运");
    expect(reportBusinessText("inventory_available_total=480.00 qty。")).toBe("可用库存总数=480.00 件。");
    expect(reportBusinessText("建议数量在 SP-2027-04-v5 窗口内有效。")).toBe("建议数量在 策略 v5 窗口内有效。");
    expect(reportBusinessText("SKU SKU-1001 保持原样。")).toBe("SKU SKU-1001 保持原样。");
    expect(reportBusinessText(null)).toBe("");
    expect(productCategoryLabel("electronics")).toBe("3C 配件");
    expect(productCategoryLabel("HOME_STORAGE")).toBe("家居收纳");
    expect(productCategoryLabel("final_sale")).toBe("清仓款");
    expect(productCategoryLabel("standard")).toBe("标准款");
    expect(productCategoryLabel("自定义品类")).toBe("自定义品类");
    expect(productCategoryLabel(null)).toBe("");
  });

  it("distinguishes completed-run stream closure from connection failures", () => {
    const base = {
      connected: false, reconnecting: false, ended: true, error: null, eventCount: 10, live: true,
    };
    const done = timelineStreamStatusDisplay({ ...base, taskStatus: "COMPLETED" });
    expect(done).toEqual({ label: "分析已完成", color: "green", summary: "共收到 10 条处理记录" });
    expect(JSON.stringify(done)).not.toContain("未连接");
    expect(timelineStreamStatusDisplay({ ...base, taskStatus: "FAILED" })).toMatchObject({
      label: "分析未完成", color: "red",
    });
    expect(timelineStreamStatusDisplay({ ...base, taskStatus: "RUNNING", ended: false, connected: true })).toMatchObject({
      label: "实时更新中", color: "blue",
    });
    expect(timelineStreamStatusDisplay({ ...base, taskStatus: "RUNNING", ended: false, reconnecting: true })).toMatchObject({
      label: "连接中断，正在重试…", color: "orange",
    });
    expect(timelineStreamStatusDisplay({ ...base, taskStatus: "RUNNING", ended: false, error: "network" })).toMatchObject({
      label: "实时进度获取失败", color: "red",
    });
    expect(timelineStreamStatusDisplay({ ...base, taskStatus: "RUNNING", ended: false })).toMatchObject({
      label: "正在连接实时进度…",
    });
  });

  it("explains selection tiers and translates raw selection reason codes", () => {
    const prioritize = {
      recommendation: "PRIORITIZE",
      score_total: 83,
      margin_rate_bps: 7736,
      score_breakdown: { demand: 80, competition: 75, margin: 90, supply: null, risk: 90 },
    };
    expect(selectionRecommendationReason(prioritize)).toContain("命中「优先考虑」");
    expect(selectionRecommendationReason(prioritize)).toContain("75");
    expect(selectionRecommendationReason(prioritize)).toContain("60");
    expect(selectionReasonSummary(prioritize)).toBe("综合 83 ≥ 75 · 利润 90 ≥ 60 · 毛利率 77.36%");
    expect(selectionDimensionSummary(prioritize)).toBe("需求 80 · 竞争 75 · 利润 90 · 供应 未评分 · 售后 90");

    expect(selectionRecommendationReason({
      recommendation: "TEST", score_total: 74, margin_rate_bps: 6000, score_breakdown: { margin: 70 },
    })).toContain("命中「小范围测试」");
    expect(selectionReasonSummary({
      recommendation: "TEST", score_total: 74, margin_rate_bps: 6000, score_breakdown: { margin: 70 },
    })).toBe("综合 74 ≥ 60 · 利润 70 ≥ 45 · 毛利率 60.00%");
    expect(selectionRecommendationReason({
      recommendation: "WATCH", score_total: 58, margin_rate_bps: 4000, score_breakdown: { margin: 60 },
    })).toContain("命中「持续观察」");
    expect(selectionRecommendationReason({
      recommendation: "AVOID", score_total: 80, margin_rate_bps: 1500, score_breakdown: { margin: 90 },
    })).toContain("低于 20% 门槛");
    expect(selectionReasonSummary({
      recommendation: "AVOID", score_total: 80, margin_rate_bps: 1500, score_breakdown: { margin: 90 },
    })).toBe("毛利率 15.00% 低于 20% 门槛");
    expect(selectionRecommendationReason({
      recommendation: "INCOMPLETE", score_total: null, margin_rate_bps: null, score_breakdown: { margin: null },
    })).toContain("数据不足");
    expect(selectionReasonSummary({
      recommendation: "INCOMPLETE", score_total: null, margin_rate_bps: null, score_breakdown: { margin: null },
    })).toBe("关键字段缺失，暂不评分");

    const reason = selectionReasonText(
      "利润：参考价 5257 分（OWN_WINDOW_NET_AVG）/ 成本 1200 分（SUPPLY_SKU_UNIT_COST），估算毛利率 77.17%，得 90 分",
    );
    expect(reason).toContain("参考价 $52.57（近窗口自有净均价）");
    expect(reason).toContain("成本 $12.00（库存快照单位成本）");
    expect(reason).not.toMatch(/OWN_WINDOW_NET_AVG|SUPPLY_SKU_UNIT_COST/);
    expect(selectionReasonText("竞争：同仓库同品类（electronics）演示 offer 数 5 条，得 55 分")).toContain("（3C 配件）");
    expect(selectionReasonText("供应：供应商 SUP-01 评分卡 INSUFFICIENT_SAMPLE，不评分")).toContain("样本不足");
    expect(selectionReasonText("供应：准时率 9200 bps，得 90 分")).toContain("准时率 92.00%");
    expect(selectionReasonText(null)).toBe("");
  });

  it("summarizes why competitor offers match and what the core differences are", () => {
    expect(signedBpsText(1431)).toBe("+14.31%");
    expect(signedBpsText(-500)).toBe("-5.00%");
    expect(signedBpsText(null)).toBe("—");

    const confirmedOffer = {
      offer_id: "OFR-US-001", competitor_name: "合成竞品甲", platform_label: "演示平台A", match_confidence: 0.94,
    };
    const pendingOffer = { offer_id: "OFR-US-002", match_confidence: 0.58 };
    const matchInput = { confirmed_offers: [confirmedOffer], pending_match_offers: [pendingOffer] };
    const summary = competitorMatchSummary(matchInput, 0.75);
    expect(summary.headline).toBe("已确认 1 条 · 最高置信度 0.94 · 待确认 1 条");
    expect(summary.detail).toBe("合成竞品甲 · 演示平台A · OFR-US-001 · 0.94 ≥ 0.75");
    const lines = competitorMatchReasonLines(matchInput, 0.75);
    expect(lines[0]).toContain("≥ 0.75");
    expect(lines[0]).toContain("不重算");
    expect(lines[0]).toContain("不抓取真实竞品内部信息");
    expect(lines[1]).toContain("OFR-US-001");
    expect(lines[2]).toContain("OFR-US-002");
    expect(lines[2]).toContain("低于阈值 0.75");

    const pendingOnly = competitorMatchSummary({
      confirmed_offers: [], pending_match_offers: [pendingOffer],
    }, 0.75);
    expect(pendingOnly.headline).toContain("暂无已确认竞品");
    expect(pendingOnly.detail).toContain("低于阈值 0.75");

    const core = competitorCoreDiff({
      own_reference_price_cents: 5257,
      own_reference_price_basis: "OWN_WINDOW_NET_AVG",
      positioning: "PREMIUM",
      price_comparison: {
        status: "OK", lowest_price_cents: 4599, highest_price_cents: 4599, median_price_cents: 4599,
        own_vs_lowest_bps: 1431, own_vs_median_bps: 1431,
      },
      review_comparison: {
        status: "OK", average_rating_x100: 460, total_review_count: 1280, own_rating_available: false,
      },
      selling_point_comparison: {
        status: "OK",
        own_selling_points: ["30L 容量", "可折叠省空间", "防尘盖"],
        competitor_points: [{ point: "加厚防尘", offer_count: 1, share_bps: 10000 }],
        common_points: ["30L 容量", "可折叠省空间"],
        unique_to_own: ["防尘盖"],
        competitor_exclusive_points: [{ point: "加厚防尘", offer_count: 1, share_bps: 10000 }],
      },
    });
    expect(core.price).toBe("较最低价 +14.31% · 较中位价 +14.31%");
    expect(core.review).toBe("均分 4.60 · 评论 1280 条（我方暂无同口径评分）");
    expect(core.sellingPoint).toBe("共有 2 · 我方独有 1 · 竞品侧重未覆盖 1");
    expect(core.sentence).toContain("高于竞品中位价");
    expect(core.sentence).toContain("加厚防尘");

    const noConfirmed = competitorCoreDiff({
      own_reference_price_cents: 5257,
      own_reference_price_basis: "OWN_WINDOW_NET_AVG",
      positioning: "UNKNOWN",
      price_comparison: {
        status: "NO_CONFIRMED_OFFER", lowest_price_cents: null, highest_price_cents: null,
        median_price_cents: null, own_vs_lowest_bps: null, own_vs_median_bps: null,
      },
      review_comparison: {
        status: "NO_CONFIRMED_OFFER", average_rating_x100: null, total_review_count: null, own_rating_available: false,
      },
      selling_point_comparison: {
        status: "NO_CONFIRMED_OFFER", own_selling_points: [], competitor_points: [],
        common_points: [], unique_to_own: [], competitor_exclusive_points: [],
      },
    });
    expect(noConfirmed.price).toBe("无已确认竞品");
    expect(noConfirmed.sentence).toContain("暂无法比较价格、评论与卖点");
  });

  it("maps report citation source types to business labels", () => {
    expect(citationSourceTypeLabel("market")).toBe("市场快照");
    expect(citationSourceTypeLabel("market_snapshot")).toBe("市场快照");
    expect(citationSourceTypeLabel("inventory")).toBe("库存快照");
    expect(citationSourceTypeLabel("operations")).toBe("经营数据");
    expect(citationSourceTypeLabel("supplier")).toBe("供应商评分卡");
    expect(citationSourceTypeLabel("own_profile")).toBe("自有卖点档案");
    expect(citationSourceTypeLabel("sql")).toBe("查询血缘");
  });
});