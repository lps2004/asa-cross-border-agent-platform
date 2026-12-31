import { Alert, Button, Descriptions, Drawer, Empty, Space, Table, Tag, Typography } from "antd";
import { ReloadOutlined } from "@ant-design/icons";
import { useQuery } from "@tanstack/react-query";
import { api, fmtMoney, fmtTime, formatError } from "../api/client";
import type { ExecutionPreview, PreviewSupplierRisk } from "../api/types";
import {
  changeStatusDisplay, executionPreviewStatusDisplay, executionStateDisplay, formatRateBps, gateStatusDisplay,
  previewBudgetLabel, previewPlanChangeLabel, previewRemainingText, previewScopeBasisLabel,
  previewSupplierRiskDisplay, previewValidityDisplay, transportLabel,
} from "../presentation";

interface Props {
  changeId: string | null;
  open: boolean;
  onClose: () => void;
}

const purchaseColumns = [
  { title: "SKU", dataIndex: "sku_id", width: 120, render: (v: unknown) => <span className="mono">{String(v ?? "—")}</span> },
  { title: "数量", dataIndex: "qty", width: 70 },
  { title: "单位成本", dataIndex: "unit_cost_cents", width: 110, render: (v: unknown) => fmtMoney(v as number | null) },
  { title: "行金额", dataIndex: "line_amount_cents", width: 120, render: (v: unknown) => fmtMoney(v as number | null) },
];

const shippingColumns = [
  { title: "SKU", dataIndex: "sku_id", width: 140, render: (v: unknown) => <span className="mono">{String(v ?? "—")}</span> },
  { title: "数量", dataIndex: "qty", width: 80 },
];

const planColumns = [
  { title: "SKU", dataIndex: "sku_id", width: 120, render: (v: unknown) => <span className="mono">{String(v ?? "—")}</span> },
  { title: "冻结数量", dataIndex: "old_qty", width: 90 },
  { title: "最新数量", dataIndex: "new_qty", width: 90 },
  {
    title: "运输方式", width: 130,
    render: (_: unknown, row: { old_transport?: string | null; new_transport?: string | null }) => (
      <span>{transportLabel(row.old_transport)} → {transportLabel(row.new_transport)}</span>
    ),
  },
  {
    title: "预计到货", width: 190,
    render: (_: unknown, row: { old_arrival_date?: string | null; new_arrival_date?: string | null }) => (
      <span>{row.old_arrival_date ?? "—"} → {row.new_arrival_date ?? "—"}</span>
    ),
  },
  {
    title: "变化", dataIndex: "change", width: 90,
    render: (v: unknown) => {
      const meta = previewPlanChangeLabel(v as string | null);
      return <Tag color={meta.color}>{meta.label}</Tag>;
    },
  },
];

const riskColumns = [
  {
    title: "供应商", width: 170,
    render: (_: unknown, r: PreviewSupplierRisk) => (
      <div>
        <div style={{ fontWeight: 600 }}>{r.supplier_name || r.supplier_id}</div>
        <div className="muted mono" style={{ fontSize: 12 }}>{r.supplier_id}</div>
      </div>
    ),
  },
  {
    title: "评分状态", width: 150,
    render: (_: unknown, r: PreviewSupplierRisk) => {
      const meta = previewSupplierRiskDisplay(r.scorecard_status);
      return <Tag color={meta.color}>{meta.label}</Tag>;
    },
  },
  {
    title: "准时率 / 样本", width: 150,
    render: (_: unknown, r: PreviewSupplierRisk) => {
      const rate = r.on_time_rate_bps !== null && r.on_time_rate_bps !== undefined
        ? formatRateBps(r.on_time_rate_bps)
        : r.score !== null && r.score !== undefined ? `${Number(r.score).toFixed(2)}%` : "不评分";
      const sample = r.min_sample !== null && r.min_sample !== undefined
        ? `${r.sample_size}/${r.min_sample} 张`
        : `${r.sample_size} 张`;
      return <span>{rate} <span className="muted">（样本 {sample}）</span></span>;
    },
  },
  {
    title: "未关闭异常", width: 190,
    render: (_: unknown, r: PreviewSupplierRisk) => (
      <span>逾期 {r.overdue_po_count} · 质检 {r.qc_exception_po_count} · 数量差异 {r.qty_discrepancy_po_count}</span>
    ),
  },
  {
    title: "风险说明",
    render: (_: unknown, r: PreviewSupplierRisk) => (
      <span>{r.risk_notes?.length ? r.risk_notes.join("；") : "—"}</span>
    ),
  },
];

