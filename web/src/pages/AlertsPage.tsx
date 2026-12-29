import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, App, Button, Card, Col, Descriptions, Input, Row, Select, Space, Table, Tabs, Tag, Typography } from "antd";
import { ReloadOutlined, SearchOutlined } from "@ant-design/icons";
import { api, emptyDash, fmtTime, formatError, identityScope, loadIdentity } from "../api/client";
import type { AlertItem, Observation } from "../api/types";
import ProposalCompare from "../components/ProposalCompare";
import {
  alertStatusDisplay, entityTypeLabel, observationStatusDisplay, sceneLabel,
} from "../presentation";

function JsonCell({ value }: { value: unknown }) {
  if (value === null || value === undefined) return <span className="muted">—</span>;
  if (typeof value !== "object") return <span>{String(value)}</span>;
  if (Object.keys(value as Record<string, unknown>).length === 0) return <span className="muted">—</span>;
  return (
    <details className="tech-details" style={{ marginTop: 0 }}>
      <summary>查看</summary>
      <div className="code-block">{JSON.stringify(value, null, 2)}</div>
    </details>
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
    { title: "预警 ID", dataIndex: "alert_id", width: 170, render: (v: string) => <span className="mono">{v}</span> },
    { title: "状态", dataIndex: "status", width: 90, render: (v: string) => { const meta = alertStatusDisplay(v); return <Tag color={meta.color} title={v}>{meta.label}</Tag>; } },
    { title: "场景", dataIndex: "scene", width: 130, render: (v: string) => <Tag color="geekblue" title={v}>{sceneLabel(v)}</Tag> },
    { title: "对象", width: 220, render: (_: unknown, r: AlertItem) => <span><Tag title={emptyDash(r.object_type)}>{entityTypeLabel(r.object_type)}</Tag><span className="mono">{emptyDash(r.object_id)}</span></span> },
    { title: "时间窗 / 规则版本", width: 210, render: (_: unknown, r: AlertItem) => <span className="mono">{emptyDash(r.window_key)}<br />{emptyDash(r.rule_version)}</span> },
    { title: "认领 / 关闭", width: 200, render: (_: unknown, r: AlertItem) => <span className="mono">{r.claimed_by ? `${r.claimed_by} @ ${fmtTime(r.claimed_at)}` : "未认领"}<br />{r.closed_at ? fmtTime(r.closed_at) : "未关闭"}</span> },
    { title: "创建时间", dataIndex: "created_at", width: 150, render: (v: string) => <span className="mono">{fmtTime(v)}</span> },
    {
      title: "操作", fixed: "right" as const, width: 240,
      render: (_: unknown, r: AlertItem) => {
        const objectType = String(r.object_type ?? "").toUpperCase();
        const objectId = String(r.object_id ?? "");
        const maybeProposal = objectType.includes("PROPOSAL") || objectId.startsWith("PRP");
        return (
          <Space size={4} wrap>
            <Button size="small" disabled={r.status !== "OPEN"} loading={claim.isPending} onClick={() => confirmClaim(r)}>认领</Button>
            <Button size="small" danger disabled={r.status === "CLOSED"} loading={close.isPending} onClick={() => confirmClose(r)}>关闭</Button>
            {maybeProposal && <Button size="small" type="link" onClick={() => openProposal(objectId)}>查看方案</Button>}
          </Space>
        );
      },
    },
  ];

  const observationColumns = [
    { title: "效果记录", dataIndex: "effect_id", width: 180, render: (v: string) => <span className="mono">{v}</span> },
    { title: "状态", dataIndex: "status", width: 130, render: (v: string) => { const meta = observationStatusDisplay(v); return <Tag color={meta.color} title={v}>{meta.label}</Tag>; } },
    { title: "指标", dataIndex: "metric_key", width: 190, render: (v: string) => <span className="mono">{v}</span> },
    { title: "方案 / 变更", width: 220, render: (_: unknown, r: Observation) => <span className="mono">{emptyDash(r.proposal_id)}<br />{emptyDash(r.change_id)}</span> },
    { title: "基线", render: (_: unknown, r: Observation) => <JsonCell value={r.baseline} /> },
    { title: "观察窗口", render: (_: unknown, r: Observation) => <JsonCell value={r.window} /> },
    { title: "观测值", render: (_: unknown, r: Observation) => <JsonCell value={r.observed} /> },
    { title: "混杂因素", render: (_: unknown, r: Observation) => <JsonCell value={r.confounders} /> },
    { title: "创建时间", dataIndex: "created_at", width: 150, render: (v: string) => <span className="mono">{fmtTime(v)}</span> },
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
                <Space wrap style={{ marginBottom: 12 }}>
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
                  <Typography.Text type="secondary">认领/关闭按钮均需二次确认，服务端校验当前环境与权限。</Typography.Text>
                </Space>
                {alerts.isError && <Alert type="error" showIcon className="mb-12" message={formatError(alerts.error)} />}
                <Table
                  rowKey="alert_id"
                  size="small"
                  loading={alerts.isLoading}
                  dataSource={alerts.data?.items ?? []}
                  columns={alertColumns as never}
                  pagination={{ pageSize: 12, showSizeChanger: false }}
                  scroll={{ x: 1400 }}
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
                        接口：GET /api/v1/proposals/&#123;id&#125;?version=N；返回历史版本、同快照候选与选中项。
                        也可以从预警行（对象类型为 PROPOSAL）直接打开关联方案。
                      </Typography.Paragraph>
                    </Space>
                  </Card>
                </Col>
                <Col xs={24} xl={17}>
                  {proposal.isError && <Alert type="error" showIcon className="mb-12" message="方案加载失败" description={formatError(proposal.error)} />}
                  {!activeProposalId ? (
                    <Card size="small"><Typography.Text type="secondary">输入方案 ID 后查看方案详情、候选比较表与历史版本。</Typography.Text></Card>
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
                <Space wrap style={{ marginBottom: 12 }}>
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
                  <Descriptions size="small" column={1} style={{ marginTop: 8 }}>
                    <Descriptions.Item label="数据未到齐">观察窗口数据尚未到齐，不得写成已见效或失败。</Descriptions.Item>
                    <Descriptions.Item label="已观测">已到齐并记录观测值、窗口与混杂因素；需结合混杂因素审阅。</Descriptions.Item>
                  </Descriptions>
                </Space>
                {observations.isError && <Alert type="error" showIcon className="mb-12" message={formatError(observations.error)} />}
                <Table
                  rowKey="effect_id"
                  size="small"
                  loading={observations.isLoading}
                  dataSource={filteredObs}
                  columns={observationColumns as never}
                  pagination={{ pageSize: 10, showSizeChanger: false }}
                  scroll={{ x: 1650 }}
                  locale={{ emptyText: "暂无效果记录（执行并生成 effect_record 后出现）" }}
                />
              </Card>
            ),
          },
        ]}
      />
    </div>
  );
}