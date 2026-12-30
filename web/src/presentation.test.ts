import { describe, expect, it } from "vitest";
import {
  evaluationStatusDisplay,
  formatMoneyCents,
  friendlyStatusLabel,
  inboundBatchStatusDisplay,
  promoUpliftSourceLabel,
  qualitySummary,
  receiptBlockReasonText,
  receiptInspectionDisplay,
  replenishmentClassDisplay,
  roleLabel,
  skipReasonLabel,
  sortReplenishmentLines,
  supplyBlockReasonLabel,
} from "./presentation";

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
});