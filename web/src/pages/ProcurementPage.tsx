import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Alert, Button, Card, Descriptions, Drawer, Empty, Progress, Select, Space, Table, Tag, Typography,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import { FileTextOutlined, ReloadOutlined } from "@ant-design/icons";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api, fmtTime, formatError, identityScope, loadIdentity } from "../api/client";
import type {
  ProcurementBatchFact, ProcurementOrderDetail, ProcurementOrderLineFulfillment,
  ProcurementOrderSummary, ProcurementReceiptFact, ProcurementSupplierScorecard,
} from "../api/types";
import {
  formatCurrencyCents, formatRateBps, procurementArrivalDisplay, procurementReasonLabel,
  procurementReasonText, productDisplay, receiptInspectionDisplay, supplierScoreDisplay, transportLabel,
} from "../presentation";

type ProcurementFilter = "all" | "ordered" | "partial" | "overdue" | "qc";

const FILTER_OPTIONS: Array<{ value: ProcurementFilter; label: string }> = [
  { value: "all", label: "全部采购单" },
  { value: "ordered", label: "待收货" },
  { value: "partial", label: "部分到货" },
  { value: "overdue", label: "逾期未到齐" },
  { value: "qc", label: "质检异常" },
];

function filterOrders(orders: ProcurementOrderSummary[], filter: ProcurementFilter): ProcurementOrderSummary[] {
  switch (filter) {
    case "ordered": return orders.filter((order) => order.arrival_status === "ORDERED");
    case "partial": return orders.filter((order) => order.arrival_status === "PARTIAL_RECEIVED");
    case "overdue": return orders.filter((order) => order.is_overdue);
    case "qc": return orders.filter((order) => order.qc_exception);
    default: return orders;
  }
}

type ProcurementExceptionLike = Pick<
  ProcurementOrderSummary,
  "is_overdue" | "overdue_days" | "expected_arrival_date" | "qc_exception" | "qc_exception_reasons"
  | "has_qty_discrepancy" | "qty_discrepancy_reasons"
>;

function OrderExceptionTags({ order }: { order: ProcurementExceptionLike }) {
  const tags = [];
  if (order.is_overdue) {
    tags.push(
      <Tag key="overdue" color="red" title={order.expected_arrival_date ? `预计到货日 ${order.expected_arrival_date}` : undefined}>
        逾期 {order.overdue_days} 天
      </Tag>,
    );
  }
  if (order.qc_exception) {
    tags.push(
      <Tag key="qc" color="orange" title={procurementReasonText(order.qc_exception_reasons)}>
        质检异常
      </Tag>,
    );
  }
  if (order.has_qty_discrepancy) {
    tags.push(
      <Tag key="qty" color="gold" title={procurementReasonText(order.qty_discrepancy_reasons)}>
        数量差异
      </Tag>,
    );
  }
  if (tags.length === 0) return <span className="muted">无</span>;
  return <Space size={4} wrap>{tags}</Space>;
}

function SupplierCard({ card }: { card: ProcurementSupplierScorecard }) {
  const status = supplierScoreDisplay(card.status);
  const scored = card.status === "SCORED" && card.on_time_rate_bps !== null;
  const rateTone = scored && card.on_time_rate_bps! < 8000 ? "text-warning" : scored ? "text-success" : "";
  return (
    <Card
      size="small"
      className="procurement-supplier-card"
      title={<span className="procurement-supplier-title">{card.supplier_name}</span>}
      extra={<Tag color={status.color}>{status.label}</Tag>}
    >
      <div className="identity-meta">{card.supplier_id} · 近 {card.window_days} 天（{card.window_start} ~ {card.window_end}）</div>
      <div className="kpi-label mt-8">准时到货率</div>
      <div className={`kpi-value procurement-supplier-value ${rateTone}`}>
        {scored ? formatRateBps(card.on_time_rate_bps) : status.label}
      </div>
      <div className="identity-meta procurement-supplier-message">
        {scored
          ? `已完成 ${card.completed_po_count} 单 · 准时 ${card.on_time_po_count} 单 · 迟到 ${card.late_po_count} 单${card.timing_unknown_po_count > 0 ? ` · 无法判定 ${card.timing_unknown_po_count} 单` : ""}`
          : card.message}
      </div>
      <div className="summary-card-footer">
        <Tag>已完成 {card.completed_po_count} 单</Tag>
        <Tag color={card.overdue_po_count > 0 ? "red" : "default"}>逾期 {card.overdue_po_count} 单</Tag>
        <Tag color={card.qc_exception_po_count > 0 ? "orange" : "default"}>质检异常 {card.qc_exception_po_count} 单</Tag>
      </div>
      <div className="identity-meta mt-8">
        未完成 {card.open_po_count} 单 · 数量差异 {card.qty_discrepancy_po_count} 单 · 到货率 {formatRateBps(card.fill_rate_bps)}
        {card.sample_size > 0 ? ` · 样本 ${card.sample_size} 单` : ""}
      </div>
    </Card>
  );
}

