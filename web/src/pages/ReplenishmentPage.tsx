import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  Alert, Button, Card, Descriptions, Drawer, Empty, Select, Space, Table, Tag, Typography,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import { ReloadOutlined } from "@ant-design/icons";
import { api, fmtTime, formatError, identityScope, loadIdentity } from "../api/client";
import type { InventoryProjectionPoint, ReplenishmentLine, ReplenishmentPlan } from "../api/types";
import {
  formatMoneyCents,
  promoUpliftSourceLabel,
  replenishmentClassDisplay,
  sortReplenishmentLines,
  transportLabel,
} from "../presentation";

const FILTER_OPTIONS = [
  { value: "all", label: "全部" },
  { value: "suggested", label: "需补货" },
  { value: "STOCKOUT_RISK", label: "断货风险" },
  { value: "PROMO_STOCK", label: "促销备货" },
  { value: "REGULAR", label: "常规补货" },
  { value: "HEALTHY", label: "库存健康" },
  { value: "SLOW_MOVING", label: "慢动 / 无销" },
];

function formatNumber(value: number, digits = 2): string {
  if (!Number.isFinite(value)) return "—";
  return Number.isInteger(value) ? String(value) : value.toFixed(digits);
}

function leadModeText(line: ReplenishmentLine): string {
  if (line.lead_time_days === 30) return "海运";
  if (line.lead_time_days === 7) return "空运";
  return "—";
}

function InventoryProjectionChart({ line }: { line: ReplenishmentLine }) {
  const points = line.projection;
  if (points.length === 0) {
    return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无库存投影" />;
  }
  const W = 680;
  const H = 230;
  const pad = { left: 48, right: 16, top: 18, bottom: 32 };
  const plotW = W - pad.left - pad.right;
  const plotH = H - pad.top - pad.bottom;
  const values = points.flatMap((p) => [p.baseline_qty, p.planned_qty]);
  const rawMin = Math.min(0, ...values);
  const rawMax = Math.max(1, ...values);
  const span = Math.max(rawMax - rawMin, 1);
  const minY = rawMin < 0 ? rawMin - span * 0.08 : 0;
  const maxY = rawMax + span * 0.08;
  const xAt = (i: number) => pad.left + (points.length === 1 ? 0 : (i / (points.length - 1)) * plotW);
  const yAt = (v: number) => pad.top + ((maxY - v) / (maxY - minY)) * plotH;
  const toPath = (key: "baseline_qty" | "planned_qty") => points
    .map((p, i) => `${i === 0 ? "M" : "L"} ${xAt(i).toFixed(1)} ${yAt(p[key]).toFixed(1)}`)
    .join(" ");
  const step = points.length > 1 ? plotW / (points.length - 1) : plotW;
  const arrivalIndex = points.findIndex((p) => p.arrival_qty > 0);
  const yTicks = Array.from(new Set([maxY, 0, minY].map((v) => Math.round(v))))
    .filter((v) => v >= minY && v <= maxY);
  const xTickIndexes = Array.from(new Set([0, Math.floor((points.length - 1) / 2), points.length - 1]));
  const ariaLabel = `${line.sku_id} 库存投影：${points[0].date} 至 ${points[points.length - 1].date}，`
    + `不补货基线${line.stockout_date ? `预计 ${line.stockout_date} 断货` : "窗口内不断货"}`;

  return (
    <div className="projection-wrap">
      <div className="projection-chart">
        <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={ariaLabel}>
          <title>{ariaLabel}</title>
          {points.map((p, i) => (p.promo ? (
            <rect
              key={`promo-${p.date}`}
              x={Math.max(pad.left, xAt(i) - step / 2)}
              y={pad.top}
              width={step}
              height={plotH}
              fill="#fff7e6"
            />
          ) : null))}
          {yTicks.map((tick) => (
            <g key={`y-${tick}`}>
              <line x1={pad.left} x2={W - pad.right} y1={yAt(tick)} y2={yAt(tick)} stroke="#e5e7eb" strokeWidth={1} />
              <text x={pad.left - 6} y={yAt(tick) + 4} textAnchor="end" fontSize={10} fill="#6b7280">{tick}</text>
            </g>
          ))}
          {minY < 0 && maxY > 0 && (
            <line x1={pad.left} x2={W - pad.right} y1={yAt(0)} y2={yAt(0)} stroke="#ef4444" strokeWidth={1} strokeDasharray="4 4" />
          )}
          <path d={toPath("baseline_qty")} fill="none" stroke="#94a3b8" strokeWidth={2} strokeDasharray="6 4" />
          <path d={toPath("planned_qty")} fill="none" stroke="#1677ff" strokeWidth={2.5} />
          {points.map((p: InventoryProjectionPoint, i) => (
            <circle key={`pt-${p.date}`} cx={xAt(i)} cy={yAt(p.planned_qty)} r={1.6} fill="#1677ff">
              <title>{`${p.date} 计划结存 ${p.planned_qty}（不补货基线 ${p.baseline_qty}）`}</title>
            </circle>
          ))}
          {arrivalIndex >= 0 && (
            <g>
              <circle cx={xAt(arrivalIndex)} cy={yAt(points[arrivalIndex].planned_qty)} r={4.5} fill="#1677ff" stroke="#fff" strokeWidth={1.5} />
              <text
                x={Math.min(xAt(arrivalIndex) + 6, W - pad.right - 2)}
                y={Math.max(yAt(points[arrivalIndex].planned_qty) - 8, pad.top + 12)}
                textAnchor="end"
                fontSize={11}
                fill="#1d4ed8"
              >
                {`到货 +${points[arrivalIndex].arrival_qty}`}
              </text>
            </g>
          )}
          {xTickIndexes.map((i) => (
            <text
              key={`x-${i}`}
              x={xAt(i)}
              y={H - 8}
              textAnchor={i === 0 ? "start" : i === points.length - 1 ? "end" : "middle"}
              fontSize={10}
              fill="#6b7280"
            >
              {points[i].date.slice(5)}
            </text>
          ))}
        </svg>
      </div>
      <div className="projection-legend">
        <span className="legend-item"><i className="legend-swatch baseline" />不补货基线</span>
        <span className="legend-item"><i className="legend-swatch planned" />补货后计划</span>
        <span className="legend-item"><i className="legend-swatch promo" />促销日</span>
        <span className="legend-item"><i className="legend-swatch zero" />0 库存线 / 断货</span>
      </div>
      <div className="identity-meta mt-8">
        起始库存 = 可用在库 + 在途（在途未拆 ETA，按当前快照统一并入起始供给）；计划曲线在预计到货日加入建议补货量。
      </div>
    </div>
  );
}

