import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, App, Button, Card, Col, Descriptions, Drawer, Empty, Input, Row, Select, Space, Table, Tabs, Tag, Typography } from "antd";
import { ReloadOutlined, SearchOutlined } from "@ant-design/icons";
import { api, emptyDash, fmtTime, formatError, identityScope, loadIdentity } from "../api/client";
import type { AlertItem, Observation } from "../api/types";
import ProposalCompare from "../components/ProposalCompare";
import {
  alertStatusDisplay, entityTypeLabel, observationStatusDisplay, sceneLabel,
} from "../presentation";

function ObservationValue({ value }: { value: unknown }) {
  if (value === null || value === undefined) return <span className="muted">—</span>;
  if (typeof value !== "object") return <span>{String(value)}</span>;
  if (Object.keys(value as Record<string, unknown>).length === 0) return <span className="muted">—</span>;
  return <pre className="code-block" style={{ margin: 0 }}>{JSON.stringify(value, null, 2)}</pre>;
}

function ObservationDrawer({ observation, onClose }: { observation: Observation | null; onClose: () => void }) {
  const meta = observation ? observationStatusDisplay(observation.status) : null;
  return (
    <Drawer
      open={Boolean(observation)}
      onClose={onClose}
      title={observation ? `效果观察 · ${observation.effect_id}` : "效果观察"}
      width={580}
    >
      {observation && meta && (
        <div>
          <Space wrap size={6} style={{ marginBottom: 12 }}>
            <Tag color={meta.color}>{meta.label}</Tag>
            <span className="mono">{emptyDash(observation.metric_key)}</span>
          </Space>
          <Descriptions size="small" column={1} bordered style={{ marginBottom: 16 }}>
            <Descriptions.Item label="方案 ID"><span className="mono">{emptyDash(observation.proposal_id)}</span></Descriptions.Item>
            <Descriptions.Item label="变更 ID"><span className="mono">{emptyDash(observation.change_id)}</span></Descriptions.Item>
            <Descriptions.Item label="创建时间">{fmtTime(observation.created_at)}</Descriptions.Item>
          </Descriptions>
          <div className="observation-json-block">
            <div className="section-label">基线</div>
            <ObservationValue value={observation.baseline} />
          </div>
          <div className="observation-json-block">
            <div className="section-label">观察窗口</div>
            <ObservationValue value={observation.window} />
          </div>
          <div className="observation-json-block">
            <div className="section-label">观测值</div>
            <ObservationValue value={observation.observed} />
          </div>
          <div className="observation-json-block">
            <div className="section-label">混杂因素</div>
            <ObservationValue value={observation.confounders} />
          </div>
        </div>
      )}
    </Drawer>
  );
}

