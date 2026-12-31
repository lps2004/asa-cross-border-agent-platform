import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Alert, App, Button, Collapse, Descriptions, Drawer, Radio, Space, Table, Tag, Typography } from "antd";
import { EyeOutlined } from "@ant-design/icons";
import type { StagedItem, WorkbenchApproval } from "../api/types";
import { api, fmtMoney, fmtTime, formatError, loadIdentity } from "../api/client";
import ExecutionPreviewDrawer from "./ExecutionPreviewDrawer";
import {
  actionLabel, approvalExpired, approvalStatusDisplay, approvalWriteLabels, approvedAmountCents, approvedScopeText,
  isPartialApproval, riskDisplay, transportLabel,
} from "../presentation";

interface Props {
  approval: WorkbenchApproval | null;
  open: boolean;
  onClose: () => void;
  onDone: () => void;
}

export default function ApprovalDrawer({ approval, open, onClose, onDone }: Props) {
  const { message, modal } = App.useApp();
  const navigate = useNavigate();
  const identity = loadIdentity();
  const [decision, setDecision] = useState<"approve" | "reject">("approve");
  const [approveMode, setApproveMode] = useState<"all" | "partial">("all");
  const [selectedSkus, setSelectedSkus] = useState<string[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [previewOpen, setPreviewOpen] = useState(false);

  useEffect(() => {
    if (open) {
      setDecision("approve");
      setApproveMode("all");
      setSelectedSkus([]);
      setPreviewOpen(false);
    }
  }, [open, approval?.gate_id]);

  const staged = useMemo<StagedItem[]>(() => approval?.staged_items ?? [], [approval]);
  const allSkus = useMemo(() => {
    if (!approval) return [];
    if (approval.staged_sku_ids?.length) return approval.staged_sku_ids;
    return staged.map((x) => String(x.sku_id ?? "")).filter(Boolean);
  }, [approval, staged]);

  if (!approval) return null;

  const label = actionLabel(approval.action, approval.action_label);
  const statusMeta = approvalStatusDisplay(approval);
  const risk = riskDisplay(approval.risk_tier);
  const writeLabels = approvalWriteLabels(approval);
  const isManager = Boolean(identity?.roles.includes("MANAGER"));
  const isReplenishment = approval.action === "replenishment";
  const isRefund = approval.action === "refund";
  const pending = approval.status === "PENDING";
  const expired = approvalExpired(approval);
  const canDecide = pending && !expired;
  const canReplan = approval.action === "replenishment" && Boolean(approval.replan_available);
  const expiredLabel = approval.expired_reason === "REPLAN_REQUIRED"
    ? "需重新计算"
    : approval.expired_reason === "PROPOSAL_EXPIRED"
      ? "需求已过期"
      : "已过期";
  const partialActive = isReplenishment && decision === "approve" && approveMode === "partial";
  const effectiveSkus = approveMode === "partial" ? selectedSkus : allSkus;
  const partialApproval = partialActive && selectedSkus.length > 0 && selectedSkus.length < allSkus.length;
  const selectionEmpty = partialActive && selectedSkus.length === 0;
  const selectedCost = staged
    .filter((item) => effectiveSkus.includes(String(item.sku_id ?? "")))
    .reduce((sum, item) => sum + Number(item.est_cost_cents ?? 0), 0);
  const confirmAmount = partialApproval
    ? (selectedCost || approval.amount_cents)
    : (approval.amount_cents ?? selectedCost);

  const skuColumns = [
    { title: "SKU", dataIndex: "sku_id", width: 130, render: (v: unknown) => <span className="mono">{String(v ?? "—")}</span> },
    { title: "数量", dataIndex: "qty", width: 70 },
    { title: "运输方式", dataIndex: "transport", width: 90, render: (v: unknown) => transportLabel(v as string | null) },
    { title: "供应商", dataIndex: "supplier_id", width: 130, render: (v: unknown) => String(v ?? "—") },
    { title: "预计成本", dataIndex: "est_cost_cents", width: 110, render: (v: unknown) => fmtMoney(v as number | null) },
    { title: "到货日期", dataIndex: "arrival_date", width: 110, render: (v: unknown) => String(v ?? "—") },
  ];

  const refundColumns = [
    { title: "商品行", dataIndex: "item_id", width: 100, render: (v: unknown) => String(v ?? "—") },
    { title: "SKU", dataIndex: "sku_id", width: 140, render: (v: unknown) => <span className="mono">{String(v ?? "—")}</span> },
    { title: "数量", dataIndex: "qty", width: 80 },
    { title: "退款金额", dataIndex: "line_refund_cents", width: 120, render: (v: unknown) => fmtMoney(v as number | null) },
  ];

  const submit = () => {
    if (!canDecide) return;
    if (partialActive && selectedSkus.length === 0) {
      message.warning("请至少勾选 1 个要批准的 SKU");
      return;
    }
    const decisionJson = partialApproval ? { approved_sku_ids: selectedSkus } : null;
    modal.confirm({
      title: decision === "approve" ? `二次确认：批准「${label}」？` : `二次确认：拒绝「${label}」？`,
      width: 520,
      content: (
        <div>
          <p><strong>{label}</strong>{approval.target ? ` · ${approval.target}` : ""}</p>
          {approval.summary && <p>{approval.summary}</p>}
          {decision === "approve" ? (
            isReplenishment ? (
              partialApproval ? (
                <p>批准范围：仅所选 <strong>{selectedSkus.length}</strong> 个 SKU（{selectedSkus.join("、")}），预计成本 <strong>{fmtMoney(confirmAmount)}</strong>。</p>
              ) : (
                <p>批准范围：<strong>全部 {allSkus.length} 个 SKU</strong>，金额 <strong>{fmtMoney(confirmAmount)}</strong>。</p>
              )
            ) : (
              <p>金额：<strong>{fmtMoney(confirmAmount)}</strong>。</p>
            )
          ) : (
            <p>拒绝后该申请不可继续执行，也不会生成任何业务单据。</p>
          )}
          {decision === "approve" && (
            <p>
              {writeLabels.length > 0
                ? `批准后将由执行员生成：${writeLabels.join("、")}（仍需申请人或 EXECUTOR / ADMIN 显式触发执行）。`
                : "批准后仍需有执行权限的角色显式触发执行。"}
            </p>
          )}
          <details className="tech-details">
            <summary>技术详情</summary>
            <div className="mono break" style={{ marginTop: 6 }}>
              Gate {approval.gate_id}<br />
              Change {approval.change_id}<br />
              consumer_generation {approval.consumer_generation} · payload_hash {approval.payload_hash}
            </div>
          </details>
        </div>
      ),
      okText: decision === "approve" ? (partialApproval ? "确认批准所选 SKU" : "确认批准") : "确认拒绝",
      okButtonProps: { danger: decision === "reject" },
      cancelText: "取消",
      onOk: async () => {
        setSubmitting(true);
        try {
          const common = { decision, consumer_generation: approval.consumer_generation };
          const body = decision === "reject"
            ? common
            : { ...common, decision_json: decisionJson };
          await api.decideGate(approval.gate_id, body);
          const scopeNote = decision === "approve" && isReplenishment
            ? (partialApproval ? `（已批准 ${selectedSkus.length} 个 SKU）` : `（已批准全部 ${allSkus.length} 个 SKU）`)
            : "";
          message.success(`${decision === "approve" ? "已批准" : "已拒绝"}：${label}${scopeNote}`);
          onDone();
          onClose();
        } catch (err) {
          message.error(formatError(err));
        } finally {
          setSubmitting(false);
        }
      },
    });
  };

  return (
    <>
    <Drawer
      title={`${pending ? "人工审批" : "审批详情"} · ${label}`}
      width={620}
      open={open}
      onClose={onClose}
      extra={(
        <Space size={6}>
          <Tag color={statusMeta.color}>{statusMeta.label}</Tag>
          <Button size="small" icon={<EyeOutlined />} onClick={() => setPreviewOpen(true)}>
            执行前预演
          </Button>
        </Space>
      )}
    >
      <Descriptions size="small" column={1} bordered style={{ marginBottom: 16 }}>
        <Descriptions.Item label="申请摘要">{approval.summary || "—"}</Descriptions.Item>
        <Descriptions.Item label="动作 / 风险">
          <Space size={4}>
            <Tag color="geekblue">{label}</Tag>
            <Tag color={risk.color}>{risk.label}</Tag>
          </Space>
        </Descriptions.Item>
        {approval.target && <Descriptions.Item label="目标对象"><span className="mono">{approval.target}</span></Descriptions.Item>}
        <Descriptions.Item label="金额">{fmtMoney(approval.amount_cents)}</Descriptions.Item>
        {isPartialApproval(approval) && (
          <Descriptions.Item label="已批准金额">{fmtMoney(approvedAmountCents(approval))}</Descriptions.Item>
        )}
        <Descriptions.Item label="将生成的业务单据">
          {writeLabels.length ? writeLabels.map((w) => <Tag key={w} color="cyan">{w}</Tag>) : "—"}
        </Descriptions.Item>
        <Descriptions.Item label="申请人">{approval.user_id}</Descriptions.Item>
        <Descriptions.Item label="审批截止">
          {fmtTime(approval.expires_at)} {pending && expired && <Tag color="red">{expiredLabel}</Tag>}
        </Descriptions.Item>
        {isReplenishment && approval.demand_valid_until && (
          <Descriptions.Item label="补货需求截止">
            {fmtTime(approval.demand_valid_until)}
            {expired && <Tag color="red" style={{ marginLeft: 6 }}>{expiredLabel}</Tag>}
          </Descriptions.Item>
        )}
        {(approval.apply_expires_at || approval.status === "APPROVED") && (
          <Descriptions.Item label="执行窗口截止">
            {approval.apply_expires_at ? fmtTime(approval.apply_expires_at) : "批准后生成 15 分钟执行窗口"}
            {approval.status === "APPROVED" && !approval.change_status.startsWith("APPLIED") && expired && <Tag color="red" style={{ marginLeft: 6 }}>{expiredLabel}</Tag>}
          </Descriptions.Item>
        )}
        {isReplenishment && approval.effective_deadline && (
          <Descriptions.Item label="实际可执行截止">
            {fmtTime(approval.effective_deadline)}
          </Descriptions.Item>
        )}
        <Descriptions.Item label="已批准范围">{approvedScopeText(approval)}</Descriptions.Item>
        {approval.decided_by && (
          <Descriptions.Item label="决策记录">
            {approval.decided_by} · {fmtTime(approval.decided_at)}
          </Descriptions.Item>
        )}
      </Descriptions>

      {isReplenishment && staged.length > 0 && (
        <div className="drawer-section">
          <div className="section-label">补货 SKU 明细（{staged.length} 个）</div>
          <Table
            rowKey={(item) => String(item.sku_id ?? item.item_id ?? Math.random())}
            size="small"
            pagination={false}
            dataSource={staged}
            columns={skuColumns as never}
            rowSelection={partialActive ? {
              selectedRowKeys: selectedSkus,
              onChange: (keys) => setSelectedSkus(keys.map(String)),
            } : undefined}
            locale={{ emptyText: "该补货申请没有 SKU 明细" }}
          />
          {partialActive && (
            <Typography.Paragraph type="secondary" className="mt-8" style={{ marginBottom: 0 }}>
              {selectionEmpty
                ? "请在表格中勾选要批准的 SKU（至少 1 个）。"
                : `已选 ${selectedSkus.length} / ${allSkus.length} 个 SKU，预计成本 ${fmtMoney(selectedCost || approval.amount_cents)}。`}
            </Typography.Paragraph>
          )}
        </div>
      )}

      {isRefund && staged.length > 0 && (
        <div className="drawer-section">
          <div className="section-label">退款商品行（{staged.length} 行）</div>
          <Table
            rowKey={(item) => String(item.item_id ?? item.sku_id ?? Math.random())}
            size="small"
            pagination={false}
            dataSource={staged}
            columns={refundColumns as never}
          />
        </div>
      )}

      {approval.risk_tier === "HIGH" && (
        <Typography.Paragraph type="warning" className="mb-12">
          高风险动作：请核对申请摘要与金额；如当前身份不是 MANAGER，服务端会拒绝该决策。
        </Typography.Paragraph>
      )}

      {!pending && (
        <Alert
          type={approval.status === "APPROVED" ? "success" : approval.status === "REJECTED" ? "error" : "info"}
          showIcon
          className="mb-12"
          message={approval.status === "APPROVED" ? "该申请已批准" : approval.status === "REJECTED" ? "该申请已拒绝" : "该申请已结束"}
          description={`批准范围：${approvedScopeText(approval)}${approval.decided_by ? `；决策人 ${approval.decided_by}，${fmtTime(approval.decided_at)}` : ""}`}
        />
      )}

      {canReplan && (
        <Alert
          type="warning"
          showIcon
          className="mb-12"
          message={expiredLabel === "需重新计算" ? "补货计划已变化，需要重新计算" : "补货需求已过期，需要重新计算"}
          description="请按最新库存快照只读重算补货需求并查看新旧差异，再重新提交人工审批；旧申请不会被执行。"
          action={(
            <Button
              size="small"
              type="primary"
              onClick={() => {
                onClose();
                navigate(`/replenishment?replan_from=${encodeURIComponent(approval.change_id)}`);
              }}
            >
              重新计算补货需求
            </Button>
          )}
        />
      )}

      {!isManager && (
        <Typography.Paragraph type="secondary" className="mb-12">
          当前身份角色为 {identity?.roles.join(" / ")}；仅 MANAGER 可提交审批，且不能审批自己发起的变更（实际权限由服务端校验）。
        </Typography.Paragraph>
      )}

      <Space direction="vertical" size={12} className="full-width">
        <div>
          <div className="section-label">决策</div>
          <Radio.Group value={decision} onChange={(e) => setDecision(e.target.value)} disabled={!canDecide}>
            <Radio value="approve">同意批准</Radio>
            <Radio value="reject">拒绝申请</Radio>
          </Radio.Group>
        </div>

        {isReplenishment && decision === "approve" && canDecide && (
          <div>
            <div className="section-label">批准范围</div>
            <Radio.Group
              value={approveMode}
              onChange={(e) => {
                setApproveMode(e.target.value);
                if (e.target.value === "all") setSelectedSkus([]);
              }}
            >
              <Space direction="vertical" size={4}>
                <Radio value="all">批准全部 staged SKU（{allSkus.length} 个）</Radio>
                <Radio value="partial" disabled={allSkus.length === 0}>仅批准所选 SKU（在下方表格勾选）</Radio>
              </Space>
            </Radio.Group>
          </div>
        )}

        {!isReplenishment && (
          <Typography.Paragraph type="secondary" style={{ marginBottom: 0 }}>
            {decision === "reject"
              ? "拒绝后该申请不可继续执行；拒绝不携带附加决策参数。"
              : "该动作按全部内容批准；批准后由审批人或执行员触发执行。"}
          </Typography.Paragraph>
        )}
        {isReplenishment && decision === "reject" && (
          <Typography.Paragraph type="secondary" style={{ marginBottom: 0 }}>
            拒绝后该补货申请不可继续执行；拒绝不携带 SKU 选择。
          </Typography.Paragraph>
        )}

        <Button
          type="primary"
          danger={decision === "reject"}
          block
          loading={submitting}
          disabled={!canDecide || selectionEmpty}
          onClick={submit}
        >
          {!canDecide
            ? (pending ? "审批已过期" : "该申请已处理")
            : decision === "approve"
              ? (partialApproval ? `批准所选 ${selectedSkus.length} 个 SKU（需二次确认）` : "批准全部（需二次确认）")
              : "拒绝申请（需二次确认）"}
        </Button>
      </Space>

      <Collapse
        size="small"
        style={{ marginTop: 16 }}
        items={[{
          key: "technical",
          label: "技术详情（ID / 哈希 / 代际 / 原始决策）",
          children: (
            <Descriptions size="small" column={1} bordered>
              <Descriptions.Item label="Gate ID"><span className="mono break">{approval.gate_id}</span></Descriptions.Item>
              <Descriptions.Item label="Change ID"><span className="mono break">{approval.change_id}</span></Descriptions.Item>
              <Descriptions.Item label="会话 / 运行"><span className="mono break">{approval.session_id} / {approval.run_id}</span></Descriptions.Item>
              <Descriptions.Item label="消费者代际">{approval.consumer_generation}</Descriptions.Item>
              <Descriptions.Item label="负载哈希"><span className="mono break">{approval.payload_hash}</span></Descriptions.Item>
              <Descriptions.Item label="决策 JSON"><span className="mono break">{approval.decision_json ? JSON.stringify(approval.decision_json) : "null（全部批准或未决策）"}</span></Descriptions.Item>
              <Descriptions.Item label="原始写动作">{approval.write_actions?.join(" / ") || "—"}</Descriptions.Item>
            </Descriptions>
          ),
        }]}
      />
    </Drawer>
    <ExecutionPreviewDrawer
      changeId={approval.change_id}
      open={previewOpen}
      onClose={() => setPreviewOpen(false)}
    />
    </>
  );
}
