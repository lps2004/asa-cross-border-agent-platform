import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, Button, Card, Col, Collapse, Descriptions, Empty, Row, Space, Spin, Table, Tabs, Tag, Timeline, Tooltip, Typography } from "antd";
import { ArrowLeftOutlined, DatabaseOutlined, ReloadOutlined } from "@ant-design/icons";
import { useNavigate, useParams } from "react-router-dom";
import { api, emptyDash, fmtTime, formatError } from "../api/client";
import type { Claim, CollabMessage, PlanNode, PlanTrace } from "../api/types";
import ReportView from "../components/ReportView";
import EvidenceDrawer from "../components/EvidenceDrawer";
import TraceTimeline from "../components/TraceTimeline";
import BudgetCard from "../components/BudgetCard";
import { analysisStatusDisplay, degradedReasonLabel, modeDescription, modeLabel, nodeStatusDisplay, roleLabel, skipReasonLabel } from "../presentation";

const TERMINAL = new Set(["COMPLETED", "DEGRADED", "BLOCKED", "FAILED"]);

function messageSummary(msg: CollabMessage): string {
  const raw = msg.payload;
  if (raw && typeof raw === "object") {
    const obj = raw as Record<string, unknown>;
    const preferred = ["summary", "message", "reason", "artifact_id", "calc_id", "evidence_count", "gap", "status"];
    const parts = preferred.filter((k) => obj[k] !== undefined).map((k) => `${k}=${typeof obj[k] === "object" ? JSON.stringify(obj[k]) : String(obj[k])}`);
    if (parts.length > 0) return parts.join(" · ");
    return JSON.stringify(obj).slice(0, 240);
  }
  return emptyDash(raw);
}

function PlanPanel({ plan, scene }: { plan: PlanTrace; scene?: string | null }) {
  const nodes = Object.values(plan.nodes ?? {});
  const [selectedMsg, setSelectedMsg] = useState<string | null>(null);
  return (
    <div className="stack">
      <Space wrap>
        <Tag color="blue">计划版本 v{plan.plan_version}</Tag>
        {plan.reason && <Tag color="orange">重规划原因：{plan.reason}</Tag>}
        <Typography.Text type="secondary" className="mono">创建于 {fmtTime(plan.created_at)}</Typography.Text>
      </Space>

      <Card size="small" title={`计划节点（${nodes.length}）`}>
        <Table
          rowKey={(n) => n.agent_role}
          size="small"
          pagination={false}
          dataSource={nodes}
          columns={[
            { title: "角色", dataIndex: "agent_role", render: (r: string) => <Tag color="geekblue" title={r}>{roleLabel(r, scene)}</Tag> },
            { title: "状态", dataIndex: "status", render: (s: string) => { const meta = nodeStatusDisplay(s); return <Tag color={meta.color}>{meta.label}</Tag>; } },
            { title: "跳过原因", dataIndex: "skip_reason", render: (v: string) => v ? <span title={v}>{skipReasonLabel(v)}</span> : "—" },
            { title: "错误码", dataIndex: "error_code", render: (v: string) => v ? <Tag color="red">{v}</Tag> : "—" },
            { title: "开始", dataIndex: "started_at", render: (t: string) => <span className="mono">{fmtTime(t)}</span> },
            { title: "结束", dataIndex: "ended_at", render: (t: string) => <span className="mono">{fmtTime(t)}</span> },
            { title: "结果摘要", dataIndex: "result_digest", render: (d: string) => <span className="mono break">{(d ?? "—").slice(0, 16)}</span> },
          ]}
        />
      </Card>

      <Card size="small" title={`协作消息（${plan.messages.length}）`}>
        {plan.messages.length === 0 ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="无类型化协作消息" /> : (
          <Timeline
            items={plan.messages.map((m) => {
              const key = m.msg_id ?? `${m.seq}-${m.message_type}`;
              return {
                color: "blue",
                children: (
                  <div>
                    <Space size={6} wrap>
                      <Tag color="purple">{m.message_type}</Tag>
                      <strong title={`${m.from_role} → ${m.to_role}`}>{roleLabel(m.from_role, scene)} → {roleLabel(m.to_role, scene)}</strong>
                      <span className="identity-meta mono">#{m.seq}</span>
                    </Space>
                    <div className="break mt-8">{messageSummary(m)}</div>
                    {m.payload !== undefined && (
                      <Button type="link" size="small" style={{ paddingLeft: 0 }} onClick={() => setSelectedMsg(selectedMsg === key ? null : key)}>
                        {selectedMsg === key ? "收起结构化载荷" : "查看结构化载荷"}
                      </Button>
                    )}
                    {selectedMsg === key && <div className="code-block">{JSON.stringify(m.payload, null, 2)}</div>}
                  </div>
                ),
              };
            })}
          />
        )}
      </Card>

      <Card size="small" title={`工件（${plan.artifacts.length}）`}>
        {plan.artifacts.length === 0 ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="无工件" /> : (
          <Collapse
            items={plan.artifacts.map((a) => ({
              key: a.artifact_id,
              label: (
                <Space size={6} wrap>
                  <Tag color="cyan">{a.kind}</Tag>
                  <Tag>{roleLabel(a.producer_role, scene)}</Tag>
                  <span className="mono">{a.artifact_id}</span>
                </Space>
              ),
              children: (
                <div>
                  <div className="mono muted mb-12">digest {emptyDash(a.digest)} · created {fmtTime(a.created_at)}</div>
                  <div className="code-block">{JSON.stringify(a.payload, null, 2)}</div>
                </div>
              ),
            }))}
          />
        )}
      </Card>
    </div>
  );
}

