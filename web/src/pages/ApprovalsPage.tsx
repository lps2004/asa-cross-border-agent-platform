import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, App, Button, Card, Descriptions, Input, Modal, Segmented, Select, Space, Table, Tabs, Tag, Typography } from "antd";
import { PlayCircleOutlined, ReloadOutlined, SearchOutlined } from "@ant-design/icons";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api, fmtMoney, fmtTime, formatError, friendlyErrorCode, loadIdentity, parseBackendTime } from "../api/client";
import type { StagedItem, WorkbenchApproval, WorkbenchReceipt } from "../api/types";
import ApprovalDrawer from "../components/ApprovalDrawer";
import ExecutionPreviewDrawer from "../components/ExecutionPreviewDrawer";
import ReconcileSummary from "../components/ReconcileSummary";
import StatusStrip from "../components/StatusStrip";
import {
  actionLabel, approvalBucket, approvalExpired, approvalStatusDisplay, approvalWriteLabels, approvedAmountCents,
  approvedScopeText, changeStatusDisplay, executionPreviewStatusDisplay, executionStateDisplay, gateStatusDisplay,
  identifierEntries, isPartialApproval, previewRemainingText, previewScopeBasisLabel, receiptRawIdentifiers,
  receiptStateDisplay, riskDisplay, summarizeVerify, transportLabel, verifyStateDisplay, writeActionLabel,
} from "../presentation";

type Scope = "mine" | "managed" | "executable";
type StatusFilter = "all" | "pending" | "approved" | "closed";

interface ApplyTarget {
  changeId: string;
  actionLabel: string;
  summary?: string;
  scopeText?: string;
  amountCents?: number | null;
  target?: string;
  writeLabels?: string[];
}

interface ApplyFeedback {
  target: ApplyTarget;
  result: Record<string, unknown>;
}

function TechDetails({ data, label = "技术详情（原始 JSON）" }: { data: unknown; label?: string }) {
  return (
    <details className="tech-details">
      <summary>{label}</summary>
      <pre className="code-block">{JSON.stringify(data, null, 2)}</pre>
    </details>
  );
}