function PreviewContent({ data }: { data: ExecutionPreview }) {
  const statusMeta = executionPreviewStatusDisplay(data);
  const validityMeta = previewValidityDisplay(data.validity.validity_state);
  const budgetMeta = previewBudgetLabel(data.budget);
  const writes = data.expected_writes;
  const plan = data.plan_comparison;
  const remaining = previewRemainingText(data.validity.remaining_seconds);
  return (
    <div className="execution-preview">
      <Alert
        type={data.execution_ready ? "success" : "error"}
        showIcon
        className="mb-12"
        message={`执行前预演：${statusMeta.label}`}
        description={(
          <div>
            <p>
              当前批准范围：{previewScopeBasisLabel(data.scope_basis)}；预计金额 {fmtMoney(data.approved_amount_cents)}；
              预计 {writes.purchase_order_count} 张采购单草稿、{writes.shipping_order_count} 张头程运输单草稿。
            </p>
            <p>预演全程只读：writes_performed = {data.writes_performed}，不生成真实单号，不写入采购单、运输单、执行记录或审计。</p>
          </div>
        )}
      />

      {data.blocking_reasons.length > 0 && (
        <div className="drawer-section">
          <div className="section-label">阻断原因（{data.blocking_reasons.length}）</div>
          <ul className="preview-blockers">
            {data.blocking_reasons.map((item) => (
              <li key={`${item.code}-${item.message}`}>
                <Tag color="red">{item.code}</Tag>
                <span>{item.message}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className="drawer-section">
        <div className="section-label">执行条件与时效</div>
        <Descriptions size="small" column={1} bordered>
          <Descriptions.Item label="变更 / 动作">
            <Space size={4} wrap>
              <span className="mono break">{data.change_id}</span>
              <Tag color="geekblue">{data.action_label}</Tag>
              <Tag color={statusMeta.color}>{statusMeta.label}</Tag>
            </Space>
          </Descriptions.Item>
          <Descriptions.Item label="状态">
            <Space size={4} wrap>
              <span>变更：{changeStatusDisplay(data.change_status).label}</span>
              {data.gate_status && <span>Gate：{gateStatusDisplay(data.gate_status).label}</span>}
              {data.execution_state && <span>执行：{executionStateDisplay(data.execution_state).label}</span>}
            </Space>
          </Descriptions.Item>
          <Descriptions.Item label="预演级别">
            {data.preview_level === "FULL" ? "完整预演（补货：范围、草稿分组、预算、计划对比与供应商风险）" : "基础预演（非补货动作，不含补货草稿分组与计划对比）"}
          </Descriptions.Item>
          <Descriptions.Item label="批准范围口径">{previewScopeBasisLabel(data.scope_basis)}</Descriptions.Item>
          <Descriptions.Item label="批准 SKU">
            {data.approved_sku_ids === null || data.approved_sku_ids === undefined
              ? "按全部内容 / 不适用"
              : data.approved_sku_ids.length > 0
                ? <Space size={4} wrap>{data.approved_sku_ids.map((sku) => <Tag key={sku} className="mono">{sku}</Tag>)}</Space>
                : "无已批准 SKU"}
          </Descriptions.Item>
          <Descriptions.Item label="批准金额">{fmtMoney(data.approved_amount_cents)}</Descriptions.Item>
          <Descriptions.Item label="时效">
            <Space size={4} wrap>
              <Tag color={validityMeta.color}>{validityMeta.label}</Tag>
              <span>实际截止：{fmtTime(data.validity.effective_deadline)}</span>
              <span>（{remaining}）</span>
            </Space>
            <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>{data.validity.ttl_note}</div>
          </Descriptions.Item>
          <Descriptions.Item label="预算">
            <Space size={4} wrap>
              <Tag color={budgetMeta.color}>{budgetMeta.label}</Tag>
              <span>预计成本 {fmtMoney(data.budget.total_cost_cents)}</span>
              <span>预算上限 {fmtMoney(data.budget.budget_cents)}</span>
              <span>使用率 {formatRateBps(data.budget.utilization_bps ?? null)}</span>
            </Space>
          </Descriptions.Item>
        </Descriptions>
      </div>

      <div className="drawer-section">
        <div className="section-label">预计写入（只读草稿，不生成真实单号）</div>
        <Space size={4} wrap className="mb-12">
          {writes.write_action_labels.map((label) => <Tag key={label} color="cyan">{label}</Tag>)}
          <Tag color="blue">采购单草稿 {writes.purchase_order_count} 张</Tag>
          <Tag color="blue">头程运输单草稿 {writes.shipping_order_count} 张</Tag>
        </Space>
        {writes.notes.length > 0 && (
          <ul className="preview-notes">
            {writes.notes.map((note) => <li key={note}>{note}</li>)}
          </ul>
        )}
        {writes.purchase_orders.length === 0 ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="当前预演范围没有采购单草稿" />
        ) : writes.purchase_orders.map((po) => (
          <div key={po.draft_key} className="preview-draft-group">
            <div className="preview-draft-head">
              <strong>{po.supplier_name}</strong>
              <span className="muted mono">{po.supplier_id} · 草稿键 {po.draft_key}</span>
              <span>{po.total_qty} 件 · {fmtMoney(po.total_amount_cents)} · 预计到货 {po.expected_arrival_date ?? "—"}</span>
            </div>
            <Table
              rowKey="sku_id"
              size="small"
              pagination={false}
              dataSource={po.lines}
              columns={purchaseColumns as never}
              scroll={{ x: 420 }}
            />
          </div>
        ))}
        {writes.shipping_orders.length === 0 ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="当前预演范围没有头程运输单草稿" />
        ) : writes.shipping_orders.map((so) => (
          <div key={so.draft_key} className="preview-draft-group">
            <div className="preview-draft-head">
              <strong>{so.supplier_name}</strong>
              <span className="muted mono">{so.supplier_id} · {transportLabel(so.transport_mode)} · 草稿键 {so.draft_key}</span>
              <span>{so.total_qty} 件 · ETA {so.eta_date ?? "—"}</span>
            </div>
            <Table
              rowKey="sku_id"
              size="small"
              pagination={false}
              dataSource={so.lines}
              columns={shippingColumns as never}
              scroll={{ x: 220 }}
            />
          </div>
        ))}
      </div>

      <div className="drawer-section">
        <div className="section-label">与最新补货计划对比</div>
        {!plan ? (
          <Typography.Paragraph type="secondary" style={{ marginBottom: 0 }}>
            非补货动作仅提供基础执行前预演，不展示补货计划对比。
          </Typography.Paragraph>
        ) : (
          <>
            {plan.policy_mismatch && (
              <Alert
                type="info"
                showIcon
                className="mb-12"
                message="跨策略对比仅供参考，不阻断执行"
                description={plan.note}
              />
            )}
            <Space size={4} wrap className="mb-12">
              <Tag color={plan.changed ? "orange" : "default"}>{plan.changed ? "计划有变化" : "计划无变化"}</Tag>
              {plan.reference_only && <Tag>仅供参考（跨策略不可比）</Tag>}
              {plan.reason && <span className="muted">原因：{plan.reason}</span>}
            </Space>
            {(plan.lines ?? []).length > 0 ? (
              <Table
                rowKey="sku_id"
                size="small"
                pagination={false}
                dataSource={plan.lines}
                columns={planColumns as never}
                scroll={{ x: 640 }}
              />
            ) : (
              <Typography.Paragraph type="secondary">暂无计划差异行。</Typography.Paragraph>
            )}
          </>
        )}
      </div>

      <div className="drawer-section">
        <div className="section-label">供应商履约风险</div>
        {data.supplier_risks.length > 0 ? (
          <Table
            rowKey="supplier_id"
            size="small"
            pagination={false}
            dataSource={data.supplier_risks}
            columns={riskColumns as never}
            scroll={{ x: 760 }}
            expandable={{
              expandedRowRender: (r: PreviewSupplierRisk) => (
                <ul className="preview-notes" style={{ margin: 0 }}>
                  {(r.risk_notes ?? []).map((note) => <li key={note}>{note}</li>)}
                </ul>
              ),
            }}
          />
        ) : (
          <Typography.Paragraph type="secondary" style={{ marginBottom: 0 }}>
            当前批准范围暂无供应商履约风险数据；样本不足或缺少评分卡时不输出评分。
          </Typography.Paragraph>
        )}
      </div>

      <div className="drawer-section">
        <div className="section-label">口径、假设与引用</div>
        <ul className="preview-notes">
          {data.assumptions.map((item) => <li key={item}>{item}</li>)}
        </ul>
        {data.citations.length > 0 ? (
          <Space size={4} wrap>
            {data.citations.map((citation) => (
              <Tag key={citation} className="mono break">{citation}</Tag>
            ))}
          </Space>
        ) : <span className="muted">暂无引用</span>}
      </div>

      <Typography.Paragraph type="secondary" style={{ fontSize: 12, marginBottom: 0 }}>
        预演生成时间 {fmtTime(data.generated_at)}。预演只读，最终能否执行及真实回执仍以服务端校验与执行结果为准。
      </Typography.Paragraph>
      <details className="tech-details">
        <summary>技术详情（预演原始 JSON）</summary>
        <pre className="code-block">{JSON.stringify(data, null, 2)}</pre>
      </details>
    </div>
  );
}

export default function ExecutionPreviewDrawer({ changeId, open, onClose }: Props) {
  const preview = useQuery({
    queryKey: ["changePreview", changeId],
    queryFn: () => api.changePreview(changeId as string),
    enabled: open && Boolean(changeId),
    retry: false,
  });
  return (
    <Drawer
      className="execution-preview-drawer"
      title={`执行前预演${preview.data?.action_label ? ` · ${preview.data.action_label}` : ""}`}
      width="min(760px, 100vw)"
      open={open}
      onClose={onClose}
      destroyOnClose
    >
      {preview.isLoading && (
        <Typography.Paragraph type="secondary">正在加载执行前预演（只读查询，不会触发执行）…</Typography.Paragraph>
      )}
      {preview.isError && (
        <Alert
          type="error"
          showIcon
          message="执行前预演加载失败"
          description={(
            <div>
              <p>{formatError(preview.error)}</p>
              <p>预演失败不会伪造可执行结论，也不会触发执行。</p>
            </div>
          )}
          action={(
            <Button size="small" icon={<ReloadOutlined />} onClick={() => preview.refetch()}>
              重试
            </Button>
          )}
        />
      )}
      {preview.data && <PreviewContent data={preview.data} />}
    </Drawer>
  );
}