export default function AnalysisDetailPage() {
  const { analysisId = "" } = useParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [selectedClaimId, setSelectedClaimId] = useState<string | null>(null);
  const [evidenceIds, setEvidenceIds] = useState<string[]>([]);
  const [activeTab, setActiveTab] = useState("overview");
  const autoOpenedReport = useRef(false);

  const detail = useQuery({
    queryKey: ["analysis", analysisId],
    queryFn: () => api.analysis(analysisId),
    enabled: Boolean(analysisId),
    refetchInterval: (query) => (query.state.data && TERMINAL.has(query.state.data.status) ? false : 1000),
  });
  const status = detail.data?.status;
  const terminal = status ? TERMINAL.has(status) : false;
  const hasReport = Boolean(detail.data?.report_id);

  useEffect(() => {
    autoOpenedReport.current = false;
    setActiveTab("overview");
    setSelectedClaimId(null);
    setEvidenceIds([]);
  }, [analysisId]);

  useEffect(() => {
    if (hasReport && !autoOpenedReport.current) {
      autoOpenedReport.current = true;
      setActiveTab("report");
    }
  }, [hasReport, analysisId]);

  useEffect(() => {
    if (status && TERMINAL.has(status)) {
      queryClient.invalidateQueries({ queryKey: ["analyses"] });
    }
  }, [status, queryClient]);

  const report = useQuery({
    queryKey: ["report", analysisId, detail.data?.report_id],
    queryFn: () => api.report(analysisId),
    enabled: Boolean(analysisId && hasReport),
    retry: false,
  });
  const evidence = useQuery({
    queryKey: ["evidence", analysisId],
    queryFn: () => api.evidence(analysisId),
    enabled: Boolean(analysisId && (hasReport || terminal)),
    retry: false,
  });
  const collab = useQuery({
    queryKey: ["collaboration", analysisId],
    queryFn: () => api.collaboration(analysisId),
    enabled: Boolean(analysisId),
  });

  useEffect(() => {
    if (terminal) {
      queryClient.invalidateQueries({ queryKey: ["report", analysisId] });
      queryClient.invalidateQueries({ queryKey: ["evidence", analysisId] });
      queryClient.invalidateQueries({ queryKey: ["collaboration", analysisId] });
    }
  }, [terminal, analysisId, queryClient]);

  if (detail.isLoading) return <Card loading />;
  if (detail.isError || !detail.data) {
    return (
      <div>
        <Button icon={<ArrowLeftOutlined />} onClick={() => navigate("/analysis")} className="mb-12">返回列表</Button>
        <Alert type="error" showIcon message="无法加载分析详情" description={formatError(detail.error)} />
      </div>
    );
  }
  const data = detail.data;
  const isDegraded = data.status === "DEGRADED" || data.degraded;
  const isBlocked = ["BLOCKED", "FAILED"].includes(data.status);
  const onSelectClaim = (claim: Claim) => {
    setSelectedClaimId(claim.claim_id);
    setEvidenceIds(claim.evidence_ids ?? []);
    setDrawerOpen(true);
  };

  const traceTab = (
    <div className="stack">
      <Card size="small" title="处理记录">
        <TraceTimeline runId={data.run_id} taskStatus={data.status} scene={data.scene} live />
      </Card>
      <Row gutter={16}>
        <Col xs={24} lg={10}><BudgetCard budget={data.budget} /></Col>
        <Col xs={24} lg={14}>
          <Card size="small" title="当前任务节点">
            <Table
              rowKey="agent_role"
              size="small"
              pagination={false}
              dataSource={data.nodes}
              columns={[
                { title: "角色", dataIndex: "agent_role", render: (r: string) => <span title={r}>{roleLabel(r, data.scene)}</span> },
                { title: "状态", dataIndex: "status", render: (s: string) => { const meta = nodeStatusDisplay(s); return <Tag color={meta.color}>{meta.label}</Tag>; } },
                { title: "跳过原因", dataIndex: "skip_reason", render: (v: string) => v ? <span title={v}>{skipReasonLabel(v)}</span> : "—" },
                { title: "错误码", dataIndex: "error_code", render: (v: string) => v ? <Tag color="red">{v}</Tag> : "—" },
              ]}
            />
          </Card>
        </Col>
      </Row>
    </div>
  );

  return (
    <div>
      <div className="page-header">
        <div>
          <Space size={8} wrap>
            <Button size="small" icon={<ArrowLeftOutlined />} onClick={() => navigate("/analysis")}>返回</Button>
            <h1 className="page-title" style={{ marginBottom: 0 }}>分析详情</h1>
            {(() => { const meta = analysisStatusDisplay(data.status); return <Tag color={meta.color}>{meta.label}</Tag>; })()}
            <Tag>v{data.plan_version}</Tag>
            <Tooltip title={modeDescription(data.mode) || undefined}>
              <Tag>{modeLabel(data.mode)}</Tag>
            </Tooltip>
            {data.effective_mode && data.effective_mode !== data.mode && (
              <Tooltip title="模型调用或校验未通过时自动降级，实际结论来自规则模式">
                <Tag color="orange">实际：{modeLabel(data.effective_mode)}</Tag>
              </Tooltip>
            )}
          </Space>
          <div className="page-subtitle mt-8">{data.question}</div>
          {modeDescription(data.mode) && <div className="identity-meta mt-8">{modeDescription(data.mode)}</div>}
        </div>
        <Button icon={<ReloadOutlined />} onClick={() => { detail.refetch(); report.refetch(); evidence.refetch(); collab.refetch(); }} loading={detail.isFetching}>
          刷新
        </Button>
      </div>

      {isDegraded && (
        <Alert
          type="warning" showIcon className="alert-banner"
          message={degradedReasonLabel(data.degraded_reason)}
          description={(
            <div>
              <div>模型能力降级后只保留可核验的规则结论，不应当作完整成功结果使用。</div>
              <details className="tech-details">
                <summary>技术明细</summary>
                <div>原因码：{data.degraded_reason ?? String(data.budget?.error_code ?? "见预算明细")}；请求模式 {modeLabel(data.mode)}，实际模式 {modeLabel(data.effective_mode || "rule")}。</div>
              </details>
            </div>
          )}
        />
      )}
      {isBlocked && (
        <Alert
          type="error" showIcon className="alert-banner"
          message={`分析未成功（${data.status}）`}
          description={`原因码：${String(data.budget?.error_code ?? "见处理进度 / 节点错误码")}。没有可交付的正式报告时，请查看处理进度与协作轨迹。`}
        />
      )}

      <Tabs
        activeKey={activeTab}
        onChange={setActiveTab}
        items={[
          {
            key: "overview",
            label: "概览",
            children: (
              <Row gutter={16}>
                <Col xs={24} lg={14}>
                  <Card size="small" title="任务信息" style={{ marginBottom: 16 }}>
                    <Descriptions size="small" column={1} bordered>
                      <Descriptions.Item label="分析 ID"><span className="mono">{data.analysis_id}</span></Descriptions.Item>
                      <Descriptions.Item label="会话 / 运行"><span className="mono">{emptyDash(data.session_id)} / {emptyDash(data.run_id)}</span></Descriptions.Item>
                      <Descriptions.Item label="报告 ID"><span className="mono">{emptyDash(data.report_id)}</span></Descriptions.Item>
                      <Descriptions.Item label="快照 ID"><span className="mono">{emptyDash(data.snapshot_id)}</span></Descriptions.Item>
                      <Descriptions.Item label="摘要">
                        {data.summary || (terminal ? "本次运行未生成摘要" : (
                          <Space size={6}>
                            <Spin size="small" />
                            <span>分析进行中，完成后自动展示答案…</span>
                          </Space>
                        ))}
                      </Descriptions.Item>
                      <Descriptions.Item label="创建 / 完成">{fmtTime(data.created_at)} / {fmtTime(data.finished_at)}</Descriptions.Item>
                    </Descriptions>
                  </Card>
                  <Card size="small" title="任务节点">
                    <Table
                      rowKey="agent_role"
                      size="small"
                      pagination={false}
                      dataSource={data.nodes}
                      columns={[
                        { title: "角色", dataIndex: "agent_role", render: (r: string) => <Tag color="geekblue" title={r}>{roleLabel(r, data.scene)}</Tag> },
                        { title: "状态", dataIndex: "status", render: (s: string) => { const meta = nodeStatusDisplay(s); return <Tag color={meta.color}>{meta.label}</Tag>; } },
                        { title: "跳过原因", dataIndex: "skip_reason", render: (v: string) => v ? <span title={v}>{skipReasonLabel(v)}</span> : "—" },
                        { title: "错误码", dataIndex: "error_code", render: (v: string) => v ? <Tag color="red">{v}</Tag> : "—" },
                        { title: "开始 / 结束", render: (_: unknown, n: PlanNode) => <span className="mono">{fmtTime(n.started_at)}<br />{fmtTime(n.ended_at)}</span> },
                      ]}
                    />
                  </Card>
                </Col>
                <Col xs={24} lg={10}>
                  <BudgetCard budget={data.budget} />
                  <Card size="small" title="下一步" className="mt-16">
                    <Space direction="vertical">
                      {hasReport && (
                        <Button type="primary" onClick={() => setActiveTab("report")}>
                          查看完整报告与引用
                        </Button>
                      )}
                      <Button icon={<DatabaseOutlined />} disabled={!hasReport} onClick={() => { setEvidenceIds([]); setDrawerOpen(true); }}>
                        查看证据与查询血缘
                      </Button>
                      <Typography.Text type="secondary">
                        {hasReport
                          ? "报告已生成；如需核对结论，请在「报告与引用」页点击任意声明，可按 evidence_id 精确筛选证据与 SQL 血缘。"
                          : "分析进行中，完成后会自动打开「报告与引用」并展示答案。"}
                      </Typography.Text>
                    </Space>
                  </Card>
                </Col>
              </Row>
            ),
          },
          {
            key: "report",
            label: "报告与引用",
            children: !hasReport ? (
              terminal ? (
                <Card size="small">
                  <Empty description="本次运行没有生成报告（可能被阻塞或失败），请查看处理进度与协作轨迹。" />
                </Card>
              ) : (
                <Card size="small">
                  <div className="analysis-waiting">
                    <Spin />
                    <Typography.Text type="secondary">分析进行中，完成后会自动展示报告与引用…</Typography.Text>
                  </div>
                </Card>
              )
            ) : report.isLoading ? <Card loading /> : report.isError ? (
              <Alert type="error" showIcon message="报告加载失败" description={formatError(report.error)} />
            ) : report.data ? (
              <ReportView report={report.data} selectedClaimId={selectedClaimId} onSelectClaim={onSelectClaim} />
            ) : null,
          },
          { key: "events", label: "处理进度", children: traceTab },
          {
            key: "collab",
            label: `协作轨迹${collab.data ? `（${collab.data.plans.length} 版）` : ""}`,
            children: collab.isLoading ? <Card loading /> : collab.isError ? (
              <Alert type="error" showIcon message="协作轨迹加载失败" description={formatError(collab.error)} />
            ) : collab.data ? (
              <div className="stack">
                <BudgetCard budget={collab.data.budget} title="协作共享预算" />
                {collab.data.plans.length === 0 ? <Empty description="暂无计划轨迹" /> : (
                  <Tabs
                    type="card"
                    items={collab.data.plans.map((p) => ({
                      key: String(p.plan_version),
                      label: `计划 v${p.plan_version}${p.reason ? "（重规划）" : ""}`,
                      children: <PlanPanel plan={p} scene={data.scene} />,
                    }))}
                  />
                )}
              </div>
            ) : null,
          },
        ]}
      />

      <EvidenceDrawer
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        analysisId={analysisId}
        evidence={evidence.data}
        loading={evidence.isLoading}
        error={evidence.isError ? formatError(evidence.error) : null}
        evidenceIds={evidenceIds}
        onClearFilter={() => setEvidenceIds([])}
      />
    </div>
  );
}