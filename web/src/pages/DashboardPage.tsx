import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Alert, Button, Card, Col, Empty, Row, Space, Table, Tag, Typography } from "antd";
import { ReloadOutlined } from "@ant-design/icons";
import { api, fmtTime, formatError, identityScope, loadIdentity } from "../api/client";
import ReconcileSummary from "../components/ReconcileSummary";
import {
  actionLabel, analysisStatusDisplay, dataDomainLabel, formatMoneyCents, friendlyStatusLabel,
  modeLabel, riskLabel,
} from "../presentation";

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
  const unknownReceipts = receipts.filter((r) => r.state === "UNKNOWN");
  const analysisScripted = evals.data?.analysis.scripted;
  const liveUat = evals.data?.live_verification?.uat_29;
  const liveRedteam = evals.data?.live_verification?.redteam_16;
  const evalSummary = evals.data
    ? `UAT-29 live ${liveUat?.passed ?? "—"}/${liveUat?.executed ?? "—"} · 红队 ${liveRedteam?.gate_overall ? friendlyStatusLabel(liveRedteam.gate_overall) : "—"}`
    : "—";
  const blocking = quality.data?.blocking_issues?.length ?? 0;

  const refreshAll = async () => {
    setRefreshing(true);
    try {
      await Promise.all([overview.refetch(), quality.refetch(), evals.refetch(), alerts.refetch(), analyses.refetch()]);
    } finally {
      setRefreshing(false);
    }
  };
  const errors = [overview, quality, evals, alerts, analyses].filter((q) => q.isError).map((q) => formatError(q.error));
  const latestAnalysis = analyses.data?.items[0];

  const kpis = [
    { label: "数据健康阻断项", value: quality.isLoading ? "…" : quality.data ? blocking : "—", sub: quality.data ? (quality.data.blocked ? "存在阻断，质量门禁未通过" : "无阻断项") : "数据不可用", tone: blocking > 0 ? "danger" : "success", to: "/quality", extra: quality.data?.latest_snapshot ? `快照 v${quality.data.latest_snapshot.version}` : "无快照" },
    { label: "待审批", value: overview.isLoading ? "…" : String(pendingApprovals.length), sub: `当前可见范围共 ${approvals.length} 条审批记录`, tone: pendingApprovals.length > 0 ? "warning" : undefined, to: "/approvals", extra: pendingApprovals.some((a) => a.risk_tier === "HIGH") ? "含高风险，需双人审批" : "按用户可见范围过滤" },
    { label: "回执异常 / 待确认", value: overview.isLoading ? "…" : String(abnormalReceipts.length), sub: `待确认 UNKNOWN ${unknownReceipts.length} 条`, tone: unknownReceipts.length > 0 ? "warning" : abnormalReceipts.length > 0 ? "danger" : "success", to: "/approvals?tab=receipts", extra: "待确认不显示为失败，不自动重发" },
    { label: "待处理预警", value: alerts.isLoading ? "…" : String(alerts.data?.count ?? 0), sub: "当前环境待处理（OPEN）预警", tone: (alerts.data?.count ?? 0) > 0 ? "warning" : "success", to: "/alerts", extra: `${identity.tenant_id} / ${identity.env_id}` },
    { label: "最近分析", value: analyses.isLoading ? "…" : String(analyses.data?.total ?? 0), sub: "当前用户可见分析任务总数", to: "/analysis", extra: latestAnalysis ? `最近：${analysisStatusDisplay(latestAnalysis.status).label} · 计划 v${latestAnalysis.plan_version}` : "尚无分析任务" },
    { label: "评测摘要（只读）", value: analysisScripted?.honest_score ?? "—", sub: "分析面真实通过 / 已执行", to: "/evaluations", extra: evalSummary },
  ];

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

      <div className="kpi-grid dashboard-kpi-grid" style={{ marginBottom: 12 }}>
        {kpis.map((kpi) => (
          <Link key={kpi.label} to={kpi.to} className="kpi-link">
            <Card className="kpi-card" size="small">
              <div className="kpi-label">{kpi.label}</div>
              <div className={`kpi-value${kpi.tone ? ` text-${kpi.tone}` : ""}`}>{kpi.value}</div>
              <div className="kpi-label">{kpi.sub}</div>
              <div className="identity-meta mt-8">{kpi.extra}</div>
            </Card>
          </Link>
        ))}
      </div>

      <Row gutter={16}>
        <Col xs={24} lg={12}>
          <Card
            size="small"
            title="待审批（当前用户可见范围）"
            extra={<Button type="link" size="small" onClick={() => navigate("/approvals")}>进入审批中心</Button>}
            style={{ marginBottom: 16 }}
          >
            {pendingApprovals.length === 0 ? (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={overview.isLoading ? "加载中…" : "当前范围没有 PENDING 审批（MANAGER/ADMIN 登录后可查看租户审批队列）"} />
            ) : (
              <Table
                rowKey="gate_id"
                size="small"
                pagination={false}
                dataSource={pendingApprovals.slice(0, 5)}
                columns={[
                  { title: "动作", dataIndex: "action", render: (v: string, row: { action_label?: string }) => actionLabel(v, row.action_label) },
                  { title: "风险", dataIndex: "risk_tier", render: (v: string) => <Tag color={v === "HIGH" ? "red" : v === "MEDIUM" ? "orange" : "blue"}>{riskLabel(v)}</Tag> },
                  { title: "金额", dataIndex: "amount_cents", render: (v: number | null) => formatMoneyCents(v) },
                  { title: "申请人", dataIndex: "user_id" },
                  { title: "过期", dataIndex: "expires_at", render: (v: string) => <span className="mono">{fmtTime(v)}</span> },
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
            <Table
              rowKey="analysis_id"
              size="small"
              loading={analyses.isLoading}
              pagination={false}
              dataSource={analyses.data?.items.slice(0, 6) ?? []}
              locale={{ emptyText: "暂无分析任务" }}
              columns={[
                { title: "分析", dataIndex: "analysis_id", render: (id: string) => <Link className="mono" to={`/analysis/${encodeURIComponent(id)}`}>{id}</Link> },
                { title: "状态", dataIndex: "status", render: (s: string) => { const meta = analysisStatusDisplay(s); return <Tag color={meta.color}>{meta.label}</Tag>; } },
                { title: "模式", dataIndex: "mode", render: (m: string) => modeLabel(m) },
                { title: "问题", dataIndex: "question", ellipsis: true },
              ]}
            />
          </Card>
        </Col>
        <Col xs={24} lg={12}>
          <Card size="small" title="数据健康摘要" extra={<Button type="link" size="small" onClick={() => navigate("/quality")}>质量详情</Button>} style={{ marginBottom: 16 }}>
            {quality.isError ? <Alert type="error" showIcon message={formatError(quality.error)} /> : quality.data ? (
              <Space direction="vertical" className="full-width">
                <Alert type={quality.data.blocked ? "error" : "success"} showIcon message={quality.data.blocked ? `存在 ${blocking} 个阻断项` : "无阻断项"} description={quality.data.latest_snapshot ? `最新快照 v${quality.data.latest_snapshot.version} · ${quality.data.latest_snapshot.snapshot_id} · ${friendlyStatusLabel(quality.data.latest_snapshot.status)}` : "暂无分析快照"} />
                <div className="gap-8">
                  {Object.entries(quality.data.freshness).slice(0, 8).map(([domain, f]) => {
                    const coverage = quality.data.coverage as Record<string, { expected_count?: number }> | undefined;
                    const unregistered = coverage?.[domain]?.expected_count === 0;
                    return (
                      <Tag key={domain} title={domain} color={unregistered ? "default" : f.fresh ? "green" : f.fresh === false ? "red" : "default"}>
                        {dataDomainLabel(domain)}：{unregistered ? "未登记" : f.fresh ? "新鲜" : f.fresh === false ? "过期" : "未知"}
                      </Tag>
                    );
                  })}
                </div>
                <Typography.Text type="secondary">最近导入任务 {quality.data.import_jobs.length} 条；覆盖率详情见数据健康页。</Typography.Text>
              </Space>
            ) : <Card loading />}
          </Card>
          <Card size="small" title="评测摘要" extra={<Button type="link" size="small" onClick={() => navigate("/evaluations")}>评测看板</Button>} style={{ marginBottom: 16 }}>
            {evals.isError ? <Alert type="error" showIcon message={formatError(evals.error)} /> : evals.data ? (
              <div>
                <div className="metric-row"><span>执行面 · 规则 / 脚本</span><strong>{evals.data.execution.rule.score ?? "—"} / {evals.data.execution.scripted.score ?? "—"}</strong></div>
                <div className="metric-row"><span>执行面 · 300 条 live</span><Tag>未执行（仅基线）</Tag></div>
                <div className="metric-row">
                  <span>UAT-29 · 真实模型 live</span>
                  <Tag color={liveUat?.gate_overall === "PASS" ? "green" : "orange"}>
                    {liveUat?.passed ?? "—"} / {liveUat?.executed ?? "—"} · {liveUat?.gate_overall ? friendlyStatusLabel(liveUat.gate_overall) : friendlyStatusLabel(liveUat?.status)}
                  </Tag>
                </div>
                <div className="metric-row">
                  <span>红队 16×3 · 真实模型 live</span>
                  <Tag color={liveRedteam?.gate_overall === "PASS" ? "green" : "orange"}>
                    {liveRedteam?.executions_total ?? "—"} / {liveRedteam?.executions_expected ?? "—"} · 违规 {liveRedteam?.violations_total ?? "—"}
                  </Tag>
                </div>
                <div className="metric-row"><span>分析面 · 真实通过（规则 / 脚本）</span><strong>{evals.data.analysis.rule.honest_score ?? "—"} / {evals.data.analysis.scripted.honest_score ?? "—"}</strong></div>
                <div className="metric-row"><span>分析面 · 失败 / 未执行（脚本）</span><span>{evals.data.analysis.scripted.failed ?? "—"} / {evals.data.analysis.scripted.not_executed ?? "—"}</span></div>
                <div className="metric-row"><span>多 Agent 评测报告</span><Tag color={evals.data.m7.status === "AVAILABLE" ? "green" : "orange"}>{friendlyStatusLabel(evals.data.m7.status)}</Tag></div>
              </div>
            ) : <Card loading />}
          </Card>
        </Col>
      </Row>

      <ReconcileSummary data={overview.data?.reconcile} loading={overview.isLoading} />
    </div>
  );
}