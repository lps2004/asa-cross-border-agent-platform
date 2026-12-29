import { useEffect, useState } from "react";
import { App, Button, Descriptions, Drawer, Input, Radio, Space, Tag, Typography } from "antd";
import type { WorkbenchApproval } from "../api/types";
import { api, fmtMoney, fmtTime, formatError, loadIdentity } from "../api/client";

interface Props {
  approval: WorkbenchApproval | null;
  open: boolean;
  onClose: () => void;
  onDone: () => void;
}

export default function ApprovalDrawer({ approval, open, onClose, onDone }: Props) {
  const { message, modal } = App.useApp();
  const identity = loadIdentity();
  const [decision, setDecision] = useState<"approve" | "reject">("approve");
  const [note, setNote] = useState("");
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (open) {
      setDecision("approve");
      setNote("");
    }
  }, [open, approval?.gate_id]);

  if (!approval) return null;
  const isManager = Boolean(identity?.roles.includes("MANAGER"));
  const expired = approval.expires_at ? new Date(approval.expires_at).getTime() < Date.now() : false;
  const pending = approval.status === "PENDING";

  const submit = () => {
    modal.confirm({
      title: `二次确认：${decision === "approve" ? "同意" : "拒绝"}该审批？`,
      content: (
        <div>
          <p>gate <span className="mono">{approval.gate_id}</span> · change <span className="mono">{approval.change_id}</span></p>
          <p>动作 {approval.action} · 风险 {approval.risk_tier} · 金额 {fmtMoney(approval.amount_cents)}</p>
          <p>{decision === "approve" ? "同意后 gate 进入可通过状态，仍需有执行权限的角色显式触发执行；服务端会以 X01 身份审计。" : "拒绝后该变更不可继续执行，决策将写入不可篡改账本。"}</p>
        </div>
      ),
      okText: decision === "approve" ? "确认同意" : "确认拒绝",
      okButtonProps: { danger: decision === "reject" },
      cancelText: "取消",
      onOk: async () => {
        setSubmitting(true);
        try {
          const result = await api.decideGate(approval.gate_id, {
            decision,
            consumer_generation: approval.consumer_generation,
            decision_json: note.trim() ? { note: note.trim(), decided_via_ui: true } : null,
          });
          message.success(`审批已提交：${String(result.gate_status ?? decision)}`);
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
    <Drawer
      title="人工审批"
      width={560}
      open={open}
      onClose={onClose}
      extra={<Tag color={pending ? "orange" : approval.status === "APPROVED" ? "green" : "red"}>{approval.status}</Tag>}
    >
      <Descriptions size="small" column={1} bordered style={{ marginBottom: 16 }}>
        <Descriptions.Item label="Gate / Change"><span className="mono">{approval.gate_id}<br />{approval.change_id}</span></Descriptions.Item>
        <Descriptions.Item label="动作 / 风险">{approval.action} <Tag color={approval.risk_tier === "HIGH" ? "red" : "blue"}>{approval.risk_tier}</Tag></Descriptions.Item>
        <Descriptions.Item label="金额">{fmtMoney(approval.amount_cents)}</Descriptions.Item>
        <Descriptions.Item label="写操作">{approval.write_actions?.length ? approval.write_actions.map((w) => <Tag key={w} color="geekblue">{w}</Tag>) : "—"}</Descriptions.Item>
        <Descriptions.Item label="申请人 / 会话">{approval.user_id} · <span className="mono">{approval.session_id}</span></Descriptions.Item>
        <Descriptions.Item label="过期时间">{fmtTime(approval.expires_at)} {expired && <Tag color="red">已过期</Tag>}</Descriptions.Item>
        <Descriptions.Item label="消费者代际 consumer_generation">{approval.consumer_generation}</Descriptions.Item>
        <Descriptions.Item label="负载哈希"><span className="mono break">{approval.payload_hash}</span></Descriptions.Item>
        <Descriptions.Item label="决策记录">
          {approval.decided_by ? `${approval.decided_by} · ${fmtTime(approval.decided_at)} · ${approval.decided_via ?? "—"}` : "尚未决策"}
        </Descriptions.Item>
      </Descriptions>

      {approval.risk_tier === "HIGH" && (
        <Typography.Paragraph type="warning" className="mb-12">
          高风险动作：请核对双人审批要求与 payload_hash；如当前身份不是 MANAGER，服务端会拒绝该决策。
        </Typography.Paragraph>
      )}
      {!isManager && (
        <Typography.Paragraph type="secondary" className="mb-12">
          当前身份角色为 {identity?.roles.join(" / ")}；仅 MANAGER 或该变更所有者可提交审批，实际权限由服务端校验。
        </Typography.Paragraph>
      )}
      {!pending && (
        <Typography.Paragraph type="secondary" className="mb-12">该 gate 已不是 PENDING，不能重复决策。</Typography.Paragraph>
      )}

      <Space direction="vertical" size={12} className="full-width">
        <div>
          <div className="section-label">决策</div>
          <Radio.Group value={decision} onChange={(e) => setDecision(e.target.value)}>
            <Radio value="approve">同意 approve</Radio>
            <Radio value="reject">拒绝 reject</Radio>
          </Radio.Group>
        </div>
        <div>
          <div className="section-label">审批意见（可选，写入 decision_json）</div>
          <Input.TextArea rows={3} value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} showCount placeholder="例如：已核对库存与预算，同意补货。" />
        </div>
        <Button
          type="primary"
          danger={decision === "reject"}
          block
          loading={submitting}
          disabled={!pending || expired}
          onClick={submit}
        >
          {decision === "approve" ? "审批通过（需二次确认）" : "审批拒绝（需二次确认）"}
        </Button>
      </Space>
    </Drawer>
  );
}