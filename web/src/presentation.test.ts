import { describe, expect, it } from "vitest";
import {
  approvalBucket,
  approvalExpired,
  approvalStatusDisplay,
  compareNullableDateAsc,
  evaluationStatusDisplay,
  filterReplenishmentLines,
  formatMoneyCents,
  friendlyStatusLabel,
  inboundBatchStatusDisplay,
  productDisplay,
  promoUpliftSourceLabel,
  qualitySummary,
  receiptBlockReasonText,
  receiptInspectionDisplay,
  replenishmentClassDisplay,
  roleLabel,
  shortPolicyVersion,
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
    const future = "2026-12-31T12:00:00Z";
    const past = "2026-12-31T09:00:00Z";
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
});