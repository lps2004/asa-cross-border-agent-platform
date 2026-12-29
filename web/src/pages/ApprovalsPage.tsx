import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, App, Button, Card, Col, Descriptions, Input, Row, Select, Space, Table, Tabs, Tag, Typography } from "antd";
import { PlayCircleOutlined, ReloadOutlined, SearchOutlined } from "@ant-design/icons";
import { useSearchParams } from "react-router-dom";
import { api, emptyDash, fmtMoney, fmtTime, formatError, loadIdentity } from "../api/client";
import type { WorkbenchApproval, WorkbenchReceipt } from "../api/types";
import ApprovalDrawer from "../components/ApprovalDrawer";
import ReconcileSummary from "../components/ReconcileSummary";

function gateColor(status: string): string {
  if (status === "APPROVED") return "green";
  if (status === "REJECTED") return "red";
  if (status === "PENDING") return "orange";
  return "default";
}

function receiptStateColor(state: string): string {
  if (state === "SUCCEEDED") return "green";
  if (state === "UNKNOWN") return "orange";
  if (state === "FAILED") return "red";
  if (state === "EXECUTING") return "processing";
  return "default";
}

function verifyColor(state?: string | null): string {
  if (!state) return "default";
  if (["MATCH", "OK", "VERIFIED", "PASS"].includes(state)) return "green";
  if (["MISMATCH", "FAILED", "FAIL"].includes(state)) return "red";
  return "gold";
}