function ReplenishmentDetail({ line, plan }: { line: ReplenishmentLine; plan: ReplenishmentPlan }) {
  const navigate = useNavigate();
  const cls = replenishmentClassDisplay(line.classification);
  const promoDates = line.promo_dates.length ? line.promo_dates.join("、") : "无";
  return (
    <div>
      <Space size={6} wrap>
        <Tag color={cls.color}>{cls.label}</Tag>
        {line.order_urgent && <Tag color="red">已过最晚下单日</Tag>}
        {line.transport && <Tag color={line.transport === "air" ? "blue" : "cyan"}>{transportLabel(line.transport)}</Tag>}
        {line.promo_days > 0 && <Tag color="gold">促销日 {line.promo_days} 天</Tag>}
        <Tag>建议 {line.suggested_qty > 0 ? `${line.suggested_qty} 件` : "暂不补货"}</Tag>
      </Space>

      <Descriptions size="small" column={1} className="mt-16 mb-12">
        <Descriptions.Item label="建议补货 / 成本">
          <strong>{line.suggested_qty > 0 ? `${line.suggested_qty} 件` : "—"}</strong>
          {line.est_cost_cents > 0 ? ` · ${formatMoneyCents(line.est_cost_cents)}` : ""}
        </Descriptions.Item>
        <Descriptions.Item label="预计到货 / 最晚下单">
          {line.arrival_date ?? "—"} / {line.latest_order_date ?? "—"}
        </Descriptions.Item>
        <Descriptions.Item label="预计断货（不补货基线）">
          {line.stockout_date ?? "投影窗口内未断货"}
          {line.stockout_after_plan_date && line.suggested_qty > 0 && line.stockout_after_plan_date === line.stockout_date
            ? `（计划到货前仍缺货：${line.stockout_after_plan_date}）`
            : ""}
        </Descriptions.Item>
        <Descriptions.Item label="有效供给（在库可用 + 在途）">
          {line.effective_supply}（可用在库 {Math.max(0, line.on_hand_qty - line.reserved_qty)} + 在途 {line.in_transit_qty}）
        </Descriptions.Item>
      </Descriptions>

      <div className="drawer-section">
        <div className="section-label">为什么建议这个数量</div>
        <div className="replenishment-explain">
          <div className="explain-step">
            <strong>1. 历史清洗</strong>：清洗前 28 天加权日均 {line.raw_base_daily.toFixed(2)} → 清洗后 {line.base_daily.toFixed(2)}
            （d1={line.d1.toFixed(2)}、d2={line.d2.toFixed(2)}、d3={line.d3.toFixed(2)}）；剔除历史促销日 {line.excluded_promo_days} 天、
            疑似断货日 {line.excluded_stockout_days} 天，有效样本 {line.valid_days} 天。
            {line.cleaning_fallback && " 清洗样本不足，已退回使用非断货日样本。"}
          </div>
          <div className="explain-step">
            <strong>2. 促销修正</strong>：未来 14 天促销日 {line.promo_days} 天（{promoDates}）；上浮 {line.promo_uplift_pct}%
            （来源：{promoUpliftSourceLabel(line.promo_uplift_source)}）；促销增量 {formatNumber(line.promo_extra_qty)} 件。
          </div>
          <div className="explain-step">
            <strong>3. 14 天预测</strong>：ceil({line.base_daily.toFixed(2)} × {plan.policy.horizon_days} + {formatNumber(line.promo_extra_qty)})
            = <strong>{line.forecast_14d} 件</strong>。
          </div>
          <div className="explain-step">
            <strong>4. 安全库存</strong>：ceil({plan.policy.z_score} × √({line.lead_time_days} × {line.demand_sigma.toFixed(2)}²
            + {line.base_daily.toFixed(2)}² × {line.lead_time_sigma_days}²)) = <strong>{line.safety_stock} 件</strong>；
            服务水平 {(plan.policy.service_level_bps / 100).toFixed(0)}%，交期 {line.lead_time_days} 天（{leadModeText(line)}，
            交期波动 σ={line.lead_time_sigma_days} 天）。
          </div>
          <div className="explain-step">
            <strong>5. 目标与取整</strong>：目标 {line.forecast_14d} + 安全 {line.safety_stock} = {line.target_qty}；
            有效供给 {line.effective_supply}；缺口 {line.gap_qty}；按箱规 {line.pack_size}、MOQ 向上取整 {line.moq_qty}
            → 建议 {line.suggested_qty > 0 ? `${line.suggested_qty} 件` : "不补货"}。
          </div>
          <div className="explain-step">
            <strong>6. 时间风险</strong>：不补货基线预计 {line.stockout_date ?? "窗口内不断货"} 断货；
            立即下单预计 {line.arrival_date ?? "—"} 到货；最晚下单日 {line.latest_order_date ?? "—"}
            {line.order_urgent ? "（已晚于数据时点，需立即处理）" : ""}。
          </div>
        </div>
      </div>

      <div className="drawer-section">
        <div className="section-label">库存投影（{plan.policy.projection_days} 天）</div>
        <InventoryProjectionChart line={line} />
      </div>

      <div className="drawer-section">
        <div className="section-label">数据口径与限制</div>
        <ul className="replenishment-assumptions">
          {plan.assumptions.map((item) => <li key={item}>{item}</li>)}
        </ul>
        <details className="tech-details">
          <summary>查看数据引用（{plan.citations.length} 条）</summary>
          <div className="code-block">{plan.citations.join("\n")}</div>
        </details>
      </div>

      <Alert
        type="info"
        showIcon
        message="只读决策支持"
        description="补货工作台不会直接写采购单或改变审批状态；正式申请仍通过审批与执行链路发起。"
      />
      <div className="mt-16">
        <Button type="primary" onClick={() => navigate("/approvals")}>前往审批与执行</Button>
      </div>
    </div>
  );
}