function OrderDetailContent({ detail }: { detail: ProcurementOrderDetail }) {
  const arrival = procurementArrivalDisplay(detail.arrival_status);
  const batchesTotalQty = detail.in_transit_batches.reduce((sum, batch) => sum + batch.qty, 0);
  const lineColumns: ColumnsType<ProcurementOrderLineFulfillment> = [
    {
      title: "SKU / 商品", key: "sku", width: 220,
      render: (_: unknown, line) => {
        const product = productDisplay(line.sku_id, line.title);
        return (
          <div>
            <div className="procurement-po-no">{product.name}</div>
            <div className="identity-meta">{line.sku_id} · {product.spec} · 行 {line.line_no}</div>
          </div>
        );
      },
    },
    {
      title: "订购 / 实收 / 合格 / 剩余", key: "qty", width: 190,
      render: (_: unknown, line) => (
        <span>{line.qty} / {line.received_qty} / {line.qualified_qty} / {line.remaining_qty}</span>
      ),
    },
    {
      title: "行状态", key: "status", width: 104,
      render: (_: unknown, line) => {
        const meta = procurementArrivalDisplay(line.arrival_status);
        return <Tag color={meta.color}>{meta.label}</Tag>;
      },
    },
  ];

  const receiptColumns: ColumnsType<ProcurementReceiptFact> = [
    {
      title: "收货单 / 来源", key: "receipt", width: 190,
      render: (_: unknown, row) => (
        <div>
          <div className="mono">{row.receipt_id}</div>
          <div className="identity-meta">{row.source_ref ?? "来源未登记"}</div>
          <div className="identity-meta">{row.source_updated_at ? `更新于 ${fmtTime(row.source_updated_at)}` : "未提供更新时间"}</div>
        </div>
      ),
    },
    { title: "SKU", dataIndex: "sku_id", width: 90 },
    {
      title: "计划 / 实收 / 合格", key: "qty", width: 140,
      render: (_: unknown, row) => `${row.expected_qty} / ${row.received_qty} / ${row.qualified_qty}`,
    },
    {
      title: "质检", dataIndex: "inspection_status", width: 104,
      render: (value: string) => {
        const meta = receiptInspectionDisplay(value);
        return <Tag color={meta.color}>{meta.label}</Tag>;
      },
    },
    {
      title: "异常原因", key: "reasons", width: 170,
      render: (_: unknown, row) => {
        const reasons = [...(row.qc_exception_reasons ?? []), ...(row.qty_discrepancy_reasons ?? [])];
        if (reasons.length === 0) return <span className="muted">无异常</span>;
        return (
          <Space size={4} wrap>
            {Array.from(new Set(reasons)).map((reason) => <Tag key={reason} color="orange">{procurementReasonLabel(reason)}</Tag>)}
          </Space>
        );
      },
    },
  ];

  const batchColumns: ColumnsType<ProcurementBatchFact> = [
    { title: "批次", dataIndex: "batch_id", width: 140, render: (value: string) => <span className="mono">{value}</span> },
    { title: "SKU", dataIndex: "sku_id", width: 88 },
    { title: "数量", dataIndex: "qty", width: 68 },
    { title: "ETA", dataIndex: "eta_date", width: 104 },
    { title: "运输", dataIndex: "transport_mode", width: 74, render: (value: string | null) => transportLabel(value) },
    { title: "状态", dataIndex: "status", width: 80 },
    { title: "来源", dataIndex: "source_ref", width: 120, render: (value: string | null) => value ?? "—" },
  ];

  return (
    <div>
      <div className="drawer-section">
        <Space size={6} wrap className="mb-12">
          <Tag color={arrival.color}>{arrival.label}</Tag>
          <OrderExceptionTags order={detail} />
        </Space>
        <Descriptions size="small" column={{ xs: 1, sm: 2 }} className="mb-12">
          <Descriptions.Item label="供应商">{detail.supplier_name}（{detail.supplier_id}）</Descriptions.Item>
          <Descriptions.Item label="仓库">{detail.warehouse_id}</Descriptions.Item>
          <Descriptions.Item label="预计到货日">{detail.expected_arrival_date}</Descriptions.Item>
          <Descriptions.Item label="创建时间">{detail.created_at ? fmtTime(detail.created_at) : "未提供"}</Descriptions.Item>
          <Descriptions.Item label="订购 / 实收 / 合格 / 剩余">
            {detail.ordered_qty} / {detail.received_qty} / {detail.qualified_qty} / {detail.remaining_qty} 件
          </Descriptions.Item>
          <Descriptions.Item label="采购金额">{formatCurrencyCents(detail.total_amount_cents, detail.currency)}</Descriptions.Item>
          <Descriptions.Item label="最近收货">{detail.latest_receipt_at ? fmtTime(detail.latest_receipt_at) : "尚无收货事实"}</Descriptions.Item>
          <Descriptions.Item label="履约进度">{detail.progress_pct}%</Descriptions.Item>
        </Descriptions>
        <Progress
          percent={detail.progress_pct}
          size="small"
          strokeColor="#0071ec"
          aria-label={`采购单 ${detail.po_no} 履约进度 ${detail.progress_pct}%`}
        />
      </div>

      <div className="drawer-section">
        <div className="section-label">采购单行</div>
        {detail.line_fulfillment.length === 0 ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="该采购单暂无明细行" />
        ) : (
          <Table<ProcurementOrderLineFulfillment>
            size="small"
            rowKey="line_no"
            pagination={false}
            columns={lineColumns}
            dataSource={detail.line_fulfillment}
            scroll={{ x: 514 }}
          />
        )}
      </div>

      <div className="drawer-section">
        <div className="section-label">收货与质检事实（数量合计 {detail.received_qty} · 合格 {detail.qualified_qty}）</div>
        {detail.receipt_facts.length === 0 ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="尚无关联收货事实，采购单处于待收货状态" />
        ) : (
          <Table<ProcurementReceiptFact>
            size="small"
            rowKey={(row) => `${row.receipt_id}-${row.sku_id}`}
            pagination={false}
            columns={receiptColumns}
            dataSource={detail.receipt_facts}
            scroll={{ x: 674 }}
            rowClassName={(row) => (row.qc_exception || row.has_qty_discrepancy ? "procurement-exception-row" : "")}
          />
        )}
      </div>

      <div className="drawer-section">
        <div className="section-label">在途批次（按 SKU 归集）</div>
        <div className="identity-meta mb-8">
          当前快照中与采购单行同 SKU 的在途批次共 {detail.in_transit_batches.length} 批、合计 {batchesTotalQty} 件；
          批次无采购单外键，仅作供给参考，不代表已签发至本采购单。
        </div>
        {detail.in_transit_batches.length === 0 ? (
          <div className="muted">当前快照无同 SKU 在途批次。</div>
        ) : (
          <Table<ProcurementBatchFact>
            size="small"
            rowKey={(row) => `${row.batch_id}-${row.sku_id}`}
            pagination={false}
            columns={batchColumns}
            dataSource={detail.in_transit_batches}
            scroll={{ x: 654 }}
          />
        )}
      </div>

      <div className="drawer-section">
        <div className="section-label">履约时间线</div>
        {detail.timeline.length === 0 ? (
          <div className="muted">暂无时间线事件。</div>
        ) : (
          <ol className="procurement-timeline">
            {detail.timeline.map((event, index) => (
              <li key={`${event.kind}-${event.ref_id}-${index}`} className={`procurement-timeline-item tone-${event.tone}`}>
                <span className="procurement-timeline-dot" aria-hidden="true" />
                <div>
                  <div className="procurement-timeline-head">
                    <strong>{event.title}</strong>
                    <span className="identity-meta">{event.at ? fmtTime(event.at) : "时间戳缺失"}</span>
                  </div>
                  <div className="identity-meta">{event.detail}</div>
                </div>
              </li>
            ))}
          </ol>
        )}
      </div>
    </div>
  );
}

