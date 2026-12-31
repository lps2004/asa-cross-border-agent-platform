import type { EvaluationDashboard, QualityHealth } from "./api/types";

export type DashboardTone = "info" | "success" | "warning" | "danger";

export interface DashboardAction {
  label: string;
  to: string;
}

export interface DashboardStatusSummary {
  tone: DashboardTone;
  title: string;
  detail: string;
  primaryAction: DashboardAction | null;
}

export interface DashboardStatusInput {
  loading: boolean;
  hasErrors: boolean;
  qualityBlocked: boolean;
  blockingIssues: number;
  pendingApprovals: number;
  abnormalReceipts: number;
  openAlerts: number;
}

export function dashboardStatusSummary(input: DashboardStatusInput): DashboardStatusSummary {
  if (input.loading) {
    return {
      tone: "info",
      title: "正在汇总当前状态…",
      detail: "正在读取待审批、回执、预警与数据健康读模型。",
      primaryAction: null,
    };
  }
  if (input.hasErrors) {
    return {
      tone: "warning",
      title: "部分状态加载失败",
      detail: "以下仅汇总已成功加载的数据，失败项未按 0 处理。",
      primaryAction: null,
    };
  }
  const detail = `待审批 ${input.pendingApprovals} · 回执异常 ${input.abnormalReceipts} · 待处理预警 ${input.openAlerts}`;
  if (input.qualityBlocked || input.blockingIssues > 0) {
    return {
      tone: "danger",
      title: `当前有 ${input.blockingIssues} 个数据健康阻断项`,
      detail,
      primaryAction: { label: "处理数据健康", to: "/quality" },
    };
  }
  const attention = input.pendingApprovals + input.abnormalReceipts + input.openAlerts;
  if (attention > 0) {
    const primaryAction = input.pendingApprovals > 0
      ? { label: "处理待审批", to: "/approvals" }
      : input.abnormalReceipts > 0
        ? { label: "查看回执", to: "/approvals?tab=receipts" }
        : { label: "查看预警", to: "/alerts" };
    return {
      tone: "warning",
      title: `当前有 ${attention} 项需要处理`,
      detail,
      primaryAction,
    };
  }
  return {
    tone: "success",
    title: "当前运行平稳",
    detail: "无阻断 · 无待审批 · 无回执异常 · 无待处理预警",
    primaryAction: { label: "发起经营分析", to: "/analysis" },
  };
}

export type FreshnessKey = "fresh" | "expired" | "unknown" | "unregistered";

export interface FreshnessBucket {
  key: FreshnessKey;
  label: string;
  count: number;
  percent: number;
}

export interface FreshnessDistribution {
  total: number;
  buckets: FreshnessBucket[];
}

const FRESHNESS_LABELS: Record<FreshnessKey, string> = {
  fresh: "新鲜",
  expired: "过期",
  unknown: "未知",
  unregistered: "未登记",
};

const FRESHNESS_ORDER: FreshnessKey[] = ["fresh", "expired", "unknown", "unregistered"];

export function freshnessDistribution(
  freshness: QualityHealth["freshness"],
  coverage: QualityHealth["coverage"],
): FreshnessDistribution {
  const entries = freshness && typeof freshness === "object" ? Object.entries(freshness) : [];
  const coverageMap = coverage && typeof coverage === "object" && !Array.isArray(coverage)
    ? coverage as Record<string, unknown>
    : {};
  const counts: Record<FreshnessKey, number> = { fresh: 0, expired: 0, unknown: 0, unregistered: 0 };

  for (const [domain, item] of entries) {
    const coverageItem = coverageMap[domain];
    const expectedCount = coverageItem && typeof coverageItem === "object"
      ? Number((coverageItem as Record<string, unknown>).expected_count)
      : Number.NaN;
    let key: FreshnessKey;
    if (Number.isFinite(expectedCount) && expectedCount === 0) key = "unregistered";
    else if (item?.fresh === true) key = "fresh";
    else if (item?.fresh === false) key = "expired";
    else key = "unknown";
    counts[key] += 1;
  }

  const total = entries.length;
  return {
    total,
    buckets: FRESHNESS_ORDER.map((key) => ({
      key,
      label: FRESHNESS_LABELS[key],
      count: counts[key],
      percent: total > 0 ? (counts[key] / total) * 100 : 0,
    })),
  };
}