export default function ReplenishmentPage() {
  const identity = loadIdentity()!;
  const defaultWarehouse = identity.warehouse_id ?? "WH-US-01";
  const [warehouse, setWarehouse] = useState(defaultWarehouse);
  const [filter, setFilter] = useState("all");
  const [selectedSku, setSelectedSku] = useState<string | null>(null);

  const plan = useQuery({
    queryKey: ["replenishment", ...identityScope(identity), warehouse],
    queryFn: () => api.replenishmentPlan(warehouse),
  });
  const data = plan.data;
  const sortedLines = useMemo(() => sortReplenishmentLines(data?.lines ?? []), [data]);
  const counts = useMemo(() => ({
    all: sortedLines.length,
    suggested: sortedLines.filter((l) => l.suggested_qty > 0).length,
    STOCKOUT_RISK: sortedLines.filter((l) => l.classification === "STOCKOUT_RISK").length,
    PROMO_STOCK: sortedLines.filter((l) => l.classification === "PROMO_STOCK").length,
    REGULAR: sortedLines.filter((l) => l.classification === "REGULAR").length,
    HEALTHY: sortedLines.filter((l) => l.classification === "HEALTHY").length,
    SLOW_MOVING: sortedLines.filter((l) => l.classification === "SLOW_MOVING").length,
  }), [sortedLines]);
  const visibleLines = useMemo(() => {
    if (filter === "all") return sortedLines;
    if (filter === "suggested") return sortedLines.filter((l) => l.suggested_qty > 0);
    return sortedLines.filter((l) => l.classification === filter);
  }, [filter, sortedLines]);
  const selectedLine = data?.lines.find((line) => line.sku_id === selectedSku) ?? null;

  const columns: ColumnsType<ReplenishmentLine> = [
    {
      title: "SKU / 商品", dataIndex: "sku_id", width: 190, fixed: "left",
      render: (_: unknown, r) => (
        <div>
          <div className="replenishment-sku-title">{r.sku_id}</div>
          <div className="identity-meta">{r.title || "—"}</div>
        </div>
      ),
    },
    {
      title: "分类", dataIndex: "classification", width: 112,
      render: (value: string) => {
        const cls = replenishmentClassDisplay(value);
        return <Tag color={cls.color}>{cls.label}</Tag>;
      },
    },
    {
      title: "日均 / 促销", key: "daily", width: 130,
      render: (_: unknown, r) => (
        <div>
          <strong>{r.base_daily.toFixed(2)}</strong>
          <div className="identity-meta">{r.promo_days > 0 ? `促销 ${r.promo_days} 天` : "无促销日"}</div>
        </div>
      ),
    },
    {
      title: "14 天预测 / 安全库存", key: "forecast", width: 154,
      render: (_: unknown, r) => (
        <div>
          <strong>{r.forecast_14d}</strong>
          <div className="identity-meta">安全 {r.safety_stock}</div>
        </div>
      ),
    },
    {
      title: "有效供给 / 缺口", key: "supply", width: 136,
      render: (_: unknown, r) => (
        <div>
          <strong>{r.effective_supply}</strong>
          <div className={`identity-meta${r.gap_qty > 0 ? " text-danger" : ""}`}>
            缺口 {r.gap_qty > 0 ? `+${r.gap_qty}` : r.gap_qty}
          </div>
        </div>
      ),
    },
    {
      title: "建议补货", key: "suggested", width: 122,
      render: (_: unknown, r) => (
        <div>
          <strong>{r.suggested_qty > 0 ? `${r.suggested_qty}` : "—"}</strong>
          <div className="identity-meta">箱规 {r.pack_size} · 成本 {r.est_cost_cents > 0 ? formatMoneyCents(r.est_cost_cents) : "—"}</div>
        </div>
      ),
    },
    {
      title: "运输 / 到货", key: "transport", width: 130,
      render: (_: unknown, r) => (r.transport ? (
        <div>
          <Tag color={r.transport === "air" ? "blue" : "cyan"}>{transportLabel(r.transport)}</Tag>
          <div className="identity-meta">{r.arrival_date ?? "—"}</div>
        </div>
      ) : <span className="muted">—</span>),
    },
    {
      title: "断货 / 最晚下单", key: "dates", width: 162,
      render: (_: unknown, r) => (r.suggested_qty > 0 ? (
        <div>
          <div>{r.stockout_date ? `断货 ${r.stockout_date}` : "窗口内未断货"}</div>
          <div className="identity-meta">
            最晚下单 {r.latest_order_date ?? "—"}
            {r.order_urgent && <Tag color="red" className="replenishment-inline-tag">已过期</Tag>}
          </div>
        </div>
      ) : <span className="muted">—</span>),
    },
    {
      title: "操作", key: "action", width: 94, fixed: "right",
      render: (_: unknown, r) => (
        <Button
          type="link"
          size="small"
          onClick={(event) => {
            event.stopPropagation();
            setSelectedSku(r.sku_id);
          }}
        >
          查看拆解
        </Button>
      ),
    },
  ];

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">补货计划</h1>
          <div className="page-subtitle">
            按 SKU 展示清洗后日均、促销增量、统计安全库存、预计断货日与最晚下单日；只读决策支持，不直接写入采购单。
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
          <Button icon={<ReloadOutlined />} onClick={() => plan.refetch()} loading={plan.isFetching}>刷新</Button>
        </Space>
      </div>

      {plan.isError && (
        <Alert
          type="error" showIcon className="alert-banner"
          message="补货计划加载失败"
          description={formatError(plan.error)}
        />
      )}
      {!data && plan.isLoading && <Card loading />}

      {data && (
        <div className="stack">
          <Alert
            type="info" showIcon
            message={`策略 ${data.policy_version} · 快照 v${data.snapshot_version} · 数据时点 ${fmtTime(data.snapshot_as_of)} · ${data.warehouse_id}`}
            description="v2 工作台口径：28 天清洗销量、未来 14 天促销日历、95% 服务水平统计安全库存；历史 v1 分析口径保持冻结。"
          />
          {data.summary.urgent_order_count > 0 && (
            <Alert
              type="warning" showIcon
              message={`${data.summary.urgent_order_count} 个 SKU 已过最晚下单日`}
              description="按当前交期与在途合并口径，立即下单最早到货日仍晚于预计断货日，需优先处理。"
            />
          )}
          {data.budget_exceeded && (
            <Alert
              type="error" showIcon
              message="计划采购金额超出预算"
              description="工作台仍展示全部建议，请缩减范围或调整预算后再发起正式申请。"
            />
          )}

          <div className="kpi-grid replenishment-summary-grid">
            <Card size="small" className="summary-card">
              <div className="kpi-label">建议补货 SKU</div>
              <div className="kpi-value">
                {data.summary.suggestion_count}
                <span className="kpi-unit">/ {data.summary.sku_total} SKU</span>
              </div>
              <div className="summary-card-footer">
                <Tag color={data.summary.urgent_order_count > 0 ? "red" : "green"}>立即下单 {data.summary.urgent_order_count} 个</Tag>
                <span className="identity-meta">全部候选按规则评估</span>
              </div>
            </Card>
            <Card size="small" className="summary-card">
              <div className="kpi-label">预计最早断货日</div>
              <div className="kpi-value">{data.summary.earliest_stockout_date ?? "无"}</div>
              <div className="summary-card-footer">
                <Tag color={data.summary.stockout_risk_count > 0 ? "red" : "green"}>断货风险 {data.summary.stockout_risk_count} 个</Tag>
                <span className="identity-meta">按需补货 SKU 的不补货基线</span>
              </div>
            </Card>
            <Card size="small" className="summary-card">
              <div className="kpi-label">促销备货 SKU</div>
              <div className="kpi-value">{data.summary.promo_stock_count}<span className="kpi-unit">个</span></div>
              <div className="summary-card-footer">
                <Tag color="gold">未来 14 天促销日 {data.summary.promo_days_total} 天</Tag>
              </div>
            </Card>
            <Card size="small" className="summary-card">
              <div className="kpi-label">计划采购金额</div>
              <div className="kpi-value">{formatMoneyCents(data.summary.total_cost_cents)}</div>
              <div className="summary-card-footer">
                <Tag color={data.budget_exceeded ? "red" : "green"}>预算占用 {data.summary.budget_utilization_pct}%</Tag>
                <span className="identity-meta">预算 {formatMoneyCents(data.summary.budget_cents)}</span>
              </div>
            </Card>
          </div>

          <Card size="small" title="SKU 补货建议">
            <div className="replenishment-toolbar mb-12">
              <Space size={8} wrap>
                <span className="muted">筛选</span>
                <Select
                  aria-label="筛选补货分类"
                  value={filter}
                  onChange={setFilter}
                  style={{ width: 170 }}
                  options={FILTER_OPTIONS.map((opt) => ({
                    value: opt.value,
                    label: `${opt.label} (${counts[opt.value as keyof typeof counts]})`,
                  }))}
                />
              </Space>
              <Typography.Text type="secondary" className="hide-md">
                排序：有建议优先 → 断货风险 / 紧急优先 → SKU 编号
              </Typography.Text>
            </div>
            <Table<ReplenishmentLine>
              rowKey="sku_id"
              size="small"
              columns={columns}
              dataSource={visibleLines}
              pagination={false}
              scroll={{ x: 1230 }}
              rowClassName={(record) => (record.order_urgent ? "replenishment-urgent-row" : "")}
              onRow={(record) => ({
                onClick: () => setSelectedSku(record.sku_id),
                style: { cursor: "pointer" },
              })}
              locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="当前筛选下没有 SKU" /> }}
            />
          </Card>
        </div>
      )}

      <Drawer
        title={selectedLine ? `${selectedLine.sku_id} · ${selectedLine.title || "补货拆解"}` : "补货拆解"}
        open={Boolean(selectedLine)}
        onClose={() => setSelectedSku(null)}
        width={typeof window !== "undefined" ? Math.min(760, window.innerWidth) : 760}
      >
        {selectedLine && data && <ReplenishmentDetail line={selectedLine} plan={data} />}
      </Drawer>
    </div>
  );
}