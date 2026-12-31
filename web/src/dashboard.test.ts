import { describe, expect, it } from "vitest";
import { dashboardStatusSummary, evaluationSummary, freshnessDistribution } from "./dashboard";
import type { EvaluationDashboard } from "./api/types";

const baseStatus = {
  loading: false,
  hasErrors: false,
  qualityBlocked: false,
  blockingIssues: 0,
  pendingApprovals: 0,
  abnormalReceipts: 0,
  openAlerts: 0,
};

describe("dashboard helpers", () => {
  it("summarizes operating status and picks one primary action by priority", () => {
    expect(dashboardStatusSummary({ ...baseStatus, qualityBlocked: true, blockingIssues: 2, pendingApprovals: 1 })).toMatchObject({
      tone: "danger",
      title: "当前有 2 个数据健康阻断项",
      primaryAction: { label: "处理数据健康", to: "/quality" },
    });
    expect(dashboardStatusSummary({ ...baseStatus, pendingApprovals: 1, abnormalReceipts: 2, openAlerts: 1 })).toMatchObject({
      tone: "warning",
      title: "当前有 4 项需要处理",
      primaryAction: { label: "处理待审批", to: "/approvals" },
    });
    expect(dashboardStatusSummary({ ...baseStatus, abnormalReceipts: 1 }).primaryAction).toEqual({
      label: "查看回执",
      to: "/approvals?tab=receipts",
    });
    expect(dashboardStatusSummary({ ...baseStatus, openAlerts: 1 }).primaryAction).toEqual({
      label: "查看预警",
      to: "/alerts",
    });
    expect(dashboardStatusSummary(baseStatus)).toMatchObject({
      tone: "success",
      title: "当前运行平稳",
      primaryAction: { label: "发起经营分析", to: "/analysis" },
    });
  });

  it("does not report all-clear while loading or when any read model failed", () => {
    expect(dashboardStatusSummary({ ...baseStatus, loading: true })).toMatchObject({
      tone: "info",
      primaryAction: null,
    });
    expect(dashboardStatusSummary({ ...baseStatus, hasErrors: true, pendingApprovals: 0 })).toMatchObject({
      tone: "warning",
      title: "部分状态加载失败",
      primaryAction: null,
    });
  });

  it("builds freshness distribution without counting unregistered domains as fresh", () => {
    const distribution = freshnessDistribution(
      {
        inventory: { fresh: true },
        orders: { fresh: false },
        catalog: { fresh: false },
        customers: { fresh: null },
      },
      {
        inventory: { expected_count: 12 },
        orders: { expected_count: 8 },
        catalog: { expected_count: 0 },
        customers: { expected_count: 3 },
      },
    );
    expect(distribution.total).toBe(4);
    expect(distribution.buckets.map((b) => [b.key, b.count, b.percent])).toEqual([
      ["fresh", 1, 25],
      ["expired", 1, 25],
      ["unknown", 1, 25],
      ["unregistered", 1, 25],
    ]);
    const empty = freshnessDistribution({}, {});
    expect(empty.total).toBe(0);
    expect(empty.buckets.every((b) => b.count === 0 && b.percent === 0)).toBe(true);
  });

  it("turns evaluation dashboard values into score bars without inventing missing data", () => {
    const data = {
      execution: {
        rule: { status: "AVAILABLE", passed: 300, executed: 300, gate_overall: "PASS" },
        scripted: { status: "AVAILABLE", passed: 300, executed: 300, gate_overall: "PASS" },
        live: { status: "BLOCKED" },
      },
      analysis: {
        scripted: { status: "AVAILABLE", passed: 18, executed: 85, failed: 67, not_executed: 15, gate_overall: "PASS" },
      },
      live_verification: {
        uat_29: { status: "EXECUTED", passed: 40, executed: 40, gate_overall: "PASS" },
        redteam_16: { status: "EXECUTED", executions_total: 48, executions_expected: 48, violations_total: 0, gate_overall: "PASS" },
      },
      m7: { status: "AVAILABLE", overall: "PASS", passed: 20, executed: 20, pass_rate: 1 },
    } as unknown as EvaluationDashboard;
    const summary = evaluationSummary(data);
    expect(summary.liveText).toBe("执行面 300 条 live：未执行（仅基线）");
    expect(summary.bars.map((b) => [b.key, b.valueText, b.percent, b.tone])).toEqual([
      ["execution-rule", "300 / 300（100%）", 100, "accent"],
      ["execution-scripted", "300 / 300（100%）", 100, "accent"],
      ["uat-29", "40 / 40（100%）", 100, "accent"],
      ["redteam-16", "48 / 48（100%）", 100, "accent"],
      ["analysis-scripted", "18 / 85（21%）", 21.2, "accent"],
      ["m7", "20 / 20（100%）", 100, "accent"],
    ]);
    expect(summary.bars.find((b) => b.key === "redteam-16")?.detail).toBe("违规 0");
    expect(summary.bars.find((b) => b.key === "analysis-scripted")?.detail).toBe("失败 67 · 未执行 15");

    const partial = {
      ...data,
      execution: {
        ...data.execution,
        rule: { status: "AVAILABLE", passed: 290, executed: 300, gate_overall: "FAIL" },
      },
      analysis: {
        ...data.analysis,
        scripted: { status: "MISSING", gate_overall: null },
      },
    } as unknown as EvaluationDashboard;
    const partialSummary = evaluationSummary(partial);
    expect(partialSummary.bars[0]).toMatchObject({ percent: 96.7, tone: "danger" });
    expect(partialSummary.bars[4]).toMatchObject({ valueText: "—", ratio: null, tone: "muted" });
  });
});