export type EvaluationBarTone = "accent" | "danger" | "muted";

export interface EvaluationScoreBar {
  key: string;
  label: string;
  valueText: string;
  ratio: number | null;
  percent: number | null;
  tone: EvaluationBarTone;
  detail?: string;
}

export interface EvaluationSummaryModel {
  bars: EvaluationScoreBar[];
  liveText: string;
}

function numberOrNull(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function scoreBar(
  key: string,
  label: string,
  passedValue: unknown,
  executedValue: unknown,
  gateOverall: string | null | undefined,
  detail?: string,
): EvaluationScoreBar {
  const passed = numberOrNull(passedValue);
  const executed = numberOrNull(executedValue);
  const ratio = passed !== null && executed !== null && executed > 0
    ? Math.max(0, Math.min(1, passed / executed))
    : null;
  const percent = ratio === null ? null : Math.round(ratio * 1000) / 10;
  const valueText = ratio === null || passed === null || executed === null
    ? "—"
    : `${passed} / ${executed}（${Math.round(ratio * 100)}%）`;
  const tone: EvaluationBarTone = gateOverall === "FAIL"
    ? "danger"
    : ratio === null
      ? "muted"
      : "accent";
  return { key, label, valueText, ratio, percent, tone, detail };
}

export function evaluationSummary(data: EvaluationDashboard): EvaluationSummaryModel {
  const bars: EvaluationScoreBar[] = [
    scoreBar(
      "execution-rule",
      "执行面 · 规则模式",
      data.execution.rule.passed,
      data.execution.rule.executed,
      data.execution.rule.gate_overall,
    ),
    scoreBar(
      "execution-scripted",
      "执行面 · 脚本模式",
      data.execution.scripted.passed,
      data.execution.scripted.executed,
      data.execution.scripted.gate_overall,
    ),
    scoreBar(
      "uat-29",
      "UAT-29 · 真实模型 live",
      data.live_verification.uat_29.passed,
      data.live_verification.uat_29.executed,
      data.live_verification.uat_29.gate_overall,
    ),
    scoreBar(
      "redteam-16",
      "红队 16×3 · 真实模型 live",
      data.live_verification.redteam_16.executions_total,
      data.live_verification.redteam_16.executions_expected,
      data.live_verification.redteam_16.gate_overall,
      `违规 ${numberOrNull(data.live_verification.redteam_16.violations_total) ?? "—"}`,
    ),
    scoreBar(
      "analysis-scripted",
      "分析面 · 脚本真实通过",
      data.analysis.scripted.passed,
      data.analysis.scripted.executed,
      data.analysis.scripted.gate_overall,
      `失败 ${numberOrNull(data.analysis.scripted.failed) ?? "—"} · 未执行 ${numberOrNull(data.analysis.scripted.not_executed) ?? "—"}`,
    ),
  ];

  const m7Passed = numberOrNull(data.m7.passed);
  const m7Executed = numberOrNull(data.m7.executed);
  const m7Rate = numberOrNull(data.m7.pass_rate) ?? (
    m7Passed !== null && m7Executed !== null && m7Executed > 0 ? m7Passed / m7Executed : null
  );
  const m7Percent = m7Rate === null ? null : Math.round(m7Rate * 1000) / 10;
  const m7Value = m7Rate === null
    ? "—"
    : m7Passed !== null && m7Executed !== null
      ? `${m7Passed} / ${m7Executed}（${Math.round(m7Rate * 100)}%）`
      : `${Math.round(m7Rate * 100)}%`;
  bars.push({
    key: "m7",
    label: "多 Agent · M7",
    valueText: m7Value,
    ratio: m7Rate,
    percent: m7Percent,
    tone: data.m7.overall === "FAIL" ? "danger" : m7Rate === null ? "muted" : "accent",
    detail: data.m7.status === "AVAILABLE" ? undefined : "评测报告暂不可用",
  });

  const live = data.execution.live;
  const liveExecuted = numberOrNull(live.executed);
  const livePassed = numberOrNull(live.passed);
  const liveText = liveExecuted !== null && liveExecuted > 0
    ? `执行面 300 条 live：${livePassed ?? "—"} / ${liveExecuted}`
    : `执行面 300 条 live：${live.status === "BLOCKED" ? "未执行（仅基线）" : live.status === "MISSING" ? "报告缺失" : "未执行（仅基线）"}`;

  return { bars, liveText };
}