export default function ApprovalsPage() {
  const { message, modal } = App.useApp();
  const identity = loadIdentity()!;
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const canManaged = identity.roles.includes("MANAGER") || identity.roles.includes("ADMIN");
  const canExecuteRole = identity.roles.includes("EXECUTOR") || identity.roles.includes("ADMIN");
  const [scope, setScope] = useState<"managed" | "mine">(canManaged ? "managed" : "mine");
  const [selected, setSelected] = useState<WorkbenchApproval | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [changeInput, setChangeInput] = useState("");
  const [lookupId, setLookupId] = useState("");
  const [lastApplyResult, setLastApplyResult] = useState<Record<string, unknown> | null>(null);
  const activeTab = searchParams.get("tab") ?? "queue";

  const approvals = useQuery({
    queryKey: ["approvals", scope],
    queryFn: () => api.approvals(scope),
    refetchInterval: 15000,
  });
  const receipts = useQuery({ queryKey: ["receipts"], queryFn: api.receipts, refetchInterval: 15000 });
  const verifications = useQuery({ queryKey: ["verifications"], queryFn: api.verifications, refetchInterval: 20000 });
  const reconcile = useQuery({ queryKey: ["reconcile"], queryFn: api.reconcile, refetchInterval: 30000 });
  const changeLookup = useQuery({
    queryKey: ["change", lookupId],
    queryFn: () => api.change(lookupId),
    enabled: Boolean(lookupId),
    retry: false,
  });

  const refreshExecution = () => {
    queryClient.invalidateQueries({ queryKey: ["approvals"] });
    queryClient.invalidateQueries({ queryKey: ["receipts"] });
    queryClient.invalidateQueries({ queryKey: ["verifications"] });
    queryClient.invalidateQueries({ queryKey: ["reconcile"] });
    queryClient.invalidateQueries({ queryKey: ["overview"] });
    if (lookupId) queryClient.invalidateQueries({ queryKey: ["change", lookupId] });
  };

  const apply = useMutation({
    mutationFn: (changeId: string) => api.applyChange(changeId),
    onSuccess: (result) => {
      setLastApplyResult(result);
      const state = String(result.state ?? "");
      if (state === "UNKNOWN") message.warning("执行结果 UNKNOWN：待确认，不等同失败，请轮询回执或按需允许重发");
      else if (state === "FAILED") message.error(`执行失败：${String(result.error_code ?? "见回执")}`);
      else message.success(`执行返回状态：${state || "已提交"}`);
      refreshExecution();
    },
    onError: (err) => message.error(formatError(err)),
  });
  const poll = useMutation({
    mutationFn: ({ id, allowResend }: { id: string; allowResend: boolean }) => api.pollReceipt(id, allowResend),
    onSuccess: (res) => { message.success(`回执轮询完成：${String(res.state ?? res.verify_state ?? "已更新")}`); refreshExecution(); },
    onError: (err) => message.error(formatError(err)),
  });
  const verify = useMutation({
    mutationFn: (id: string) => api.verifyChange(id),
    onSuccess: (res) => { message.success(`核对完成：${String(res.verify_state ?? "已更新")}`); refreshExecution(); },
    onError: (err) => message.error(formatError(err)),
  });

  const confirmApply = (changeId: string, label?: string) => {
    modal.confirm({
      title: "确认触发受控执行？",
      content: (
        <div>
          <p>变更 <span className="mono">{changeId}</span>{label ? `（${label}）` : ""}</p>
          <p>服务端将以 X01 执行身份调用受控执行服务，幂等键 = change_id，0 或 1 次写。仅已批准且未过期的 gate 允许执行；角色/审批绕过由服务端拒绝。</p>
          <p>若返回 UNKNOWN，页面会高亮为待确认而不是失败，不会自动重发。</p>
        </div>
      ),
      okText: "确认执行",
      cancelText: "取消",
      onOk: async () => {
        try { await apply.mutateAsync(changeId); } catch { /* handled in onError */ }
      },
    });
  };

  const confirmResend = (changeId: string) => {
    modal.confirm({
      title: "确认允许重发回执查询？",
      content: <span>仅对 <span className="mono">UNKNOWN</span> 状态生效：poll-receipt 携带 allow_resend=true，由后端按幂等键确认是否重发，不会重复写业务数据。change <span className="mono">{changeId}</span></span>,
      okText: "确认允许重发",
      okButtonProps: { danger: true },
      cancelText: "取消",
      onOk: async () => {
        try { await poll.mutateAsync({ id: changeId, allowResend: true }); } catch { /* handled */ }
      },
    });
  };

  const pending = (approvals.data?.items ?? []).filter((a) => a.status === "PENDING");
  const queueItems = approvals.data?.items ?? [];
  const receiptItems = receipts.data?.items ?? [];
  const verificationItems = verifications.data?.items ?? [];
  const unknownCount = receiptItems.filter((r) => r.state === "UNKNOWN").length;

  const queueColumns = [
    { title: "Gate / Change", width: 250, render: (_: unknown, r: WorkbenchApproval) => <span className="mono break">{r.gate_id}<br />{r.change_id}</span> },
    { title: "状态", dataIndex: "status", width: 100, render: (v: string) => <Tag color={gateColor(v)}>{v}</Tag> },
    { title: "动作 / 风险", width: 190, render: (_: unknown, r: WorkbenchApproval) => <Space size={4} wrap><Tag color="geekblue">{r.action}</Tag><Tag color={r.risk_tier === "HIGH" ? "red" : "blue"}>{r.risk_tier}</Tag>{r.risk_tier === "HIGH" && <Tag color="volcano">双人审批提示</Tag>}</Space> },
    { title: "金额", dataIndex: "amount_cents", width: 120, render: (v: number | null) => fmtMoney(v) },
    { title: "申请人", dataIndex: "user_id", width: 90 },
    { title: "过期时间", dataIndex: "expires_at", width: 160, render: (v: string) => { const expired = v ? new Date(v).getTime() < Date.now() : false; return <span className="mono">{fmtTime(v)} {expired && <Tag color="red">已过期</Tag>}</span>; } },
    { title: "消费者代际", dataIndex: "consumer_generation", width: 95 },
    { title: "写操作", width: 200, render: (_: unknown, r: WorkbenchApproval) => r.write_actions?.length ? r.write_actions.map((w) => <Tag key={w} color="cyan">{w}</Tag>) : "—" },
    {
      title: "操作", fixed: "right" as const, width: 210,
      render: (_: unknown, r: WorkbenchApproval) => {
        const approvedExpired = r.expires_at ? new Date(r.expires_at).getTime() < Date.now() : false;
        const canApply = r.status === "APPROVED" && !approvedExpired;
        const canTrigger = canApply && (canExecuteRole || r.user_id === identity.user_id);
        return (
          <Space size={4} wrap>
            <Button size="small" type="primary" disabled={r.status !== "PENDING"} onClick={() => { setSelected(r); setDrawerOpen(true); }}>
              {r.status === "PENDING" ? "审批" : "已决策"}
            </Button>
            <Button
              size="small"
              icon={<PlayCircleOutlined />}
              disabled={!canTrigger}
              loading={apply.isPending}
              title={!canApply ? "仅已批准且未过期的 gate 可触发执行" : !canTrigger ? "仅申请人或 EXECUTOR / ADMIN 可触发执行" : "触发受控执行"}
              onClick={() => confirmApply(r.change_id, r.action)}
            >
              触发执行
            </Button>
          </Space>
        );
      },
    },
  ];

  const receiptColumns = [
    { title: "Change / 动作", width: 230, render: (_: unknown, r: WorkbenchReceipt) => <span className="mono break">{r.change_id}<br />{r.action}</span> },
    { title: "回执状态", dataIndex: "state", width: 110, render: (v: string) => <Tag color={receiptStateColor(v)}>{v}</Tag> },
    { title: "核对状态", dataIndex: "verify_state", width: 125, render: (v: string) => <Tag color={verifyColor(v)}>{emptyDash(v)}</Tag> },
    { title: "变更状态", dataIndex: "change_status", width: 130, render: (v: string) => <Tag>{emptyDash(v)}</Tag> },
    { title: "幂等键", dataIndex: "idempotency_key", width: 190, render: (v: string) => <span className="mono break">{v}</span> },
    { title: "业务回执标识", width: 220, render: (_: unknown, r: WorkbenchReceipt) => <span className="mono break">{Object.keys(r.identifiers ?? {}).length ? JSON.stringify(r.identifiers) : "—"}</span> },
    { title: "金额", dataIndex: "amount_cents", width: 110, render: (v: number | null) => fmtMoney(v) },
    { title: "尝试 / 重发", width: 100, render: (_: unknown, r: WorkbenchReceipt) => `${r.attempts} / ${r.resend_count}` },
    { title: "错误码", dataIndex: "error_code", width: 150, render: (v: string) => v ? <Tag color="red">{v}</Tag> : "—" },
    { title: "更新时间", dataIndex: "updated_at", width: 160, render: (v: string) => <span className="mono">{fmtTime(v)}</span> },
    {
      title: "操作", fixed: "right" as const, width: 300,
      render: (_: unknown, r: WorkbenchReceipt) => (
        <Space size={4} wrap>
          <Button size="small" loading={poll.isPending} onClick={() => poll.mutate({ id: r.change_id, allowResend: false })}>轮询回执</Button>
          <Button size="small" type="primary" loading={verify.isPending} onClick={() => verify.mutate(r.change_id)}>回读核对</Button>
          {r.state === "UNKNOWN" && (
            <Button size="small" danger loading={poll.isPending} onClick={() => confirmResend(r.change_id)}>允许重发</Button>
          )}
        </Space>
      ),
    },
  ];

  const verificationColumns = [
    { title: "Change", dataIndex: "change_id", width: 260, render: (v: string) => <span className="mono break">{v}</span> },
    { title: "动作", dataIndex: "action", width: 150 },
    { title: "核对状态", dataIndex: "verify_state", width: 130, render: (v: string) => <Tag color={verifyColor(v)}>{emptyDash(v)}</Tag> },
    { title: "核对时间", dataIndex: "verified_at", width: 160, render: (v: string) => <span className="mono">{fmtTime(v)}</span> },
    { title: "核对明细", render: (_: unknown, r: { verify?: unknown }) => <span className="mono break">{r.verify ? JSON.stringify(r.verify) : "尚未核对"}</span> },
  ];

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">审批与执行</h1>
          <div className="page-subtitle">人工审批 → 受控执行 → 回执/回读核对 → 对账。所有写操作二次确认并受服务端角色、代际与过期校验约束。</div>
        </div>
        <Space>
          <Button icon={<ReloadOutlined />} onClick={refreshExecution} loading={approvals.isFetching}>刷新</Button>
        </Space>
      </div>

      {lastApplyResult && (
        <Alert
          type={String(lastApplyResult.state) === "UNKNOWN" ? "warning" : String(lastApplyResult.state) === "FAILED" ? "error" : "success"}
          showIcon
          closable
          onClose={() => setLastApplyResult(null)}
          className="alert-banner"
          message={`最近一次执行返回：${String(lastApplyResult.state ?? "—")} · verify ${String(lastApplyResult.verify_state ?? "—")}`}
          description={<span className="mono break">{JSON.stringify(lastApplyResult)}</span>}
        />
      )}
      {unknownCount > 0 && (
        <Alert
          type="warning" showIcon className="alert-banner"
          message={`有 ${unknownCount} 条执行回执处于 UNKNOWN（待确认，不是失败）`}
          description="请使用「轮询回执」确认最终结果；必要时由有权限用户二次确认后点击「允许重发」，由后端幂等重发，不会重复写业务数据。"
        />
      )}

      <Tabs
        activeKey={activeTab}
        onChange={(key) => {
          const next = new URLSearchParams(searchParams);
          if (key === "queue") next.delete("tab"); else next.set("tab", key);
          setSearchParams(next, { replace: true });
        }}
        items={[
          {
            key: "queue",
            label: `待审批队列（${pending.length}）`,
            children: (
              <Card size="small">
                <Space wrap style={{ marginBottom: 12 }}>
                  {canManaged && (
                    <>
                      <span>队列范围</span>
                      <Select
                        value={scope}
                        style={{ width: 210 }}
                        onChange={(v) => setScope(v)}
                        options={[
                          { value: "managed", label: "租户审批队列（MANAGER/ADMIN）" },
                          { value: "mine", label: "仅我的变更" },
                        ]}
                      />
                    </>
                  )}
                  <Typography.Text type="secondary">
                    {scope === "managed" ? "租户内所有用户的审批（服务端要求 MANAGER 或 ADMIN 角色）" : "按当前登录用户范围过滤"}
                    {" · "}当前身份 {identity.user_id}（{identity.roles.join(" / ")}）
                  </Typography.Text>
                </Space>
                {approvals.isError && <Alert type="error" showIcon className="mb-12" message={formatError(approvals.error)} />}
                <Table
                  rowKey="gate_id"
                  size="small"
                  loading={approvals.isLoading}
                  dataSource={queueItems}
                  columns={queueColumns as never}
                  pagination={{ pageSize: 10, showSizeChanger: false }}
                  scroll={{ x: 1400 }}
                  locale={{ emptyText: "当前队列没有审批记录" }}
                />
              </Card>
            ),
          },
          {
            key: "receipts",
            label: `回执与核对（${receiptItems.length}）`,
            children: (
              <div className="stack">
                {receipts.isError && <Alert type="error" showIcon message={formatError(receipts.error)} />}
                <Card size="small" title="执行回执">
                  <Typography.Paragraph type="secondary" style={{ marginBottom: 12 }}>
                    回执与核对记录按当前登录用户发起的变更范围过滤；跨用户审批的变更，请切换到「按变更 ID 查询」查看执行回执、核对明细与对账摘要。
                  </Typography.Paragraph>
                  <Table
                    rowKey="change_id"
                    size="small"
                    loading={receipts.isLoading}
                    dataSource={receiptItems}
                    columns={receiptColumns as never}
                    pagination={{ pageSize: 10, showSizeChanger: false }}
                    scroll={{ x: 1900 }}
                    rowClassName={(r) => (r.state === "UNKNOWN" ? "receipt-unknown" : kpiRowClass(r))}
                    locale={{ emptyText: "暂无执行回执" }}
                  />
                  <Typography.Paragraph type="secondary" className="mt-8" style={{ marginBottom: 0 }}>
                    UNKNOWN 行高亮为橙黄色（待确认），不显示为失败；FAILED 行才表示执行失败。核对与回执来自服务端读模型。
                  </Typography.Paragraph>
                </Card>
                <Card size="small" title="回读核对记录">
                  {verifications.isError && <Alert type="error" showIcon className="mb-12" message={formatError(verifications.error)} />}
                  <Table
                    rowKey="change_id"
                    size="small"
                    loading={verifications.isLoading}
                    dataSource={verificationItems}
                    columns={verificationColumns as never}
                    pagination={{ pageSize: 8, showSizeChanger: false }}
                    scroll={{ x: 1100 }}
                    locale={{ emptyText: "暂无核对记录" }}
                  />
                </Card>
                <ReconcileSummary data={reconcile.data} loading={reconcile.isLoading} />
              </div>
            ),
          },
          {
            key: "lookup",
            label: "按变更 ID 查询",
            children: (
              <div className="stack">
                <Card size="small" title="变更状态查询（跨用户操作入口）">
                  <Typography.Paragraph type="secondary">
                    队列按用户范围过滤；EXECUTOR / MANAGER / AUDITOR / ADMIN 可凭变更 ID 查询（服务端校验角色与租户）；仅申请人或 EXECUTOR / ADMIN 可触发执行。
                  </Typography.Paragraph>
                  <Space wrap>
                    <Input
                      style={{ width: 380 }}
                      value={changeInput}
                      onChange={(e) => setChangeInput(e.target.value)}
                      placeholder="CHG-..."
                      allowClear
                      onPressEnter={() => setLookupId(changeInput.trim())}
                    />
                    <Button type="primary" icon={<SearchOutlined />} disabled={!changeInput.trim()} onClick={() => setLookupId(changeInput.trim())}>查询变更</Button>
                  </Space>
                </Card>
                {changeLookup.isError && <Alert type="error" showIcon message="变更查询失败" description={formatError(changeLookup.error)} />}
                {changeLookup.data && (
                  <Card
                    size="small"
                    title={<span>变更 <span className="mono">{String(changeLookup.data.change_id)}</span></span>}
                    extra={
                      <Space wrap>
                        <Button size="small" loading={poll.isPending} onClick={() => poll.mutate({ id: String(changeLookup.data.change_id), allowResend: false })}>轮询回执</Button>
                        <Button size="small" type="primary" loading={verify.isPending} onClick={() => verify.mutate(String(changeLookup.data.change_id))}>回读核对</Button>
                        <Button
                          size="small" icon={<PlayCircleOutlined />} loading={apply.isPending}
                          disabled={
                            String(changeLookup.data.status) !== "APPROVED"
                            || !(canExecuteRole || String(changeLookup.data.user_id ?? "") === identity.user_id)
                          }
                          onClick={() => confirmApply(String(changeLookup.data.change_id), String(changeLookup.data.action))}
                        >触发执行</Button>
                      </Space>
                    }
                  >
                    <Descriptions size="small" column={2} bordered>
                      <Descriptions.Item label="变更状态"><Tag>{String(changeLookup.data.status ?? "—")}</Tag></Descriptions.Item>
                      <Descriptions.Item label="动作 / 风险"><Tag color="geekblue">{String(changeLookup.data.action ?? "—")}</Tag> <Tag>{String(changeLookup.data.risk_tier ?? "—")}</Tag></Descriptions.Item>
                      <Descriptions.Item label="金额">{fmtMoney(changeLookup.data.amount_cents as number | null)}</Descriptions.Item>
                      <Descriptions.Item label="申请人">{String(changeLookup.data.user_id ?? "—")}</Descriptions.Item>
                      <Descriptions.Item label="Gate 状态"><Tag color={gateColor(String(changeLookup.data.gate_status ?? ""))}>{String(changeLookup.data.gate_status ?? "—")}</Tag></Descriptions.Item>
                      <Descriptions.Item label="Gate 过期">{fmtTime(changeLookup.data.expires_at as string)}</Descriptions.Item>
                      <Descriptions.Item label="执行状态"><Tag color={receiptStateColor(String(changeLookup.data.execution_state ?? ""))}>{String(changeLookup.data.execution_state ?? "—")}</Tag></Descriptions.Item>
                      <Descriptions.Item label="核对状态"><Tag color={verifyColor(String(changeLookup.data.verify_state ?? ""))}>{String(changeLookup.data.verify_state ?? "—")}</Tag></Descriptions.Item>
                      <Descriptions.Item label="错误码">{String(changeLookup.data.error_code ?? "—")}</Descriptions.Item>
                      <Descriptions.Item label="尝试 / 重发">{String(changeLookup.data.attempts ?? 0)} / {String(changeLookup.data.resend_count ?? 0)}</Descriptions.Item>
                      <Descriptions.Item label="负载哈希" span={2}><span className="mono break">{String(changeLookup.data.payload_hash ?? "—")}</span></Descriptions.Item>
                      <Descriptions.Item label="执行回执" span={2}><span className="mono break">{JSON.stringify(changeLookup.data.receipt ?? null)}</span></Descriptions.Item>
                      <Descriptions.Item label="核对明细" span={2}><span className="mono break">{JSON.stringify(changeLookup.data.verify ?? null)}</span></Descriptions.Item>
                    </Descriptions>
                  </Card>
                )}
              </div>
            ),
          },
        ]}
      />

      <ApprovalDrawer
        approval={selected}
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        onDone={refreshExecution}
      />
    </div>
  );
}

function kpiRowClass(_row: WorkbenchReceipt): string {
  return "";
}