export default function ApprovalsPage() {
  const { message, modal } = App.useApp();
  const identity = loadIdentity()!;
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();
  const canManaged = identity.roles.includes("MANAGER") || identity.roles.includes("ADMIN");
  const canExecuteRole = identity.roles.includes("EXECUTOR") || identity.roles.includes("ADMIN");
  const canReadTenantExec = canManaged || canExecuteRole || identity.roles.includes("AUDITOR");
  const defaultScope: Scope = canManaged ? "managed" : canExecuteRole ? "executable" : "mine";
  const [scope, setScope] = useState<Scope>(defaultScope);
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [selected, setSelected] = useState<WorkbenchApproval | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [changeInput, setChangeInput] = useState("");
  const [lookupId, setLookupId] = useState("");
  const [lastApplyResult, setLastApplyResult] = useState<ApplyFeedback | null>(null);
  const [applyConfirm, setApplyConfirm] = useState<ApplyTarget | null>(null);
  const [applyPreviewOpen, setApplyPreviewOpen] = useState(false);
  const activeTab = searchParams.get("tab") ?? "queue";
  const readScope: "mine" | "tenant" = canReadTenantExec ? "tenant" : "mine";

  const approvals = useQuery({
    queryKey: ["approvals", scope],
    queryFn: () => api.approvals(scope),
    refetchInterval: 15000,
  });
  const receipts = useQuery({
    queryKey: ["receipts", readScope],
    queryFn: () => api.receipts(readScope),
    refetchInterval: 15000,
  });
  const verifications = useQuery({
    queryKey: ["verifications", readScope],
    queryFn: () => api.verifications(readScope),
    refetchInterval: 20000,
  });
  const reconcile = useQuery({ queryKey: ["reconcile"], queryFn: api.reconcile, refetchInterval: 30000 });
  const changeLookup = useQuery({
    queryKey: ["change", lookupId],
    queryFn: () => api.change(lookupId),
    enabled: Boolean(lookupId),
    retry: false,
  });
  const applyPreview = useQuery({
    queryKey: ["changePreview", applyConfirm?.changeId],
    queryFn: () => api.changePreview(applyConfirm!.changeId),
    enabled: Boolean(applyConfirm?.changeId),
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
    mutationFn: (target: ApplyTarget) => api.applyChange(target.changeId),
    onSuccess: (result, target) => {
      setLastApplyResult({ target, result });
      const state = String(result.state ?? "");
      if (state === "UNKNOWN") message.warning("执行结果待确认（UNKNOWN）：请轮询回执，不等同失败，系统不会自动重发");
      else if (state === "FAILED") message.error(`执行失败：${friendlyErrorCode(String(result.error_code ?? ""))}`);
      else if (state === "SUCCEEDED") message.success("执行成功，已生成业务回执");
      else message.success(`执行状态：${executionStateDisplay(state).label}`);
      refreshExecution();
    },
    onError: (err) => message.error(formatError(err)),
  });
  const poll = useMutation({
    mutationFn: ({ id, allowResend }: { id: string; allowResend: boolean }) => api.pollReceipt(id, allowResend),
    onSuccess: (res, vars) => {
      const state = String(res.state ?? res.verify_state ?? "");
      const meta = executionStateDisplay(state);
      if (state === "UNKNOWN") message.warning("回执仍为待确认（UNKNOWN）：请稍后再次轮询，必要时由有权限用户确认允许重发");
      else message.success(`回执轮询完成：${meta.label}`);
      setLastApplyResult((prev) => (prev && prev.target.changeId === vars.id
        ? { ...prev, result: { ...prev.result, ...res } }
        : prev));
      refreshExecution();
    },
    onError: (err) => message.error(formatError(err)),
  });
  const verify = useMutation({
    mutationFn: (id: string) => api.verifyChange(id),
    onSuccess: (res, id) => {
      const meta = verifyStateDisplay(String(res.verify_state ?? ""));
      if (meta.color === "red") message.error(`核对结果：${meta.label}`);
      else if (meta.color === "green") message.success(`核对结果：${meta.label}`);
      else message.info(`核对结果：${meta.label}`);
      setLastApplyResult((prev) => (prev && prev.target.changeId === id
        ? { ...prev, result: { ...prev.result, verify_state: res.verify_state } }
        : prev));
      refreshExecution();
    },
    onError: (err) => message.error(formatError(err)),
  });

  const confirmApply = (target: ApplyTarget) => {
    setApplyPreviewOpen(false);
    setApplyConfirm(target);
  };

  const closeApplyConfirm = () => {
    if (apply.isPending) return;
    setApplyPreviewOpen(false);
    setApplyConfirm(null);
  };

  const confirmResend = (receipt: WorkbenchReceipt) => {
    const label = actionLabel(receipt.action, receipt.action_label);
    modal.confirm({
      title: `确认允许重发「${label}」的回执查询？`,
      width: 500,
      content: (
        <div>
          <p>{label} · 执行结果待确认（UNKNOWN），当前显示为待确认而不是失败。</p>
          <p>仅待确认状态可使用：系统按同一幂等键查询/重发回执，不会重复写业务数据。</p>
          <details className="tech-details">
            <summary>技术详情</summary>
            <div className="mono break" style={{ marginTop: 6 }}>change_id {receipt.change_id}<br />idempotency_key {receipt.idempotency_key}</div>
          </details>
        </div>
      ),
      okText: "确认允许重发",
      okButtonProps: { danger: true },
      cancelText: "取消",
      onOk: async () => {
        try { await poll.mutateAsync({ id: receipt.change_id, allowResend: true }); } catch { /* handled */ }
      },
    });
  };

  const allQueueItems = approvals.data?.items ?? [];
  const counts = { pending: 0, approved: 0, closed: 0 };
  for (const item of allQueueItems) counts[approvalBucket(item)] += 1;
  const queueItems = allQueueItems.filter((a) => statusFilter === "all" || approvalBucket(a) === statusFilter);
  const receiptItems = receipts.data?.items ?? [];
  const verificationItems = verifications.data?.items ?? [];
  const unknownCount = receiptItems.filter((r) => r.state === "UNKNOWN").length;

  const scopeOptions = [
    ...(canManaged ? [{ value: "managed", label: "待审批 · 租户队列" }] : []),
    ...(canExecuteRole ? [{ value: "executable", label: "待执行 · 已批准队列" }] : []),
    { value: "mine", label: "我发起的变更" },
  ];
  const scopeDescription = scope === "managed"
    ? "租户内所有用户的审批与历史记录（服务端要求 MANAGER 或 ADMIN）"
    : scope === "executable"
      ? "本租户已批准且未过期的变更，可直接触发执行（服务端要求 EXECUTOR 或 ADMIN）"
      : "仅显示当前登录用户发起的变更";

  const guide = (() => {
    if (scope === "executable" || (!canManaged && canExecuteRole)) {
      if (allQueueItems.length > 0) {
        return {
          type: "info" as const,
          message: `现在该做什么：你有 ${allQueueItems.length} 条已批准变更等待执行`,
          description: "核对动作、金额与批准范围后点击「触发执行」；执行后在「回执与核对」查看中文结论。执行窗口默认 15 分钟，请及时处理。",
        };
      }
      return {
        type: "success" as const,
        message: "现在该做什么：当前没有待执行的已批准变更",
        description: "审批人批准后会出现在这里；可到「回执与核对」查看历史执行结果。",
      };
    }
    if (scope === "managed") {
      if (counts.pending > 0) {
        return {
          type: "warning" as const,
          message: `现在该做什么：有 ${counts.pending} 条申请等待你审批`,
          description: "打开「审批」查看中文摘要、SKU 明细与金额；补货可批准全部或只勾选部分 SKU。批准后由执行员在「待执行」队列触发，不会自动执行。",
        };
      }
      return {
        type: "success" as const,
        message: "现在该做什么：当前没有待审批的申请",
        description: canExecuteRole
          ? "如已有批准记录，可把查看范围切到「待执行 · 已批准队列」查看并触发；或到「回执与核对」查看执行结果。"
          : "如已有批准记录，需由执行员在「待执行」队列触发；你可在当前队列查看进度，或到「回执与核对」查看执行结果。",
      };
    }
    return {
      type: "info" as const,
      message: "现在该做什么：查看你发起的变更进度",
      description: "流程为 待审批 → 待执行 → 已执行；批准后由执行员或申请人本人触发执行，结果在「回执与核对」查看。",
    };
  })();

  const queueColumns = [
    {
      title: "动作 / 申请摘要", width: 330,
      render: (_: unknown, r: WorkbenchApproval) => {
        const label = actionLabel(r.action, r.action_label);
        const risk = riskDisplay(r.risk_tier);
        const writes = approvalWriteLabels(r);
        return (
          <div>
            <Space size={4} wrap>
              <Tag color="geekblue">{label}</Tag>
              <Tag color={risk.color}>{risk.label}</Tag>
              {r.risk_tier === "HIGH" && <Tag color="volcano">双人审批提示</Tag>}
            </Space>
            <div style={{ fontWeight: 600, marginTop: 6 }}>{r.summary || label}</div>
            <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>
              申请人 {r.user_id}{r.target ? ` · 对象 ${r.target}` : ""} · 编号 {r.change_id}
            </div>
            {writes.length > 0 && (
              <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>
                将生成：{writes.join("、")}
              </div>
            )}
          </div>
        );
      },
    },
    {
      title: "状态", width: 150,
      render: (_: unknown, r: WorkbenchApproval) => {
        const meta = approvalStatusDisplay(r);
        return (
          <Space direction="vertical" size={2}>
            <Tag color={meta.color}>{meta.label}</Tag>
            {r.change_status !== r.status && (
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                变更：{changeStatusDisplay(r.change_status).label}
              </Typography.Text>
            )}
          </Space>
        );
      },
    },
    {
      title: "金额 / 批准范围", width: 210,
      render: (_: unknown, r: WorkbenchApproval) => {
        const partial = isPartialApproval(r);
        return (
          <div>
            <div style={{ fontWeight: 600 }}>{fmtMoney(partial ? approvedAmountCents(r) : r.amount_cents)}</div>
            {partial && <div className="muted" style={{ fontSize: 12 }}>申请金额 {fmtMoney(r.amount_cents)}</div>}
            <div className="muted" style={{ fontSize: 12 }}>{approvedScopeText(r)}</div>
          </div>
        );
      },
    },
    {
      title: "期限 / 决策", width: 215,
      render: (_: unknown, r: WorkbenchApproval) => {
        const pending = r.status === "PENDING";
        const expired = approvalExpired(r);
        const isReplan = r.expired_reason === "REPLAN_REQUIRED";
        const isDemandExpired = r.expired_reason === "PROPOSAL_EXPIRED";
        const deadline = r.effective_deadline ?? (pending ? r.expires_at : (r.apply_expires_at || r.expires_at));
        const expiredText = isReplan ? "需重新计算" : isDemandExpired ? "需求已过期" : "已过期";
        return (
          <div>
            <div>{pending ? "审批截止" : "实际执行截止"}：{fmtTime(deadline)} {expired && <Tag color="red" style={{ marginLeft: 4 }}>{expiredText}</Tag>}</div>
            {r.action === "replenishment" && r.demand_valid_until && (
              <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>
                补货需求截止：{fmtTime(r.demand_valid_until)}
              </div>
            )}
            {r.decided_by && (
              <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>决策：{r.decided_by} · {fmtTime(r.decided_at)}</div>
            )}
          </div>
        );
      },
    },
    {
      title: "操作", width: 200,
      render: (_: unknown, r: WorkbenchApproval) => {
        const pending = r.status === "PENDING";
        const applyEnabled = r.status === "APPROVED" && r.change_status === "APPROVED" && !approvalExpired(r);
        const canTrigger = canExecuteRole || r.user_id === identity.user_id;
        const showExecute = r.status === "APPROVED" && r.change_status === "APPROVED";
        let execTitle = "触发受控执行";
        const canReplan = r.action === "replenishment" && r.replan_available;
        if (!applyEnabled) execTitle = canReplan ? "补货需求已过期或计划已变化，请重新计算补货需求" : (approvalExpired(r) ? "执行窗口已过期，请重新发起审批" : "该变更当前不可执行");
        else if (!canTrigger) execTitle = "仅申请人或 EXECUTOR / ADMIN 可触发执行";
        return (
          <Space size={4} wrap>
            <Button
              className="table-action-btn"
              type={pending ? "primary" : "default"}
              onClick={() => { setSelected(r); setDrawerOpen(true); }}
            >
              {pending ? "审批" : "查看详情"}
            </Button>
            {canReplan && (
              <Button
                className="table-action-btn"
                icon={<ReloadOutlined />}
                onClick={() => navigate(`/replenishment?replan_from=${encodeURIComponent(r.change_id)}`)}
              >
                重新计算补货需求
              </Button>
            )}
            {showExecute && (
              <Button
                className="table-action-btn"
                icon={<PlayCircleOutlined />}
                disabled={!applyEnabled || !canTrigger}
                loading={apply.isPending}
                title={execTitle}
                onClick={() => confirmApply({
                  changeId: r.change_id,
                  actionLabel: actionLabel(r.action, r.action_label),
                  summary: r.summary,
                  scopeText: approvedScopeText(r),
                  amountCents: approvedAmountCents(r),
                  target: r.target,
                  writeLabels: approvalWriteLabels(r),
                })}
              >
                触发执行
              </Button>
            )}
          </Space>
        );
      },
    },
  ];

  const receiptColumns = [
    {
      title: "动作 / 变更", width: 230,
      render: (_: unknown, r: WorkbenchReceipt) => (
        <div>
          <Space size={4} wrap>
            <Tag color="geekblue">{actionLabel(r.action, r.action_label)}</Tag>
            {r.write_action_labels?.length
              ? r.write_action_labels.map((w) => <Tag key={w} color="cyan">{w}</Tag>)
              : (r.write_actions ?? []).map((w) => <Tag key={w} color="cyan">{writeActionLabel(w)}</Tag>)}
          </Space>
          <div className="muted mono" style={{ fontSize: 12, marginTop: 4 }}>{r.change_id}</div>
        </div>
      ),
    },
    {
      title: "执行 / 核对", width: 140,
      render: (_: unknown, r: WorkbenchReceipt) => {
        const stateMeta = receiptStateDisplay(r.state);
        const verifyMeta = verifyStateDisplay(r.verify_state);
        return (
          <Space direction="vertical" size={2}>
            <Tag color={stateMeta.color} style={{ marginInlineEnd: 0 }}>{stateMeta.label}</Tag>
            <Tag color={verifyMeta.color} style={{ marginInlineEnd: 0 }}>{verifyMeta.label}</Tag>
            {r.error_code && (
              <span className="muted" style={{ fontSize: 12 }}>
                {friendlyErrorCode(r.error_code)} <span className="mono">({r.error_code})</span>
              </span>
            )}
          </Space>
        );
      },
    },
    {
      title: "业务回执标识", width: 300,
      render: (_: unknown, r: WorkbenchReceipt) => {
        const entries = identifierEntries(r.identifiers);
        return entries.length ? (
          <Space direction="vertical" size={2}>
            {entries.map((e) => (
              <div key={e.label}><span className="muted">{e.label}：</span><span className="mono">{e.value}</span></div>
            ))}
          </Space>
        ) : "—";
      },
    },
    { title: "金额", dataIndex: "amount_cents", width: 90, render: (v: number | null) => fmtMoney(v) },
    { title: "更新时间", dataIndex: "updated_at", width: 145, render: (v: string) => <span className="mono">{fmtTime(v)}</span> },
    {
      title: "操作", width: 210,
      render: (_: unknown, r: WorkbenchReceipt) => (
        <Space size={4} wrap>
          <Button className="table-action-btn" loading={poll.isPending} onClick={() => poll.mutate({ id: r.change_id, allowResend: false })}>轮询回执</Button>
          <Button className="table-action-btn" loading={verify.isPending} onClick={() => verify.mutate(r.change_id)}>回读核对</Button>
          {r.state === "UNKNOWN" && (
            <Button className="table-action-btn" danger loading={poll.isPending} onClick={() => confirmResend(r)}>允许重发</Button>
          )}
        </Space>
      ),
    },
  ];

  const verificationColumns = [
    {
      title: "动作 / 变更", width: 280,
      render: (_: unknown, r: { action: string; action_label?: string; change_id: string }) => (
        <div>
          <Tag color="geekblue">{actionLabel(r.action, r.action_label)}</Tag>
          <div className="muted mono" style={{ fontSize: 12, marginTop: 4 }}>{r.change_id}</div>
        </div>
      ),
    },
    {
      title: "核对结论", width: 190,
      render: (_: unknown, r: { verify_state: string; verify?: unknown }) => {
        const meta = verifyStateDisplay(r.verify_state);
        const summary = summarizeVerify(r.verify);
        return (
          <Space direction="vertical" size={2}>
            <Tag color={meta.color}>{meta.label}</Tag>
            {summary && <span className="muted" style={{ fontSize: 12 }}>{summary.passed}/{summary.total} 项通过</span>}
          </Space>
        );
      },
    },
    { title: "核对时间", dataIndex: "verified_at", width: 175, render: (v: string) => <span className="mono">{fmtTime(v)}</span> },
    {
      title: "核对项",
      render: (_: unknown, r: { verify?: unknown }) => {
        const summary = summarizeVerify(r.verify);
        if (!summary || summary.items.length === 0) return <span className="muted">暂无核对项</span>;
        return (
          <Space wrap>
            {summary.items.map((item) => (
              <Tag key={item.code} color={item.ok ? "green" : "red"}>
                {item.ok ? "✓" : "✗"} {item.code}
              </Tag>
            ))}
          </Space>
        );
      },
    },
  ];

  const lookup = changeLookup.data;
  const lookupAction = lookup
    ? actionLabel(String(lookup.action ?? ""), lookup.action_label ? String(lookup.action_label) : null)
    : "";
  const lookupWriteLabels = lookup
    ? (Array.isArray(lookup.write_action_labels) && lookup.write_action_labels.length
      ? lookup.write_action_labels.map(String)
      : Array.isArray(lookup.write_actions) ? lookup.write_actions.map((w) => writeActionLabel(String(w))) : [])
    : [];
  const lookupStaged = lookup && Array.isArray(lookup.staged_items) ? (lookup.staged_items as StagedItem[]) : [];
  const lookupApprovedSkus = lookup && Array.isArray(lookup.approved_sku_ids) ? lookup.approved_sku_ids.map(String) : null;
  const lookupPartial = Boolean(lookupApprovedSkus?.length && lookupStaged.length > 0 && lookupApprovedSkus.length < lookupStaged.length);
  const lookupApprovedAmount = lookupPartial && lookupApprovedSkus
    ? lookupStaged
      .filter((item) => lookupApprovedSkus.includes(String(item.sku_id ?? "")))
      .reduce((sum, item) => sum + Number(item.est_cost_cents ?? 0), 0)
    : null;
  const lookupExpiresAt = lookup?.expires_at ? String(lookup.expires_at) : null;
  const lookupApplyExpiresAt = lookup?.apply_expires_at ? String(lookup.apply_expires_at) : null;
  const lookupExpired = Boolean(
    (parseBackendTime(lookupExpiresAt) !== null && (parseBackendTime(lookupExpiresAt) as number) <= Date.now())
    || (parseBackendTime(lookupApplyExpiresAt) !== null && (parseBackendTime(lookupApplyExpiresAt) as number) <= Date.now()),
  );
  const lookupCanApply = Boolean(
    lookup
    && String(lookup.status) === "APPROVED"
    && !lookupExpired
    && (canExecuteRole || String(lookup.user_id ?? "") === identity.user_id),
  );
  const lookupItemColumns = lookupAction === "退款申请"
    ? [
      { title: "商品行", dataIndex: "item_id", width: 100, render: (v: unknown) => String(v ?? "—") },
      { title: "SKU", dataIndex: "sku_id", width: 190, render: (v: unknown) => { const sku = String(v ?? "—"); return <Space size={4}><span className="mono">{sku}</span>{lookupApprovedSkus?.includes(sku) && <Tag color="green">已批准</Tag>}</Space>; } },
      { title: "数量", dataIndex: "qty", width: 80 },
      { title: "退款金额", dataIndex: "line_refund_cents", width: 130, render: (v: unknown) => fmtMoney(v as number | null) },
    ]
    : [
      { title: "SKU", dataIndex: "sku_id", width: 190, render: (v: unknown) => { const sku = String(v ?? "—"); return <Space size={4}><span className="mono">{sku}</span>{lookupApprovedSkus?.includes(sku) && <Tag color="green">已批准</Tag>}</Space>; } },
      { title: "数量", dataIndex: "qty", width: 80 },
      { title: "运输方式", dataIndex: "transport", width: 100, render: (v: unknown) => transportLabel(v as string | null) },
      { title: "预计成本", dataIndex: "est_cost_cents", width: 120, render: (v: unknown) => fmtMoney(v as number | null) },
      { title: "到货日期", dataIndex: "arrival_date", width: 120, render: (v: unknown) => String(v ?? "—") },
    ];

  const lastResult = lastApplyResult?.result;
  const lastState = lastResult ? String(lastResult.state ?? "") : "";
  const lastAlertType = lastState === "SUCCEEDED" ? "success" : lastState === "UNKNOWN" ? "warning" : lastState === "FAILED" ? "error" : "info";
  const lastStateMeta = executionStateDisplay(lastState);
  const lastVerifyMeta = verifyStateDisplay(lastResult?.verify_state ? String(lastResult.verify_state) : null);
  const lastIdentifiers = receiptRawIdentifiers(lastResult?.receipt);

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">审批与执行</h1>
          <div className="page-subtitle">按「待审批 → 待执行 → 回执核对」处理变更；所有写操作二次确认，并受服务端角色、代际、过期与幂等约束。</div>
        </div>
        <Space>
          <Button icon={<ReloadOutlined />} onClick={refreshExecution} loading={approvals.isFetching}>刷新</Button>
        </Space>
      </div>

      {activeTab === "queue" && (
        <StatusStrip tone={guide.type} title={guide.message} detail={guide.description} className="alert-banner" />
      )}

      {lastApplyResult && lastResult && (
        <Alert
          type={lastAlertType}
          showIcon
          closable
          onClose={() => setLastApplyResult(null)}
          className="alert-banner"
          message={`最近一次执行 · ${lastApplyResult.target.actionLabel}：${lastStateMeta.label}${lastResult.verify_state ? ` · ${lastVerifyMeta.label}` : ""}`}
          description={(
            <div>
              {lastApplyResult.target.scopeText && <p style={{ marginBottom: 6 }}>批准范围：{lastApplyResult.target.scopeText}；本次执行金额：{fmtMoney(lastApplyResult.target.amountCents)}</p>}
              {lastApplyResult.target.summary && <p style={{ marginBottom: 6 }}>申请摘要：{lastApplyResult.target.summary}</p>}
              {lastIdentifiers.length > 0 && (
                <p style={{ marginBottom: 6 }}>{lastIdentifiers.map((e) => `${e.label} ${e.value}`).join("；")}</p>
              )}
              {lastResult.error_code ? <p style={{ marginBottom: 6 }}>{friendlyErrorCode(String(lastResult.error_code))}</p> : null}
              <TechDetails data={lastResult} />
            </div>
          )}
        />
      )}
      {unknownCount > 0 && (
        <Alert
          type="warning" showIcon className="alert-banner"
          message={`有 ${unknownCount} 条执行结果待确认（UNKNOWN，不是失败）`}
          description="请使用「轮询回执」确认最终结果；必要时由有权限用户二次确认后点击「允许重发」，由后端按同一幂等键处理，不会重复写业务数据。"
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
            label: `审批 / 待执行（${allQueueItems.length}）`,
            children: (
              <Card size="small">
                <div className="approval-toolbar">
                  <div className="approval-toolbar-filters">
                    {scopeOptions.length > 1 && (
                      <div className="approval-filter-field">
                        <span>查看范围</span>
                        <Select
                          value={scope}
                          style={{ width: 290, maxWidth: "100%" }}
                          onChange={(v: Scope) => { setScope(v); setStatusFilter("all"); }}
                          options={scopeOptions}
                        />
                      </div>
                    )}
                    <div className="approval-filter-field">
                      <span>状态</span>
                      <div className="approval-segmented-scroll">
                        <Segmented
                          value={statusFilter}
                          onChange={(v) => setStatusFilter(v as StatusFilter)}
                          options={[
                            { value: "all", label: `全部 ${allQueueItems.length}` },
                            { value: "pending", label: `待审批 ${counts.pending}` },
                            { value: "approved", label: `已批准待执行 ${counts.approved}` },
                            { value: "closed", label: `已结束 ${counts.closed}` },
                          ]}
                        />
                      </div>
                    </div>
                  </div>
                  <Typography.Text type="secondary" className="approval-scope-note">
                    {scopeDescription} · 当前身份 {identity.user_id}（{identity.roles.join(" / ")}）
                  </Typography.Text>
                </div>
                {approvals.isError && <Alert type="error" showIcon className="mb-12" message={formatError(approvals.error)} />}
                <Table
                  rowKey="gate_id"
                  size="small"
                  loading={approvals.isLoading}
                  dataSource={queueItems}
                  columns={queueColumns as never}
                  pagination={{ pageSize: 10, showSizeChanger: false }}
                  scroll={{ x: 1105 }}
                  locale={{
                    emptyText: statusFilter !== "all"
                      ? "当前筛选条件下没有记录"
                      : scope === "executable"
                        ? "当前没有待执行的已批准变更"
                        : scope === "managed" ? "当前没有审批记录" : "你还没有发起变更",
                  }}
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
                    当前显示范围：{readScope === "tenant" ? "本租户执行记录（EXECUTOR / MANAGER / AUDITOR / ADMIN）" : "当前用户发起的变更"}。
                    原始 JSON 已收纳在每行展开的「技术详情」；默认只显示中文结论与业务回执标识。
                  </Typography.Paragraph>
                  <Table
                    rowKey="change_id"
                    size="small"
                    loading={receipts.isLoading}
                    dataSource={receiptItems}
                    columns={receiptColumns as never}
                    pagination={{ pageSize: 10, showSizeChanger: false }}
                    scroll={{ x: 1115 }}
                    rowClassName={(r) => (r.state === "UNKNOWN" ? "receipt-unknown" : "")}
                    expandable={{
                      expandedRowRender: (r: WorkbenchReceipt) => <TechDetails data={r} label="技术详情（原始回执 JSON）" />,
                      expandRowByClick: true,
                    }}
                    locale={{ emptyText: "暂无执行回执" }}
                  />
                  <Typography.Paragraph type="secondary" className="mt-8" style={{ marginBottom: 0 }}>
                    UNKNOWN 行高亮为橙黄色（待确认，不代表失败）；FAILED 才表示执行失败。核对与回执来自服务端读模型。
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
                    scroll={{ x: 1000 }}
                    expandable={{
                      expandedRowRender: (r: { verify?: unknown }) => <TechDetails data={r} label="技术详情（原始核对 JSON）" />,
                    }}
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
                <Card size="small" title="变更状态查询（跨用户入口）">
                  <Typography.Paragraph type="secondary">
                    队列会自动列出当前身份可处理的变更；如需处理同事告知的编号，可在此输入变更 ID 查询（服务端校验角色、租户与数据范围）。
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
                {lookup && (
                  <Card
                    size="small"
                    title={<span>{lookupAction} · 变更详情 <span className="muted mono" style={{ fontSize: 12 }}>{String(lookup.change_id)}</span></span>}
                    extra={
                      <Space wrap>
                        <Button className="table-action-btn" loading={poll.isPending} onClick={() => poll.mutate({ id: String(lookup.change_id), allowResend: false })}>轮询回执</Button>
                        <Button className="table-action-btn" type="primary" loading={verify.isPending} onClick={() => verify.mutate(String(lookup.change_id))}>回读核对</Button>
                        <Button
                          className="table-action-btn"
                          icon={<PlayCircleOutlined />}
                          loading={apply.isPending}
                          disabled={!lookupCanApply}
                          title={!lookupCanApply
                            ? (lookupExpired ? "执行窗口已过期，请重新发起审批" : "仅已批准且未过期、并由申请人或 EXECUTOR / ADMIN 操作时可执行")
                            : "触发受控执行"}
                          onClick={() => confirmApply({
                            changeId: String(lookup.change_id),
                            actionLabel: lookupAction,
                            summary: lookup.summary ? String(lookup.summary) : "",
                            scopeText: lookupApprovedSkus?.length
                              ? (lookupPartial ? `部分批准：${lookupApprovedSkus.join("、")}` : "全部批准")
                              : undefined,
                            amountCents: lookupApprovedAmount !== null ? lookupApprovedAmount : lookup.amount_cents as number | null,
                            target: lookup.target ? String(lookup.target) : "",
                            writeLabels: lookupWriteLabels,
                          })}
                        >触发执行</Button>
                      </Space>
                    }
                  >
                    <div className="lookup-summary">{lookup.summary ? String(lookup.summary) : "—"}</div>
                    <Descriptions size="small" column={2} bordered>
                      <Descriptions.Item label="动作 / 写动作" span={2}>
                        <Space size={4} wrap>
                          <Tag color="geekblue">{lookupAction}</Tag>
                          <Tag color={riskDisplay(String(lookup.risk_tier ?? "")).color}>{riskDisplay(String(lookup.risk_tier ?? "")).label}</Tag>
                          {lookupWriteLabels.map((w) => <Tag key={w} color="cyan">{w}</Tag>)}
                        </Space>
                      </Descriptions.Item>
                      <Descriptions.Item label="变更状态">
                        <Tag color={changeStatusDisplay(String(lookup.status ?? "")).color}>{changeStatusDisplay(String(lookup.status ?? "")).label}</Tag>
                      </Descriptions.Item>
                      <Descriptions.Item label="Gate 状态">
                        <Tag color={gateStatusDisplay(String(lookup.gate_status ?? "")).color}>{gateStatusDisplay(String(lookup.gate_status ?? "")).label}</Tag>
                      </Descriptions.Item>
                      <Descriptions.Item label="金额">
                        {fmtMoney(lookup.amount_cents as number | null)}
                        {lookupApprovedAmount !== null && <span className="muted">（已批准 {fmtMoney(lookupApprovedAmount)}）</span>}
                      </Descriptions.Item>
                      <Descriptions.Item label="申请人">{String(lookup.user_id ?? "—")}</Descriptions.Item>
                      <Descriptions.Item label="批准范围">
                        {lookupApprovedSkus?.length
                          ? `部分批准：${lookupApprovedSkus.join("、")}`
                          : String(lookup.status) === "APPROVED" ? "全部批准" : "—"}
                      </Descriptions.Item>
                      <Descriptions.Item label="错误提示">
                        {lookup.error_code ? <span>{friendlyErrorCode(String(lookup.error_code))} <span className="mono muted">({String(lookup.error_code)})</span></span> : "—"}
                      </Descriptions.Item>
                      <Descriptions.Item label="审批截止">{fmtTime(lookupExpiresAt)}</Descriptions.Item>
                      <Descriptions.Item label="执行窗口截止">{fmtTime(lookupApplyExpiresAt)}</Descriptions.Item>
                      <Descriptions.Item label="执行结论">
                        <Tag color={executionStateDisplay(String(lookup.execution_state ?? "")).color}>{executionStateDisplay(String(lookup.execution_state ?? "")).label}</Tag>
                      </Descriptions.Item>
                      <Descriptions.Item label="核对结论">
                        <Tag color={verifyStateDisplay(String(lookup.verify_state ?? "")).color}>{verifyStateDisplay(String(lookup.verify_state ?? "")).label}</Tag>
                      </Descriptions.Item>
                      <Descriptions.Item label="目标对象">{String(lookup.target ?? "—")}</Descriptions.Item>
                      <Descriptions.Item label="尝试 / 重发">{String(lookup.attempts ?? 0)} / {String(lookup.resend_count ?? 0)}</Descriptions.Item>
                    </Descriptions>

                    {lookupStaged.length > 0 && (
                      <Card size="small" title={`明细（${lookupStaged.length} 项）`} style={{ marginTop: 12 }}>
                        <Table
                          rowKey={(item) => String(item.sku_id ?? item.item_id ?? Math.random())}
                          size="small"
                          pagination={false}
                          dataSource={lookupStaged}
                          columns={lookupItemColumns as never}
                        />
                      </Card>
                    )}

                    <TechDetails
                      label="技术详情（ID / 哈希 / 原始回执与核对 JSON）"
                      data={{
                        change_id: lookup.change_id,
                        gate_id: lookup.gate_id,
                        session_id: lookup.session_id,
                        run_id: lookup.run_id,
                        user_id: lookup.user_id,
                        payload_hash: lookup.payload_hash,
                        snapshot_version: lookup.snapshot_version,
                        snapshot_hash: lookup.snapshot_hash,
                        decision_json: lookup.decision_json,
                        receipt: lookup.receipt,
                        verify: lookup.verify,
                      }}
                    />
                  </Card>
                )}
              </div>
            ),
          },
        ]}
      />

      <Modal
        open={Boolean(applyConfirm)}
        title={`确认执行「${applyConfirm?.actionLabel ?? ""}」？`}
        width={560}
        onCancel={closeApplyConfirm}
        okText="确认执行"
        cancelText="取消"
        okButtonProps={{ disabled: !applyPreview.data?.execution_ready || apply.isPending, loading: apply.isPending }}
        onOk={async () => {
          if (!applyConfirm || !applyPreview.data?.execution_ready) return;
          try {
            await apply.mutateAsync(applyConfirm);
            setApplyConfirm(null);
            setApplyPreviewOpen(false);
          } catch { /* handled in onError */ }
        }}
      >
        {applyConfirm && (
          <div>
            <p><strong>{applyConfirm.actionLabel}</strong>{applyConfirm.summary ? `：${applyConfirm.summary}` : ""}</p>
            {applyConfirm.scopeText && <p>批准范围：<strong>{applyConfirm.scopeText}</strong></p>}
            {applyConfirm.amountCents !== null && applyConfirm.amountCents !== undefined && (
              <p>本次执行金额：<strong>{fmtMoney(applyConfirm.amountCents)}</strong></p>
            )}
            {applyConfirm.writeLabels && applyConfirm.writeLabels.length > 0 && (
              <p>将生成：{applyConfirm.writeLabels.join("、")}</p>
            )}
            <div className="apply-preview-block">
              <div className="section-label">执行前预演（只读）</div>
              {applyPreview.isLoading && (
                <Typography.Paragraph type="secondary">正在加载执行前预演（只读查询，不会触发执行）…</Typography.Paragraph>
              )}
              {applyPreview.isError && (
                <Alert
                  type="error"
                  showIcon
                  message="执行前预演加载失败，暂不可确认执行"
                  description={formatError(applyPreview.error)}
                  action={<Button size="small" onClick={() => applyPreview.refetch()}>重试预演</Button>}
                />
              )}
              {applyPreview.data && (() => {
                const preview = applyPreview.data;
                const meta = executionPreviewStatusDisplay(preview);
                return (
                  <div>
                    <Alert
                      type={preview.execution_ready ? "success" : "error"}
                      showIcon
                      message={`预演结论：${meta.label}`}
                      description={(
                        <div>
                          <p>
                            批准范围：{previewScopeBasisLabel(preview.scope_basis)}；预计金额 {fmtMoney(preview.approved_amount_cents)}；
                            预计 {preview.expected_writes.purchase_order_count} 张采购单草稿、{preview.expected_writes.shipping_order_count} 张头程运输单草稿。
                          </p>
                          <p>
                            剩余时效：{previewRemainingText(preview.validity.remaining_seconds)}；只读预演，writes_performed = {preview.writes_performed}。
                          </p>
                        </div>
                      )}
                    />
                    {preview.blocking_reasons.length > 0 && (
                      <ul className="preview-blockers">
                        {preview.blocking_reasons.map((item) => (
                          <li key={`${item.code}-${item.message}`}>
                            <Tag color="red">{item.code}</Tag> {item.message}
                          </li>
                        ))}
                      </ul>
                    )}
                    <Space wrap style={{ marginTop: 8 }}>
                      <Button size="small" onClick={() => setApplyPreviewOpen(true)}>查看预演明细</Button>
                      {!preview.execution_ready && preview.validity.replan_available && (
                        <Button
                          size="small"
                          type="primary"
                          onClick={() => {
                            setApplyConfirm(null);
                            setApplyPreviewOpen(false);
                            navigate(`/replenishment?replan_from=${encodeURIComponent(applyConfirm.changeId)}`);
                          }}
                        >
                          重新计算补货需求
                        </Button>
                      )}
                    </Space>
                    {!preview.execution_ready && !preview.validity.replan_available && (
                      <Typography.Paragraph type="secondary" style={{ marginTop: 8, marginBottom: 0 }}>
                        预演判定当前不可执行，请先处理上述阻断原因；服务端仍会重新校验。
                      </Typography.Paragraph>
                    )}
                  </div>
                );
              })()}
            </div>
            <p>确认后服务端以受控执行身份写入业务沙箱，幂等键 = 变更编号，最多写入 1 次；仅已批准且未过期的申请可执行。</p>
            <p>若返回 UNKNOWN（待确认），页面会提示轮询回执，不会自动重发。</p>
            <details className="tech-details">
              <summary>技术详情</summary>
              <div className="mono break" style={{ marginTop: 6 }}>change_id {applyConfirm.changeId}{applyConfirm.target ? ` · target ${applyConfirm.target}` : ""}</div>
            </details>
          </div>
        )}
      </Modal>

      <ExecutionPreviewDrawer
        changeId={applyConfirm?.changeId ?? null}
        open={applyPreviewOpen}
        onClose={() => setApplyPreviewOpen(false)}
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