import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Alert, Button, Card, Col, Empty, Row, Table, Tag } from "antd";
import { ReloadOutlined } from "@ant-design/icons";
import { api, fmtTime, formatError, identityScope, loadIdentity } from "../api/client";
import type { WorkbenchApproval } from "../api/types";
import ReconcileSummary from "../components/ReconcileSummary";
import StatusStrip from "../components/StatusStrip";
import { dashboardStatusSummary, evaluationSummary, freshnessDistribution } from "../dashboard";
import {
  actionLabel, analysisStatusDisplay, formatMoneyCents, friendlyStatusLabel,
  modeLabel, riskLabel,
} from "../presentation";

interface DashboardKpi {
  label: string;
  value: string;
  sub: string;
  extra: string;
  to: string;
  tone?: "danger" | "warning";
}

function shortAnalysisId(id: string): string {
  return id.length > 13 ? `${id.slice(0, 12)}…` : id;
}

export default function DashboardPage() {
  const navigate = useNavigate();
  const identity = loadIdentity()!;
  const scope = identityScope(identity);
  const [refreshing, setRefreshing] = useState(false);
  const overview = useQuery({ queryKey: ["overview", ...scope], queryFn: () => api.overview(50), refetchInterval: 20000 });
  const quality = useQuery({ queryKey: ["quality", ...scope], queryFn: api.quality, refetchInterval: 30000 });
  const evals = useQuery({ queryKey: ["evaluations", ...scope], queryFn: api.evaluations, refetchInterval: 30000 });
  const alerts = useQuery({ queryKey: ["alerts", ...scope, "OPEN"], queryFn: () => api.alerts("OPEN"), refetchInterval: 20000 });
  const analyses = useQuery({ queryKey: ["analyses", ...scope], queryFn: () => api.analyses(10), refetchInterval: 15000 });

  const approvals = overview.data?.approvals ?? [];
  const pendingApprovals = approvals.filter((a) => a.status === "PENDING");
  const receipts = overview.data?.receipts ?? [];
  const abnormalReceipts = receipts.filter((r) => r.state === "UNKNOWN" || r.state === "FAILED" || (r.verify_state && !["MATCH", "OK", "VERIFIED"].includes(r.verify_state)));
  const severeReceipts = receipts.filter((r) => r.state === "FAILED" || (r.verify_state && !["MATCH", "OK", "VERIFIED"].includes(r.verify_state)));
  const unknownReceipts = receipts.filter((r) => r.state === "UNKNOWN");
  const analysisScripted = evals.data?.analysis.scripted;
  const liveUat = evals.data?.live_verification?.uat_29;
  const liveRedteam = evals.data?.live_verification?.redteam_16;
  const evalSummary = evals.data
    ? `UAT-29 live ${liveUat?.passed ?? "—"}/${liveUat?.executed ?? "—"} · 红队 ${liveRedteam?.gate_overall ? friendlyStatusLabel(liveRedteam.gate_overall) : "—"}`
    : "—";
  const blocking = quality.data?.blocking_issues?.length ?? 0;
  const openAlerts = alerts.data?.count ?? 0;
  const latestAnalysis = analyses.data?.items[0];

  const hasErrors = [overview, quality, evals, alerts, analyses].some((q) => q.isError);
  const statusSummary = dashboardStatusSummary({
    loading: overview.isLoading || quality.isLoading || alerts.isLoading,
    hasErrors,
    qualityBlocked: quality.data?.blocked ?? false,
    blockingIssues: quality.isError ? 0 : blocking,
    pendingApprovals: overview.isError ? 0 : pendingApprovals.length,
    abnormalReceipts: overview.isError ? 0 : abnormalReceipts.length,
    openAlerts: alerts.isError ? 0 : openAlerts,
  });

  const healthTone: DashboardKpi["tone"] = !quality.isError && (quality.data?.blocked || blocking > 0) ? "danger" : undefined;
  const approvalTone: DashboardKpi["tone"] = !overview.isError && pendingApprovals.length > 0 ? "warning" : undefined;
  const receiptTone: DashboardKpi["tone"] = !overview.isError && severeReceipts.length > 0
    ? "danger"
    : !overview.isError && unknownReceipts.length > 0
      ? "warning"
      : undefined;
  const alertTone: DashboardKpi["tone"] = !alerts.isError && openAlerts > 0 ? "warning" : undefined;

  const qualitySub = quality.isError
    ? "数据暂不可用，请查看页面错误提示"
    : quality.data?.blocked
      ? "质量门禁未通过，需处理后才能继续"
      : quality.data
        ? "无阻断项，质量门禁通过"
        : "等待数据健康读模型";
  const approvalSub = overview.isError
    ? "审批读模型暂不可用"
    : overview.data
      ? pendingApprovals.length > 0
        ? `当前可见范围共 ${approvals.length} 条审批记录`
        : "当前可见范围内没有待审批"
      : "等待审批读模型";
  const receiptSub = overview.isError
    ? "回执读模型暂不可用"
    : overview.data
      ? abnormalReceipts.length > 0
        ? `异常 ${abnormalReceipts.length} 条（其中待确认 ${unknownReceipts.length} 条）`
        : "无异常或待确认回执"
      : "等待回执读模型";

  const attentionKpis: DashboardKpi[] = [
    {
      label: "数据健康阻断项",
      value: quality.isLoading ? "…" : quality.isError ? "—" : quality.data ? String(blocking) : "—",
      sub: qualitySub,
      tone: healthTone,
      to: "/quality",
      extra: quality.data?.latest_snapshot
        ? `快照 v${quality.data.latest_snapshot.version} · ${friendlyStatusLabel(quality.data.latest_snapshot.status)}`
        : quality.data ? "暂无分析快照" : "等待数据健康读模型",
    },
    {
      label: "待审批",
      value: overview.isLoading ? "…" : overview.isError ? "—" : overview.data ? String(pendingApprovals.length) : "—",
      sub: approvalSub,
      tone: approvalTone,
      to: "/approvals",
      extra: overview.isError
        ? "请查看页面错误提示"
        : pendingApprovals.some((a) => a.risk_tier === "HIGH")
          ? "含高风险，需双人审批"
          : "由人确认后才会进入执行",
    },
    {
      label: "回执异常 / 待确认",
      value: overview.isLoading ? "…" : overview.isError ? "—" : overview.data ? String(abnormalReceipts.length) : "—",
      sub: receiptSub,
      tone: receiptTone,
      to: "/approvals?tab=receipts",
      extra: "待确认不显示为失败，不自动重发",
    },
    {
      label: "待处理预警",
      value: alerts.isLoading ? "…" : alerts.isError ? "—" : alerts.data ? String(openAlerts) : "—",
      sub: alerts.isError ? "预警读模型暂不可用" : alerts.data ? "当前环境待处理（OPEN）预警" : "等待预警读模型",
      tone: alertTone,
      to: "/alerts",
      extra: `${identity.tenant_id} / ${identity.env_id}`,
    },
  ];

  const referenceKpis: DashboardKpi[] = [
    {
      label: "最近分析",
      value: analyses.isLoading ? "…" : analyses.isError ? "—" : analyses.data ? String(analyses.data.total) : "—",
      sub: analyses.isError
        ? "分析读模型暂不可用"
        : analyses.data?.total
          ? "当前用户可见分析任务总数"
          : analyses.data ? "当前用户尚无分析任务" : "等待分析读模型",
      to: "/analysis",
      extra: analyses.isError
        ? "请查看页面错误提示"
        : latestAnalysis
          ? `最近：${analysisStatusDisplay(latestAnalysis.status).label} · 计划 v${latestAnalysis.plan_version}`
          : "可发起一次经营问答了解当前经营状况",
    },
    {
      label: "评测摘要（只读）",
      value: evals.isLoading ? "…" : evals.isError ? "—" : evals.data ? (analysisScripted?.honest_score ?? "—") : "—",
      sub: "分析面真实通过 / 已执行",
      to: "/evaluations",
      extra: evals.isError ? "评测读模型暂不可用" : evals.data ? evalSummary : "等待评测读模型",
    },
  ];

  const freshness = quality.data ? freshnessDistribution(quality.data.freshness, quality.data.coverage) : null;
  const freshnessAria = freshness
    ? `数据新鲜度分布：${freshness.buckets.map((b) => `${b.label} ${b.count} 个`).join("，")}，共 ${freshness.total} 个数据域`
    : "";
  const unregisteredCount = freshness?.buckets.find((b) => b.key === "unregistered")?.count ?? 0;
  const attentionFreshness = freshness
    ? freshness.buckets.filter((b) => b.key !== "fresh").reduce((sum, b) => sum + b.count, 0)
    : 0;
  const evalModel = evals.data ? evaluationSummary(evals.data) : null;

  const refreshAll = async () => {
    setRefreshing(true);
    try {
      await Promise.all([overview.refetch(), quality.refetch(), evals.refetch(), alerts.refetch(), analyses.refetch()]);
    } finally {
      setRefreshing(false);
    }
  };
  const errors = [overview, quality, evals, alerts, analyses].filter((q) => q.isError).map((q) => formatError(q.error));

  const renderKpi = (kpi: DashboardKpi) => (
    <Link key={kpi.label} to={kpi.to} className="kpi-link">
      <Card className="kpi-card" size="small">
        <div className="kpi-label">{kpi.label}</div>
        <div className={`kpi-value${kpi.tone ? ` text-${kpi.tone}` : ""}`}>{kpi.value}</div>
        <div className="kpi-label">{kpi.sub}</div>
        <div className="identity-meta mt-8">{kpi.extra}</div>
      </Card>
    </Link>
  );

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">驾驶舱</h1>
          <div className="page-subtitle">当前身份 {identity.user_id} · {identity.label} · 所有数字来自服务端按身份范围过滤后的真实读模型。</div>
        </div>
        <Button icon={<ReloadOutlined />} onClick={() => { void refreshAll(); }} loading={refreshing}>刷新全部</Button>
      </div>

      {errors.length > 0 && (
        <Alert
          type="warning" showIcon className="alert-banner"
          message="部分读模型加载失败（未展示的卡片不伪造为 0）"
          description={<ul style={{ margin: 0 }}>{errors.map((e, i) => <li key={i}>{e}</li>)}</ul>}
        />
      )}

      <StatusStrip
        tone={statusSummary.tone}
        title={statusSummary.title}
        detail={statusSummary.detail}
        className="alert-banner dashboard-status-strip"
        action={statusSummary.primaryAction ? (
          <>
            <Button type="primary" onClick={() => navigate(statusSummary.primaryAction!.to)}>
              {statusSummary.primaryAction.label}
            </Button>
            {statusSummary.primaryAction.to !== "/analysis" && (
              <Button onClick={() => navigate("/analysis")}>发起经营分析</Button>
            )}
          </>
        ) : undefined}
      />

      <section className="dashboard-section" aria-labelledby="dashboard-attention-heading">
        <div className="dashboard-section-header">
          <h2 id="dashboard-attention-heading" className="dashboard-section-title">需要处理</h2>
          <span className="dashboard-section-note">异常与待办优先；数字来自当前身份可见范围</span>
        </div>
        <div className="kpi-grid dashboard-kpi-grid dashboard-kpi-grid--attention">
          {attentionKpis.map(renderKpi)}
        </div>
      </section>

      <section className="dashboard-section" aria-labelledby="dashboard-reference-heading">
        <div className="dashboard-section-header">
          <h2 id="dashboard-reference-heading" className="dashboard-section-title">参考指标</h2>
          <span className="dashboard-section-note">用于了解当前范围，不表示需要立即处理</span>
        </div>
        <div className="kpi-grid dashboard-kpi-grid dashboard-kpi-grid--reference">
          {referenceKpis.map(renderKpi)}
        </div>
      </section>

      <Row gutter={16}>
        <Col xs={24} lg={12}>
          <Card
            size="small"
            title="待审批（当前用户可见范围）"
            extra={<Button type="link" size="small" onClick={() => navigate("/approvals")}>进入审批中心</Button>}
            style={{ marginBottom: 16 }}
          >
            {overview.isLoading ? (
              <div className="dashboard-loading-note">加载中…</div>
            ) : overview.isError ? (
              <Alert type="error" showIcon message="待审批读模型加载失败" description={formatError(overview.error)} />
            ) : pendingApprovals.length === 0 ? (
              <div className="dashboard-empty">
                <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="当前没有待审批事项" />
                <p className="dashboard-empty-hint">需要人工确认的变更会出现在这里，AI 不会自动审批。</p>
                <Button onClick={() => navigate("/analysis")}>发起经营分析</Button>
              </div>
            ) : (
              <Table
                rowKey="gate_id"
                size="small"
                pagination={false}
                dataSource={pendingApprovals.slice(0, 5)}
                columns={[
                  { title: "动作", dataIndex: "action", render: (v: string, row: WorkbenchApproval) => actionLabel(v, row.action_label) },
                  { title: "风险", dataIndex: "risk_tier", render: (v: string) => <Tag color={v === "HIGH" ? "red" : v === "MEDIUM" ? "orange" : "blue"}>{riskLabel(v)}</Tag> },
                  { title: "金额", dataIndex: "amount_cents", render: (v: number | null) => formatMoneyCents(v) },
                  { title: "申请人", dataIndex: "user_id" },
                  {
                    title: "截止时间",
                    dataIndex: "expires_at",
                    render: (_: string, row: WorkbenchApproval) => (
                      <span className="mono">{fmtTime(row.effective_deadline ?? row.expires_at)}</span>
                    ),
                  },
                ]}
              />
            )}
          </Card>
          <Card
            size="small"
            title="最近分析"
            extra={<Button type="link" size="small" onClick={() => navigate("/analysis")}>全部问答</Button>}
            style={{ marginBottom: 16 }}
          >
            {analyses.isLoading ? (
              <div className="dashboard-loading-note">加载中…</div>
            ) : analyses.isError ? (
              <Alert type="error" showIcon message="分析读模型加载失败" description={formatError(analyses.error)} />
            ) : (analyses.data?.items.length ?? 0) === 0 ? (
              <div className="dashboard-empty">
                <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="还没有分析任务" />
                <p className="dashboard-empty-hint">提交一次经营问题后，最近分析会显示在这里。</p>
                <Button onClick={() => navigate("/analysis")}>发起经营分析</Button>
              </div>
            ) : (
              <Table
                rowKey="analysis_id"
                size="small"
                pagination={false}
                dataSource={analyses.data?.items.slice(0, 6) ?? []}
                columns={[
                  {
                    title: "分析",
                    dataIndex: "analysis_id",
                    render: (id: string) => (
                      <Link
                        className="mono dashboard-nowrap"
                        to={`/analysis/${encodeURIComponent(id)}`}
                        title={id}
                        aria-label={`打开分析 ${id}`}
                      >
                        {shortAnalysisId(id)}
                      </Link>
                    ),
                  },
                  { title: "状态", dataIndex: "status", render: (s: string) => { const meta = analysisStatusDisplay(s); return <Tag color={meta.color}>{meta.label}</Tag>; } },
                  { title: "模式", dataIndex: "mode", responsive: ["md"], render: (m: string) => <span className="dashboard-nowrap">{modeLabel(m)}</span> },
                  { title: "问题", dataIndex: "question", ellipsis: true },
                ]}
              />
            )}
          </Card>
        </Col>
        <Col xs={24} lg={12}>
          <Card size="small" title="数据健康摘要" extra={<Button type="link" size="small" onClick={() => navigate("/quality")}>质量详情</Button>} style={{ marginBottom: 16 }}>
            {quality.isLoading ? (
              <div className="dashboard-loading-note">加载中…</div>
            ) : quality.isError ? (
              <Alert type="error" showIcon message={formatError(quality.error)} />
            ) : quality.data ? (
              <div className="stack">
                <Alert
                  type={quality.data.blocked ? "error" : "success"}
                  showIcon
                  message={quality.data.blocked ? `存在 ${blocking} 个阻断项` : "无阻断项"}
                  description={quality.data.latest_snapshot
                    ? `最新快照 v${quality.data.latest_snapshot.version} · ${quality.data.latest_snapshot.snapshot_id} · ${friendlyStatusLabel(quality.data.latest_snapshot.status)}`
                    : "暂无分析快照"}
                />
                {freshness && freshness.total > 0 ? (
                  <div className="dashboard-distribution">
                    <div className="dashboard-distribution-title">
                      <span>数据新鲜度分布</span>
                      <span>共 {freshness.total} 个数据域</span>
                    </div>
                    <div className="dashboard-distribution-bar" role="img" aria-label={freshnessAria}>
                      {freshness.buckets.filter((b) => b.count > 0).map((b) => (
                        <div
                          key={b.key}
                          className={`dashboard-distribution-segment dashboard-distribution-segment--${b.key}`}
                          style={{ width: `${b.percent}%` }}
                          title={`${b.label} ${b.count}`}
                        />
                      ))}
                    </div>
                    <ul className="dashboard-distribution-legend" aria-label="数据新鲜度图例">
                      {freshness.buckets.map((b) => (
                        <li key={b.key}>
                          <span className={`dashboard-legend-dot dashboard-legend-dot--${b.key}`} aria-hidden="true" />
                          <span>{b.label}</span>
                          <span className="dashboard-legend-count">{b.count}</span>
                        </li>
                      ))}
                    </ul>
                    <div className="dashboard-coverage-note">
                      {unregisteredCount === freshness.total ? (
                        <>全部 {freshness.total} 个数据域尚未登记覆盖率，当前没有来源更新时间可判断是否新鲜。<Link to="/quality">去数据健康页查看</Link></>
                      ) : attentionFreshness === 0 ? (
                        <>全部 {freshness.total} 个数据域均为新鲜。</>
                      ) : (
                        <>有 {attentionFreshness} 个数据域需要核对（过期、未知或未登记）。<Link to="/quality">去数据健康页查看</Link></>
                      )}
                    </div>
                  </div>
                ) : (
                  <div className="dashboard-coverage-note">暂无数据新鲜度记录。</div>
                )}
                <div className="identity-meta">最近导入任务 {quality.data.import_jobs.length} 条；覆盖率与来源时间可在数据健康页核对。</div>
              </div>
            ) : (
              <div className="dashboard-loading-note">暂无数据健康信息</div>
            )}
          </Card>
          <Card size="small" title="评测摘要" extra={<Button type="link" size="small" onClick={() => navigate("/evaluations")}>评测看板</Button>} style={{ marginBottom: 16 }}>
            {evals.isLoading ? (
              <div className="dashboard-loading-note">加载中…</div>
            ) : evals.isError ? (
              <Alert type="error" showIcon message={formatError(evals.error)} />
            ) : evalModel ? (
              <>
                <div className="dashboard-score-list">
                  {evalModel.bars.map((bar) => (
                    <div key={bar.key} className="dashboard-score-row">
                      <div className="dashboard-score-head">
                        <span className="dashboard-score-label">
                          {bar.label}
                          {bar.detail && <span className="dashboard-score-detail"> · {bar.detail}</span>}
                        </span>
                        <span className="dashboard-score-value">{bar.valueText}</span>
                      </div>
                      <div
                        className={`dashboard-score-track dashboard-score-track--${bar.tone}`}
                        role="progressbar"
                        aria-label={`${bar.label}${bar.detail ? `，${bar.detail}` : ""}：${bar.valueText}`}
                        aria-valuemin={0}
                        aria-valuemax={100}
                        aria-valuenow={bar.percent ?? undefined}
                        aria-valuetext={bar.percent === null ? "暂无数据" : `${bar.percent}%`}
                      >
                        <div className="dashboard-score-fill" style={{ width: `${bar.percent ?? 0}%` }} />
                      </div>
                    </div>
                  ))}
                </div>
                <div className="dashboard-eval-footer">
                  <span>{evalModel.liveText}</span>
                  <span>只读报告</span>
                </div>
              </>
            ) : (
              <div className="dashboard-loading-note">暂无评测摘要</div>
            )}
          </Card>
        </Col>
      </Row>

      <ReconcileSummary data={overview.data?.reconcile} loading={overview.isLoading} />
    </div>
  );
}