export default function ProcurementPage() {
  const identity = loadIdentity()!;
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const queryWarehouse = searchParams.get("warehouse");
  const defaultWarehouse = identity.warehouse_id ?? (queryWarehouse === "WH-DE-01" ? "WH-DE-01" : "WH-US-01");
  const [warehouse, setWarehouse] = useState(defaultWarehouse);
  const [filter, setFilter] = useState<ProcurementFilter>("all");
  const [selectedPo, setSelectedPo] = useState<string | null>(null);
  const [detailOpen, setDetailOpen] = useState(false);
  const [policyOpen, setPolicyOpen] = useState(false);

  const overview = useQuery({
    queryKey: ["procurement-overview", ...identityScope(identity), warehouse],
    queryFn: () => api.procurementOverview(warehouse),
  });
  const data = overview.data;
  const orders = useMemo(() => data?.orders ?? [], [data]);
  const visibleOrders = useMemo(() => filterOrders(orders, filter), [orders, filter]);
  const filterCounts = useMemo(() => ({
    all: orders.length,
    ordered: filterOrders(orders, "ordered").length,
    partial: filterOrders(orders, "partial").length,
    overdue: filterOrders(orders, "overdue").length,
    qc: filterOrders(orders, "qc").length,
  }), [orders]);
  const toggleFilter = (next: ProcurementFilter) => setFilter((current) => (current === next ? "all" : next));

  const detail = useQuery({
    queryKey: ["procurement-order", ...identityScope(identity), selectedPo, warehouse],
    queryFn: () => api.procurementOrder(selectedPo!, warehouse),
    enabled: detailOpen && Boolean(selectedPo),
    retry: false,
  });

  const openOrder = (poNo: string) => {
    setSelectedPo(poNo);
    setDetailOpen(true);
  };
  const closeDetail = () => setDetailOpen(false);

  const columns: ColumnsType<ProcurementOrderSummary> = [
    {
      title: "采购单 / 供应商", key: "po", width: 210,
      render: (_: unknown, row) => (
        <div>
          <div className="procurement-po-no mono">{row.po_no}</div>
          <div className="identity-meta">{row.supplier_name} · {row.supplier_id}</div>
        </div>
      ),
    },
    {
      title: "预计到货 / 状态", key: "arrival", width: 136,
      render: (_: unknown, row) => {
        const meta = procurementArrivalDisplay(row.arrival_status);
        return (
          <div>
            <div>{row.expected_arrival_date}</div>
            <Tag color={meta.color} className="replenishment-inline-tag">{meta.label}</Tag>
          </div>
        );
      },
    },
    {
      title: "履约进度", key: "progress", width: 188,
      render: (_: unknown, row) => (
        <div>
          <Progress
            percent={row.progress_pct}
            size="small"
            strokeColor={row.qc_exception ? "#8a4b00" : "#0071ec"}
            aria-label={`${row.po_no} 履约进度 ${row.progress_pct}%`}
          />
          <div className="identity-meta">
            实收 {row.received_qty} / 订购 {row.ordered_qty} · 合格 {row.qualified_qty}
          </div>
        </div>
      ),
    },
    {
      title: "异常标记", key: "exceptions", width: 188,
      render: (_: unknown, row) => <OrderExceptionTags order={row} />,
    },
    {
      title: "金额", key: "amount", width: 100,
      render: (_: unknown, row) => formatCurrencyCents(row.total_amount_cents, row.currency),
    },
    {
      title: "操作", key: "action", width: 84,
      render: (_: unknown, row) => (
        <Button
          type="link"
          size="small"
          onClick={(event) => {
            event.stopPropagation();
            openOrder(row.po_no);
          }}
        >
          查看明细
        </Button>
      ),
    },
  ];

  const summary = data?.summary;
  const scoreValue = summary
    ? summary.on_time_rate_bps !== null
      ? formatRateBps(summary.on_time_rate_bps)
      : summary.completed_po_count < (data?.scorecard_min_sample ?? 3)
        ? "样本不足"
        : summary.timing_unknown_po_count > 0
          ? "暂无时间戳"
          : "—"
    : "—";
  const scoreSub = summary && data
    ? summary.completed_po_count < data.scorecard_min_sample
      ? `近 ${data.scorecard_window_days} 天已完成 ${summary.completed_po_count} 单，至少 ${data.scorecard_min_sample} 单才评分`
      : `已完成 ${summary.completed_po_count} 单 · 准时 ${summary.on_time_po_count} · 迟到 ${summary.late_po_count}${summary.timing_unknown_po_count > 0 ? ` · 无法判定 ${summary.timing_unknown_po_count}` : ""}`
    : "";

  return (
    <div className="procurement-page">
      <div className="page-header">
        <div>
          <h1 className="page-title">采购履约</h1>
          <div className="page-subtitle">
            把补货建议之后的采购单、在途批次与收货质检事实串成只读履约视图；不写回采购单、库存或审批。
          </div>
        </div>
        <Space wrap>
          {identity.warehouse_id ? (
            <Tag color="cyan">{identity.warehouse_id}</Tag>
          ) : (
            <Select
              aria-label="选择仓库"
              value={warehouse}
              onChange={setWarehouse}
              style={{ width: 140 }}
              options={[
                { value: "WH-US-01", label: "WH-US-01" },
                { value: "WH-DE-01", label: "WH-DE-01" },
              ]}
            />
          )}
          <Button icon={<ReloadOutlined />} onClick={() => overview.refetch()} loading={overview.isFetching}>刷新</Button>
        </Space>
      </div>

      {overview.isError && (
        <Alert
          type="error"
          showIcon
          className="alert-banner"
          message="采购履约读模型加载失败"
          description={formatError(overview.error)}
        />
      )}
      {!data && overview.isLoading && <Card loading />}

      {data && summary && (
        <div className="stack">
          <div className="replenishment-status-bar procurement-status-bar">
            <div className="replenishment-status-main">
              <span className="replenishment-status-dot" aria-hidden="true" />
              <span className="replenishment-status-label">数据时点 {fmtTime(data.snapshot_as_of)}</span>
              <span className="replenishment-status-sep" aria-hidden="true">·</span>
              <span>快照 v{data.snapshot_version}（数据格式第 {data.snapshot_schema} 版）</span>
              <span className="replenishment-status-sep" aria-hidden="true">·</span>
              <span>{data.warehouse_id}{data.warehouse_name ? ` · ${data.warehouse_name}` : ""}</span>
              <Tag color="blue" bordered={false}>只读履约事实</Tag>
            </div>
            <div className="replenishment-status-actions">
              <div className="replenishment-risk-chips" role="group" aria-label="履约风险摘要，点击筛选">
                {summary.ordered_count > 0 && (
                  <button
                    type="button"
                    className="replenishment-risk-chip"
                    aria-pressed={filter === "ordered"}
                    title="点击筛选待收货采购单"
                    onClick={() => toggleFilter("ordered")}
                  >
                    待收货 <strong className="replenishment-risk-count">{summary.ordered_count}</strong>
                  </button>
                )}
                {summary.partial_received_count > 0 && (
                  <button
                    type="button"
                    className="replenishment-risk-chip replenishment-risk-chip--warning"
                    aria-pressed={filter === "partial"}
                    title="点击筛选部分到货采购单"
                    onClick={() => toggleFilter("partial")}
                  >
                    部分到货 <strong className="replenishment-risk-count">{summary.partial_received_count}</strong>
                  </button>
                )}
                {summary.overdue_po_count > 0 && (
                  <button
                    type="button"
                    className="replenishment-risk-chip replenishment-risk-chip--danger"
                    aria-pressed={filter === "overdue"}
                    title="点击筛选逾期未到齐采购单"
                    onClick={() => toggleFilter("overdue")}
                  >
                    逾期 <strong className="replenishment-risk-count">{summary.overdue_po_count}</strong>
                  </button>
                )}
                {summary.qc_exception_po_count > 0 && (
                  <button
                    type="button"
                    className="replenishment-risk-chip replenishment-risk-chip--warning"
                    aria-pressed={filter === "qc"}
                    title="点击筛选存在质检异常的采购单"
                    onClick={() => toggleFilter("qc")}
                  >
                    质检异常 <strong className="replenishment-risk-count">{summary.qc_exception_po_count}</strong>
                  </button>
                )}
              </div>
              <Button
                type="link"
                size="small"
                icon={<FileTextOutlined />}
                className="replenishment-policy-btn"
                onClick={() => setPolicyOpen(true)}
              >
                履约口径
              </Button>
            </div>
          </div>

          <div className="kpi-grid procurement-summary-grid">
            <Card size="small" className="summary-card">
              <div className="kpi-label">待收货</div>
              <div className="kpi-value">{summary.ordered_count}<span className="kpi-unit">单</span></div>
              <div className="kpi-label">未到齐合计 {summary.open_order_count} 单</div>
              <div className="summary-card-footer">
                <Tag>尚未开始收货</Tag>
                <span className="identity-meta">待采购金额 {formatCurrencyCents(summary.open_order_amount_cents)}</span>
              </div>
            </Card>
            <Card size="small" className="summary-card">
              <div className="kpi-label">部分到货</div>
              <div className="kpi-value text-warning">{summary.partial_received_count}<span className="kpi-unit">单</span></div>
              <div className="kpi-label">已到齐 {summary.received_count} 单</div>
              <div className="summary-card-footer">
                <Tag color="orange">部分到货</Tag>
                <span className="identity-meta">实收 {summary.received_qty_total} / 订购 {summary.ordered_qty_total} 件</span>
              </div>
            </Card>
            <Card size="small" className="summary-card">
              <div className="kpi-label">逾期未到齐</div>
              <div className={`kpi-value ${summary.overdue_po_count > 0 ? "text-danger" : "text-success"}`}>
                {summary.overdue_po_count}<span className="kpi-unit">单</span>
              </div>
              <div className="kpi-label">数据时点晚于预计到货日且未到齐</div>
              <div className="summary-card-footer">
                <Tag color={summary.overdue_po_count > 0 ? "red" : "green"}>
                  {summary.overdue_po_count > 0 ? "需跟进交期" : "无逾期"}
                </Tag>
              </div>
            </Card>
            <Card size="small" className="summary-card">
              <div className="kpi-label">质检异常采购单</div>
              <div className={`kpi-value ${summary.qc_exception_po_count > 0 ? "text-danger" : "text-success"}`}>
                {summary.qc_exception_po_count}<span className="kpi-unit">单</span>
              </div>
              <div className="kpi-label">数量差异 {summary.qty_discrepancy_po_count} 单 · 未关联收货 {summary.unlinked_receipt_count} 条</div>
              <div className="summary-card-footer">
                <Tag color={summary.qc_exception_po_count > 0 ? "orange" : "green"}>
                  {summary.qc_exception_po_count > 0 ? "待核对质检" : "无质检异常"}
                </Tag>
              </div>
            </Card>
            <Card size="small" className="summary-card">
              <div className="kpi-label">供应商准时率</div>
              <div className="kpi-value procurement-score-value">{scoreValue}</div>
              <div className="kpi-label">{scoreSub}</div>
              <div className="summary-card-footer">
                <Tag color={summary.scored_supplier_count > 0 ? "green" : "default"}>已评分 {summary.scored_supplier_count} 家</Tag>
                {summary.insufficient_supplier_count > 0 && <Tag>样本不足 {summary.insufficient_supplier_count} 家</Tag>}
                {summary.insufficient_timing_supplier_count > 0 && <Tag>缺少时间戳 {summary.insufficient_timing_supplier_count} 家</Tag>}
              </div>
            </Card>
          </div>

          <Card size="small" title="采购单履约">
            <div className="replenishment-toolbar mb-12">
              <Space size={8} wrap>
                <span className="muted">筛选</span>
                <Select
                  aria-label="筛选采购单状态"
                  value={filter}
                  onChange={setFilter}
                  style={{ width: 190 }}
                  options={FILTER_OPTIONS.map((option) => ({
                    value: option.value,
                    label: `${option.label} (${filterCounts[option.value]})`,
                  }))}
                />
              </Space>
              <Typography.Text type="secondary" className="replenishment-result-count">
                显示 {visibleOrders.length} / {orders.length} 张采购单
              </Typography.Text>
            </div>
            {orders.length === 0 ? (
              <Empty
                image={Empty.PRESENTED_IMAGE_SIMPLE}
                description="当前仓库暂无采购单履约记录"
              >
                <div className="identity-meta mb-12">
                  采购单应先由补货审批与执行生成；本页只读展示，不提供写动作。
                </div>
                <Button onClick={() => navigate("/replenishment")}>前往补货计划</Button>
              </Empty>
            ) : (
              <Table<ProcurementOrderSummary>
                rowKey="po_no"
                size="small"
                columns={columns}
                dataSource={visibleOrders}
                pagination={{ pageSize: 10, hideOnSinglePage: true, showSizeChanger: false, showTotal: (total) => `共 ${total} 张采购单` }}
                scroll={{ x: 906 }}
                rowClassName={(row) => (row.is_overdue || row.qc_exception ? "procurement-exception-row" : "")}
                onRow={(row) => ({
                  onClick: () => openOrder(row.po_no),
                  style: { cursor: "pointer" },
                })}
                locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="当前筛选下没有采购单" /> }}
              />
            )}
          </Card>

          <Card
            size="small"
            title="供应商近 90 天履约"
            extra={<span className="identity-meta">样本门槛 {data.scorecard_min_sample} 单 · 缺失时间戳不硬凑准时/迟到</span>}
          >
            {data.suppliers.length === 0 ? (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="该仓库暂无供应商履约记录" />
            ) : (
              <div className="procurement-supplier-grid">
                {data.suppliers.map((supplier) => <SupplierCard key={supplier.supplier_id} card={supplier} />)}
              </div>
            )}
          </Card>

          {data.unlinked_receipts.length > 0 && (
            <Card
              size="small"
              title={<span>未关联采购单的收货事实 <Tag color="orange">{data.unlinked_receipts.length} 条</Tag></span>}
              extra={<span className="identity-meta">单列保留，不静默丢弃</span>}
            >
              <Alert
                type="warning"
                showIcon
                className="alert-banner"
                message="存在无法关联到本仓库采购单的收货事实"
                description="这些记录不计入采购单履约进度；请核对采购单引用、仓库范围或收货数据来源。"
              />
              <Table<ProcurementReceiptFact>
                size="small"
                rowKey={(row) => `${row.receipt_id}-${row.sku_id}`}
                pagination={false}
                scroll={{ x: 720 }}
                dataSource={data.unlinked_receipts}
                columns={[
                  { title: "收货单", dataIndex: "receipt_id", width: 110, render: (value: string) => <span className="mono">{value}</span> },
                  { title: "SKU", dataIndex: "sku_id", width: 90 },
                  { title: "采购单引用", dataIndex: "purchase_order_ref", width: 130, render: (value: string | null) => value ?? "—" },
                  { title: "计划 / 实收 / 合格", key: "qty", width: 130, render: (_: unknown, row) => `${row.expected_qty} / ${row.received_qty} / ${row.qualified_qty}` },
                  {
                    title: "原因", key: "reason", width: 170,
                    render: (_: unknown, row) => {
                      const reason = row.unlinked_reason === "NO_PO_REF" ? "未填写采购单引用" : row.unlinked_reason === "PO_NOT_FOUND_IN_WAREHOUSE" ? "采购单不存在或不属于当前仓库" : row.unlinked_reason ?? "无法关联";
                      return <Tag color="orange">{reason}</Tag>;
                    },
                  },
                ]}
              />
            </Card>
          )}
        </div>
      )}

      <Drawer
        title={selectedPo ? `采购单 ${selectedPo}` : "采购单履约明细"}
        open={detailOpen}
        onClose={closeDetail}
        width={typeof window !== "undefined" ? Math.min(820, window.innerWidth) : 820}
        destroyOnClose
      >
        {detail.isError && (
          <Alert
            type="error"
            showIcon
            className="alert-banner"
            message="采购单明细加载失败"
            description={formatError(detail.error)}
            action={<Button size="small" onClick={() => detail.refetch()}>重试</Button>}
          />
        )}
        {detail.isLoading && <Card loading />}
        {detail.data && (
          <div>
            <OrderDetailContent detail={detail.data.order} />
            <div className="drawer-section">
              <div className="section-label">供应商近 90 天履约</div>
              {detail.data.supplier ? (
                <SupplierCard card={detail.data.supplier} />
              ) : (
                <div className="muted">当前采购单供应商暂无评分卡。</div>
              )}
            </div>
            <div className="drawer-section">
              <div className="section-label">口径与引用</div>
              <ul className="replenishment-assumptions">
                {detail.data.assumptions.map((item) => <li key={item}>{item}</li>)}
              </ul>
              <details className="tech-details">
                <summary>查看数据引用（{detail.data.citations.length} 条）</summary>
                <div className="code-block">{detail.data.citations.join("\n")}</div>
              </details>
            </div>
          </div>
        )}
      </Drawer>

      <Drawer
        title="采购履约口径与限制"
        open={policyOpen}
        onClose={() => setPolicyOpen(false)}
        width={typeof window !== "undefined" ? Math.min(620, window.innerWidth) : 620}
      >
        {data && (
          <div>
            <div className="drawer-section">
              <div className="section-label">数据版本与来源</div>
              <Descriptions size="small" column={1} className="mb-12">
                <Descriptions.Item label="仓库 / 来源">
                  {data.warehouse_id}{data.warehouse_name ? ` · ${data.warehouse_name}` : ""}
                </Descriptions.Item>
                <Descriptions.Item label="快照版本">v{data.snapshot_version} · 数据格式第 {data.snapshot_schema} 版</Descriptions.Item>
                <Descriptions.Item label="快照时点">{fmtTime(data.snapshot_as_of)}</Descriptions.Item>
                <Descriptions.Item label="查询时点 as_of">{fmtTime(data.as_of)}</Descriptions.Item>
                <Descriptions.Item label="快照校验"><span className="break">{data.snapshot_hash}</span></Descriptions.Item>
                <Descriptions.Item label="评分窗口">
                  近 {data.scorecard_window_days} 天 · 样本门槛 {data.scorecard_min_sample} 单
                </Descriptions.Item>
              </Descriptions>
            </div>
            <div className="drawer-section">
              <div className="section-label">只读边界</div>
              <div className="identity-meta">
                本页只读取既有采购单、采购单行、收货事实与在途批次快照，不新增数据库写入、不改变补货策略或审批结果。
                采购单金额沿用采购单币种；未关联采购单的收货事实单列展示；在途批次按 SKU 归集，仅作供给参考。
              </div>
            </div>
            <div className="drawer-section">
              <div className="section-label">计算口径</div>
              <ul className="replenishment-assumptions">
                {data.assumptions.map((item) => <li key={item}>{item}</li>)}
              </ul>
            </div>
            <div className="drawer-section">
              <div className="section-label">数据引用</div>
              <details className="tech-details">
                <summary>查看数据引用（{data.citations.length} 条）</summary>
                <div className="code-block">{data.citations.join("\n")}</div>
              </details>
            </div>
          </div>
        )}
      </Drawer>
    </div>
  );
}