export default function AlertsPage() {
  const identity = loadIdentity()!;
  const scope = identityScope(identity);
  const { message, modal } = App.useApp();
  const queryClient = useQueryClient();
  const [statusFilter, setStatusFilter] = useState<string>("ALL");
  const [obsFilter, setObsFilter] = useState<string>("ALL");
  const [proposalInput, setProposalInput] = useState("");
  const [activeProposalId, setActiveProposalId] = useState("");
  const [activeVersion, setActiveVersion] = useState<number | undefined>(undefined);
  const [activeTab, setActiveTab] = useState("alerts");
  const [selectedObservation, setSelectedObservation] = useState<Observation | null>(null);

  const alerts = useQuery({
    queryKey: ["alerts", ...scope, statusFilter],
    queryFn: () => api.alerts(statusFilter === "ALL" ? undefined : statusFilter),
    refetchInterval: 20000,
  });
  const observations = useQuery({
    queryKey: ["observations", ...scope, obsFilter],
    queryFn: () => api.observations(),
    refetchInterval: 20000,
  });
  const proposal = useQuery({
    queryKey: ["proposal", ...scope, activeProposalId, activeVersion],
    queryFn: () => api.proposal(activeProposalId, activeVersion),
    enabled: Boolean(activeProposalId),
    retry: false,
  });

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ["alerts"] });
    queryClient.invalidateQueries({ queryKey: ["overview"] });
  };

  const claim = useMutation({
    mutationFn: (id: string) => api.claimAlert(id),
    onSuccess: () => { message.success("预警已认领"); invalidate(); },
    onError: (err) => message.error(formatError(err)),
  });
  const close = useMutation({
    mutationFn: (id: string) => api.closeAlert(id),
    onSuccess: () => { message.success("预警已关闭"); invalidate(); },
    onError: (err) => message.error(formatError(err)),
  });

  const openProposal = (id: string) => {
    setProposalInput(id);
    setActiveProposalId(id);
    setActiveVersion(undefined);
    setActiveTab("proposal");
  };

  const confirmClaim = (alert: AlertItem) => {
    modal.confirm({
      title: "确认认领该预警？",
      content: <span>预警 <span className="mono">{alert.alert_id}</span>（{emptyDash(alert.scene)} / {emptyDash(alert.object_type)} / {emptyDash(alert.object_id)}）将标记为 CLAIMED，认领人记为当前登录用户。</span>,
      okText: "确认认领",
      cancelText: "取消",
      onOk: () => claim.mutateAsync(alert.alert_id).catch(() => undefined),
    });
  };
  const confirmClose = (alert: AlertItem) => {
    modal.confirm({
      title: "确认关闭该预警？",
      content: <span>预警 <span className="mono">{alert.alert_id}</span> 将标记为 CLOSED，关闭动作写入审计账本且不可通过前端撤销。</span>,
      okText: "确认关闭",
      okButtonProps: { danger: true },
      cancelText: "取消",
      onOk: () => close.mutateAsync(alert.alert_id).catch(() => undefined),
    });
  };

  const alertColumns = [
    { title: "预警 ID", dataIndex: "alert_id", width: 150, render: (v: string) => <span className="mono">{v}</span> },
    { title: "状态", dataIndex: "status", width: 88, render: (v: string) => { const meta = alertStatusDisplay(v); return <Tag color={meta.color} title={v}>{meta.label}</Tag>; } },
    { title: "场景", dataIndex: "scene", width: 110, render: (v: string) => <Tag color="geekblue" title={v}>{sceneLabel(v)}</Tag> },
    {
      title: "对象", width: 210,
      render: (_: unknown, r: AlertItem) => (
        <span><Tag title={emptyDash(r.object_type)}>{entityTypeLabel(r.object_type)}</Tag><span className="mono">{emptyDash(r.object_id)}</span></span>
      ),
    },
    {
      title: "处理进度", width: 150,
      render: (_: unknown, r: AlertItem) => (
        <div>
          <div>{r.claimed_by ? `已认领 · ${r.claimed_by}` : "未认领"}</div>
          <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>{r.closed_at ? "已关闭" : "未关闭"}</div>
        </div>
      ),
    },
    {
      title: "操作", width: 190,
      render: (_: unknown, r: AlertItem) => {
        const objectType = String(r.object_type ?? "").toUpperCase();
        const objectId = String(r.object_id ?? "");
        const maybeProposal = objectType.includes("PROPOSAL") || objectId.startsWith("PRP");
        return (
          <Space size={4} wrap>
            <Button className="table-action-btn" disabled={r.status !== "OPEN"} loading={claim.isPending} onClick={() => confirmClaim(r)}>认领</Button>
            <Button className="table-action-btn" danger disabled={r.status === "CLOSED"} loading={close.isPending} onClick={() => confirmClose(r)}>关闭</Button>
            {maybeProposal && <Button className="table-action-btn" type="link" onClick={() => openProposal(objectId)}>查看方案</Button>}
          </Space>
        );
      },
    },
  ];

  const observationColumns = [
    { title: "效果记录", dataIndex: "effect_id", width: 165, render: (v: string) => <span className="mono">{v}</span> },
    { title: "状态", dataIndex: "status", width: 120, render: (v: string) => { const meta = observationStatusDisplay(v); return <Tag color={meta.color} title={v}>{meta.label}</Tag>; } },
    { title: "指标", dataIndex: "metric_key", width: 180, render: (v: string) => <span className="mono" style={{ wordBreak: "break-word" }}>{emptyDash(v)}</span> },
    {
      title: "方案 / 变更", width: 215,
      render: (_: unknown, r: Observation) => (
        <div className="mono" style={{ fontSize: 12, lineHeight: 1.5 }}>
          <div>{emptyDash(r.proposal_id)}</div>
          <div className="muted">{emptyDash(r.change_id)}</div>
        </div>
      ),
    },
    { title: "创建时间", dataIndex: "created_at", width: 140, render: (v: string) => <span className="mono">{fmtTime(v)}</span> },
    {
      title: "操作", width: 110,
      render: (_: unknown, r: Observation) => (
        <Button className="table-action-btn" onClick={() => setSelectedObservation(r)}>查看详情</Button>
      ),
    },
  ];

  const filteredObs = (observations.data?.items ?? []).filter((o) => obsFilter === "ALL" || o.status === obsFilter);

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">预警与方案</h1>
          <div className="page-subtitle">预警认领/关闭、方案历史版本与同快照候选比较、执行后效果观察（数据未到齐不写成已见效或失败）。</div>
        </div>
        <Button icon={<ReloadOutlined />} onClick={() => { alerts.refetch(); observations.refetch(); proposal.refetch(); }} loading={alerts.isFetching}>刷新</Button>
      </div>

      <Tabs
        activeKey={activeTab}
        onChange={setActiveTab}
        items={[
          {
            key: "alerts",
            label: `预警列表（${alerts.data?.count ?? 0}）`,
            children: (
              <Card size="small">
                <div className="filter-bar">
                  <Space size={8} wrap>
                    <span>状态筛选</span>
                    <Select
                      value={statusFilter}
                      style={{ width: 140 }}
                      onChange={setStatusFilter}
                      options={[
                        { value: "ALL", label: "全部" }, { value: "OPEN", label: "待处理" },
                        { value: "CLAIMED", label: "已认领" }, { value: "CLOSED", label: "已关闭" },
                      ]}
                    />
                  </Space>
                  <span className="filter-hint">展开行可查看时间窗、规则版本与认领/关闭时间；写操作均需二次确认。</span>
                </div>
                {alerts.isError && <Alert type="error" showIcon className="mb-12" message={formatError(alerts.error)} />}
                <Table
                  rowKey="alert_id"
                  size="small"
                  loading={alerts.isLoading}
                  dataSource={alerts.data?.items ?? []}
                  columns={alertColumns as never}
                  pagination={{ pageSize: 12, showSizeChanger: false }}
                  scroll={{ x: 900 }}
                  expandable={{
                    expandedRowRender: (r: AlertItem) => (
                      <div className="alert-expanded-grid">
                        <div className="alert-expanded-item">
                          <span className="alert-expanded-label">时间窗</span>
                          <span className="alert-expanded-value mono">{emptyDash(r.window_key)}</span>
                        </div>
                        <div className="alert-expanded-item">
                          <span className="alert-expanded-label">规则版本</span>
                          <span className="alert-expanded-value mono">{emptyDash(r.rule_version)}</span>
                        </div>
                        <div className="alert-expanded-item">
                          <span className="alert-expanded-label">认领人 / 时间</span>
                          <span className="alert-expanded-value">
                            {r.claimed_by ? `${r.claimed_by} · ${fmtTime(r.claimed_at)}` : "未认领"}
                          </span>
                        </div>
                        <div className="alert-expanded-item">
                          <span className="alert-expanded-label">关闭时间</span>
                          <span className="alert-expanded-value mono">{r.closed_at ? fmtTime(r.closed_at) : "未关闭"}</span>
                        </div>
                        <div className="alert-expanded-item">
                          <span className="alert-expanded-label">创建时间</span>
                          <span className="alert-expanded-value mono">{fmtTime(r.created_at)}</span>
                        </div>
                      </div>
                    ),
                    expandRowByClick: true,
                  }}
                  locale={{ emptyText: "当前筛选条件下没有预警" }}
                />
              </Card>
            ),
          },
          {
            key: "proposal",
            label: "方案与候选比较",
            children: (
              <Row gutter={16}>
                <Col xs={24} xl={7}>
                  <Card size="small" title="按方案 ID 查询">
                    <Space direction="vertical" className="full-width">
                      <Input
                        value={proposalInput}
                        onChange={(e) => setProposalInput(e.target.value)}
                        placeholder="PRP-..."
                        allowClear
                        onPressEnter={() => { setActiveVersion(undefined); setActiveProposalId(proposalInput.trim()); }}
                      />
                      <Button type="primary" icon={<SearchOutlined />} block disabled={!proposalInput.trim()} onClick={() => { setActiveVersion(undefined); setActiveProposalId(proposalInput.trim()); }}>
                        查询方案版本与候选
                      </Button>
                      <Typography.Paragraph type="secondary" style={{ marginBottom: 0 }}>
                        可从「预警列表」的“查看方案”直接打开；也可以输入方案编号，查看历史版本、同快照候选与选中项。
                      </Typography.Paragraph>
                    </Space>
                  </Card>
                </Col>
                <Col xs={24} xl={17}>
                  {proposal.isError && <Alert type="error" showIcon className="mb-12" message="方案加载失败" description={formatError(proposal.error)} />}
                  {!activeProposalId ? (
                    <Card size="small">
                      <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="尚未选择方案">
                        <Button onClick={() => setActiveTab("alerts")}>去预警列表选择</Button>
                      </Empty>
                    </Card>
                  ) : (
                    <ProposalCompare
                      data={proposal.data}
                      loading={proposal.isLoading}
                      onSelectVersion={(v) => setActiveVersion(v)}
                    />
                  )}
                </Col>
              </Row>
            ),
          },
          {
            key: "observations",
            label: `效果观察（${filteredObs.length}）`,
            children: (
              <Card size="small">
                <div className="filter-bar">
                  <Space size={8} wrap>
                    <span>状态筛选</span>
                    <Select
                      value={obsFilter}
                      style={{ width: 160 }}
                      onChange={setObsFilter}
                      options={[
                        { value: "ALL", label: "全部" }, { value: "PENDING_DATA", label: "数据未到齐" },
                        { value: "OBSERVED", label: "已观测" },
                      ]}
                    />
                  </Space>
                  <span className="filter-hint">数据未到齐不写成已见效或失败；已观测需在详情中结合混杂因素审阅。</span>
                </div>
                {observations.isError && <Alert type="error" showIcon className="mb-12" message={formatError(observations.error)} />}
                <Table
                  rowKey="effect_id"
                  size="small"
                  loading={observations.isLoading}
                  dataSource={filteredObs}
                  columns={observationColumns as never}
                  pagination={{ pageSize: 10, showSizeChanger: false }}
                  scroll={{ x: 930 }}
                  locale={{ emptyText: "暂无效果记录（执行并生成 effect_record 后出现）" }}
                />
              </Card>
            ),
          },
        ]}
      />
      <ObservationDrawer observation={selectedObservation} onClose={() => setSelectedObservation(null)} />
    </div>
  );
}
