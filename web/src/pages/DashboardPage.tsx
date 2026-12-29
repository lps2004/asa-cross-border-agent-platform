import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Alert, Button, Card, Col, Empty, Row, Space, Table, Tag, Typography } from "antd";
import { ReloadOutlined } from "@ant-design/icons";
import { api, fmtTime, formatError, loadIdentity } from "../api/client";
import ReconcileSummary from "../components/ReconcileSummary";

export default function DashboardPage() {
  const navigate = useNavigate();
  const identity = loadIdentity()!;
  const overview = useQuery({ queryKey: ["overview"], queryFn: () => api.overview(50), refetchInterval: 20000 });
  const quality = useQuery({ queryKey: ["quality"], queryFn: api.quality, refetchInterval: 30000 });
  const evals = useQuery({ queryKey: ["evaluations"], queryFn: api.evaluations, refetchInterval: 30000 });
  const alerts = useQuery({ queryKey: ["alerts", "OPEN"], queryFn: () => api.alerts("OPEN"), refetchInterval: 20000 });
  const analyses = useQuery({ queryKey: ["analyses", identity.tenant_id, identity.env_id, identity.user_id], queryFn: () => api.analyses(10), refetchInterval: 15000 });

  const approvals = overview.data?.approvals ?? [];
  const pendingApprovals = approvals.filter((a) => a.status === "PENDING");
  const receipts = overview.data?.receipts ?? [];
  const abnormalReceipts = receipts.filter((r) => r.state === "UNKNOWN" || r.state === "FAILED" || (r.verify_state && !["MATCH", "OK", "VERIFIED"].includes(r.verify_state)));
  const unknownReceipts = receipts.filter((r) => r.state === "UNKNOWN");
  const analysisScripted = evals.data?.analysis.scripted;
  const evalSummary = evals.data
    ? `分析 scripted ${analysisScripted?.honest_score ?? "—"} · execution rule ${evals.data.execution.rule.score ?? "—"} · live ${evals.data.execution.live.status}`
    : "—";
  const blocking = quality.data?.blocking_issues?.length ?? 0;

  const refreshAll = () => { overview.refetch(); quality.refetch(); evals.refetch(); alerts.refetch(); analyses.refetch(); };
  const errors = [overview, quality, evals, alerts, analyses].filter((q) => q.isError).map((q) => formatError(q.error));

  const kpis = [
    { label: "数据健康阻断项", value: quality.isLoading ? "…" : quality.data ? blocking : "—", sub: quality.data ? (quality.data.blocked ? "存在阻断，质量门禁未通过" : "无阻断项") : "数据不可用", color: blocking > 0 ? "#cf1322" : "#389e0d", to: "/quality", extra: quality.data?.latest_snapshot ? `快照 v${quality.data.latest_snapshot.version}` : "无快照" },
    { label: "待审批", value: overview.isLoading ? "…" : String(pendingApprovals.length), sub: `当前用户范围共 ${approvals.length} 条审批记录`, color: pendingApprovals.length > 0 ? "#d46b08" : undefined, to: "/approvals", extra: pendingApprovals.some((a) => a.risk_tier === "HIGH") ? "含高风险，需双人审批提示" : "按服务端范围过滤" },
    { label: "回执异常 / UNKNOWN", value: overview.isLoading ? "…" : String(abnormalReceipts.length), sub: `其中 UNKNOWN 待确认 ${unknownReceipts.length} 条`, color: unknownReceipts.length > 0 ? "#d46b08" : abnormalReceipts.length > 0 ? "#cf1322" : "#389e0d", to: "/approvals?tab=receipts", extra: "UNKNOWN 不显示为失败，不自动重发" },
    { label: "OPEN 预警", value: alerts.isLoading ? "…" : String(alerts.data?.count ?? 0), sub: "当前环境 OPEN 状态预警", color: (alerts.data?.count ?? 0) > 0 ? "#d46b08" : "#389e0d", to: "/alerts", extra: identity.tenant_id + " / " + identity.env_id },
    { label: "最近分析", value: analyses.isLoading ? "…" : String(analyses.data?.total ?? 0), sub: "当前用户可见分析任务总数", to: "/analysis", extra: analyses.data?.items[0] ? `最近：${analyses.data.items[0].status} · v${analyses.data.items[0].plan_version}` : "尚无分析" },
    { label: "评测摘要（只读）", value: analysisScripted?.honest_score ?? "—", sub: "analysis scripted 真实通过 / 已执行", to: "/evaluations", extra: evalSummary },
  ];

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">驾驶舱</h1>
          <div className="page-subtitle">当前身份 {identity.user_id} · {identity.label} · 所有数字来自服务端按身份范围过滤后的真实读模型。</div>
        </div>
        <Button icon={<ReloadOutlined />} onClick={refreshAll} loading={overview.isFetching || quality.isFetching}>刷新全部</Button>
      </div>

      {errors.length > 0 && (
        <Alert
          type="warning" showIcon className="alert-banner"
          message="部分读模型加载失败（未展示的卡片不伪造为 0）"
          description={<ul style={{ margin: 0 }}>{errors.map((e, i) => <li key={i}>{e}</li>)}</ul>}
        />
      )}

      <div className="kpi-grid" style={{ marginBottom: 16 }}>
        {kpis.map((kpi) => (
          <Card key={kpi.label} className="kpi-card" size="small" onClick={() => navigate(kpi.to)}>
            <div className="kpi-label">{kpi.label}</div>
            <div className="kpi-value" style={{ color: kpi.color }}>{kpi.value}</div>
            <div className="kpi-label">{kpi.sub}</div>
            <div className="identity-meta mt-8">{kpi.extra}</div>
          </Card>
        ))}
      </div>

      <Row gutter={16}>
        <Col xs={24} lg={12}>
          <Card
            size="small"
            title="待审批（当前用户范围）"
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
                  { title: "动作", dataIndex: "action" },
                  { title: "风险", dataIndex: "risk_tier", render: (v: string) => <Tag color={v === "HIGH" ? "red" : "blue"}>{v}</Tag> },
                  { title: "金额(分)", dataIndex: "amount_cents", render: (v: number) => v ?? "—" },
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
                { title: "分析", dataIndex: "analysis_id", render: (id: string) => <a className="mono" onClick={() => navigate(`/analysis/${encodeURIComponent(id)}`)}>{id}</a> },
                { title: "状态", dataIndex: "status", render: (s: string) => <Tag color={s === "COMPLETED" ? "green" : s === "DEGRADED" ? "orange" : ["FAILED", "BLOCKED"].includes(s) ? "red" : "processing"}>{s}</Tag> },
                { title: "模式", dataIndex: "mode" },
                { title: "问题", dataIndex: "question", ellipsis: true },
              ]}
            />
          </Card>
        </Col>
        <Col xs={24} lg={12}>
          <Card size="small" title="数据健康摘要" extra={<Button type="link" size="small" onClick={() => navigate("/quality")}>质量详情</Button>} style={{ marginBottom: 16 }}>
            {quality.isError ? <Alert type="error" showIcon message={formatError(quality.error)} /> : quality.data ? (
              <Space direction="vertical" className="full-width">
                <Alert type={quality.data.blocked ? "error" : "success"} showIcon message={quality.data.blocked ? `存在 ${blocking} 个阻断项` : "无阻断项"} description={quality.data.latest_snapshot ? `最新快照 v${quality.data.latest_snapshot.version} · ${quality.data.latest_snapshot.snapshot_id} · ${quality.data.latest_snapshot.status}` : "暂无分析快照"} />
                <div className="gap-8">
                  {Object.entries(quality.data.freshness).slice(0, 8).map(([domain, f]) => {
                    const coverage = quality.data.coverage as Record<string, { expected_count?: number }> | undefined;
                    const unregistered = coverage?.[domain]?.expected_count === 0;
                    return (
                      <Tag key={domain} color={unregistered ? "default" : f.fresh ? "green" : f.fresh === false ? "red" : "default"}>
                        {domain}: {unregistered ? "未登记" : f.fresh ? "新鲜" : f.fresh === false ? "过期" : "未知"}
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
                <div className="metric-row"><span>execution rule / scripted</span><strong>{evals.data.execution.rule.score ?? "—"} / {evals.data.execution.scripted.score ?? "—"}</strong></div>
                <div className="metric-row"><span>execution live</span><Tag color="default">{evals.data.execution.live.status}</Tag></div>
                <div className="metric-row"><span>analysis rule / scripted 真实通过</span><strong>{evals.data.analysis.rule.honest_score ?? "—"} / {evals.data.analysis.scripted.honest_score ?? "—"}</strong></div>
                <div className="metric-row"><span>analysis scripted 失败 / 未执行</span><span>{evals.data.analysis.scripted.failed ?? "—"} / {evals.data.analysis.scripted.not_executed ?? "—"}</span></div>
                <div className="metric-row"><span>M7 多 Agent 报告</span><Tag color={evals.data.m7.status === "AVAILABLE" ? "green" : "orange"}>{evals.data.m7.status}</Tag></div>
              </div>
            ) : <Card loading />}
          </Card>
        </Col>
      </Row>

      <ReconcileSummary data={overview.data?.reconcile} loading={overview.isLoading} />
    </div>
  );
}