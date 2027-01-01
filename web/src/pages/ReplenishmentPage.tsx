import { useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  Alert, Button, Card, Descriptions, Drawer, Empty, Grid, Select, Space, Table, Tag, Typography,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import {
  AppstoreOutlined,
  CoffeeOutlined,
  CompassOutlined,
  FileTextOutlined,
  GlobalOutlined,
  HeartOutlined,
  HomeOutlined,
  MobileOutlined,
  ReloadOutlined,
  RobotOutlined,
  SkinOutlined,
} from "@ant-design/icons";
import { api, fmtTime, formatError, identityScope, loadIdentity } from "../api/client";
import type {
  InboundBatch, InventoryProjectionPoint, ReceiptFact, ReplanDiffLine, ReplenishmentLine, ReplenishmentPlan,
} from "../api/types";
import type { ProductCategoryKey } from "../presentation";
import {
  compareNullableDateAsc,
  filterReplenishmentLines,
  formatMoneyCents,
  formatRateBps,
  inboundBatchStatusDisplay,
  procurementSupplierRiskItems,
  productDisplay,
  promoUpliftSourceLabel,
  receiptBlockReasonText,
  receiptInspectionDisplay,
  replenishmentClassDisplay,
  shortPolicyVersion,
  sortReplenishmentLines,
  supplyBlockReasonLabel,
  transportLabel,
} from "../presentation";

const FILTER_OPTIONS = [
  { value: "all", label: "全部" },
  { value: "suggested", label: "需补货" },
  { value: "urgent", label: "已过期" },
  { value: "blocked", label: "已阻断" },
  { value: "transit", label: "在途风险" },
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

function ProductIcon({ categoryKey }: { categoryKey: ProductCategoryKey }) {
  switch (categoryKey) {
    case "home_storage": return <HomeOutlined />;
    case "kitchen": return <CoffeeOutlined />;
    case "outdoor": return <CompassOutlined />;
    case "pet": return <HeartOutlined />;
    case "electronics": return <MobileOutlined />;
    case "beauty": return <SkinOutlined />;
    case "travel": return <GlobalOutlined />;
    default: return <AppstoreOutlined />;
  }
}

function ProductCell({ line }: { line: ReplenishmentLine }) {
  const product = productDisplay(line.sku_id, line.title);
  return (
    <div
      className="replenishment-product-cell"
      title={`${product.name} · ${product.spec}（仿真演示商品）`}
    >
      <span className={`replenishment-product-icon tone-${product.categoryKey}`} aria-hidden="true">
        <ProductIcon categoryKey={product.categoryKey} />
      </span>
      <div className="replenishment-product-copy">
        <div className="replenishment-product-name">{product.name}</div>
        <div className="replenishment-product-meta">{line.sku_id} · {product.spec}</div>
      </div>
    </div>
  );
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
  const inboundMarkers = points
    .map((p, i) => ({ p, i }))
    .filter(({ p }) => (p.inbound_arrival_qty ?? 0) > 0);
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
          <path d={toPath("planned_qty")} fill="none" stroke="#0071ec" strokeWidth={2.5} />
          {points.map((p: InventoryProjectionPoint, i) => (
            <circle key={`pt-${p.date}`} cx={xAt(i)} cy={yAt(p.planned_qty)} r={1.6} fill="#0071ec">
              <title>{`${p.date} 计划结存 ${p.planned_qty}（不补货基线 ${p.baseline_qty}）`}</title>
            </circle>
          ))}
          {inboundMarkers.map(({ p, i }) => (
            <g key={`inbound-${p.date}`}>
              <circle cx={xAt(i)} cy={yAt(p.planned_qty)} r={4} fill="#fa8c16" stroke="#fff" strokeWidth={1.5} />
              <text
                x={Math.min(Math.max(xAt(i) - 6, pad.left + 2), W - pad.right - 2)}
                y={Math.max(yAt(p.planned_qty) - 8, pad.top + 12)}
                textAnchor="end"
                fontSize={10}
                fill="#b45309"
              >
                {`在途到货 +${p.inbound_arrival_qty}`}
              </text>
            </g>
          ))}
          {arrivalIndex >= 0 && (
            <g>
              <circle cx={xAt(arrivalIndex)} cy={yAt(points[arrivalIndex].planned_qty)} r={4.5} fill="#0071ec" stroke="#fff" strokeWidth={1.5} />
              <text
                x={Math.min(xAt(arrivalIndex) + 6, W - pad.right - 2)}
                y={Math.max(yAt(points[arrivalIndex].planned_qty) - 8, pad.top + 12)}
                textAnchor="end"
                fontSize={11}
                fill="#1d4ed8"
              >
                {`建议到货 +${points[arrivalIndex].arrival_qty}`}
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
        <span className="legend-item"><i className="legend-swatch" style={{ background: "#fa8c16" }} />在途批次到货</span>
        <span className="legend-item"><i className="legend-swatch" style={{ background: "#0071ec" }} />建议补货到货</span>
        <span className="legend-item"><i className="legend-swatch zero" />0 库存线 / 断货</span>
      </div>
      <div className="identity-meta mt-8">
        起始库存 = 可售在库（在库 - 预留 - 冻结 - 不可售；在途不并入起始库存，按批次 ETA 到货日当天入账）；橙色点=在途批次到货，蓝色点=建议补货到货。
      </div>
    </div>
  );
}

function ReplenishmentDetail({ line, plan }: { line: ReplenishmentLine; plan: ReplenishmentPlan }) {
  const navigate = useNavigate();
  const cls = replenishmentClassDisplay(line.classification);
  const product = productDisplay(line.sku_id, line.title);
  const promoDates = line.promo_dates.length ? line.promo_dates.join("、") : "无";
  const warnings = line.supply_warnings ?? [];
  const blockedCodes = new Set(line.block_reasons ?? []);
  const blockWarnings = warnings.filter((w) => blockedCodes.has(w.code));
  const transitWarnings = warnings.filter((w) => !blockedCodes.has(w.code));
  const batches = line.in_transit_batches ?? [];
  const receipts = line.receipt_facts ?? [];
  const receiptColumns: ColumnsType<ReceiptFact> = [
    {
      title: "收货单 / 采购单", dataIndex: "receipt_id", width: 156,
      render: (_: unknown, r) => (
        <div>
          <div className="replenishment-sku-title">{r.receipt_id}</div>
          <div className="identity-meta">{r.purchase_order_ref || "—"} · {r.source_ref || "—"}</div>
        </div>
      ),
    },
    {
      title: "计划 / 实收 / 合格", key: "qty", width: 120,
      render: (_: unknown, r) => (
        <div>
          <strong>{r.expected_qty} / {r.received_qty} / {r.qualified_qty}</strong>
          <div className="identity-meta">差异 {r.shortage_qty > 0 ? `-${r.shortage_qty}` : r.shortage_qty === 0 ? "0" : `+${Math.abs(r.shortage_qty)}`} · 不合格 {r.unqualified_qty}</div>
        </div>
      ),
    },
    {
      title: "质检状态", dataIndex: "inspection_status", width: 108,
      render: (value: string) => {
        const meta = receiptInspectionDisplay(value);
        return <Tag color={meta.color}>{meta.label}</Tag>;
      },
    },
    {
      title: "阻断原因", dataIndex: "block_reasons", width: 150,
      render: (reasons: string[], r) => (r.blocked ? (
        <Space size={4} wrap>
          {reasons.map((code) => <Tag color="red" key={code}>{supplyBlockReasonLabel(code)}</Tag>)}
        </Space>
      ) : <span className="muted">无</span>),
    },
  ];
  const batchColumns: ColumnsType<InboundBatch> = [
    {
      title: "批次 / 来源", dataIndex: "batch_id", width: 148,
      render: (_: unknown, b) => (
        <div>
          <div className="replenishment-sku-title">{b.batch_id}</div>
          <div className="identity-meta">{b.source_ref || "—"}</div>
        </div>
      ),
    },
    { title: "数量", dataIndex: "qty", width: 62, render: (v: number) => `${v} 件` },
    { title: "预计到货 ETA", dataIndex: "eta_date", width: 106 },
    { title: "运输", dataIndex: "transport_mode", width: 68, render: (v: string | null) => transportLabel(v) },
    {
      title: "状态", dataIndex: "status", width: 104,
      render: (value: string, b) => {
        const meta = inboundBatchStatusDisplay(value);
        return (
          <div>
            <Tag color={meta.color}>{meta.label}</Tag>
            {b.late_days > 0 && <div className="identity-meta text-danger">晚于断货 {b.late_days} 天</div>}
          </div>
        );
      },
    },
  ];
  return (
    <div>
      <Space size={6} wrap>
        <Tag bordered={false} className={`replenishment-category-tag tone-${product.categoryKey}`}>{product.category}</Tag>
        <Tag color={cls.color}>{cls.label}</Tag>
        {line.order_urgent && <Tag color="red">已过最晚下单日</Tag>}
        {line.transport && <Tag color={line.transport === "air" ? "blue" : "cyan"}>{transportLabel(line.transport)}</Tag>}
        {line.promo_days > 0 && <Tag color="gold">促销日 {line.promo_days} 天</Tag>}
        {line.late_in_transit_qty > 0 && <Tag color="red">迟到在途 {line.late_in_transit_qty} 件</Tag>}
        {line.overdue_in_transit_qty > 0 && <Tag color="orange">逾期未到 {line.overdue_in_transit_qty} 件</Tag>}
        {line.unallocated_in_transit_qty > 0 && <Tag color="gold">未分批在途 {line.unallocated_in_transit_qty} 件</Tag>}
        {line.arrival_after_stockout && !line.supply_blocked && <Tag color="red">到货晚于断货日 {line.pre_arrival_stockout_days} 天</Tag>}
        {line.supply_blocked && <Tag color="red">已阻断补货</Tag>}
        {line.block_reasons.map((code) => <Tag color="red" key={code}>{supplyBlockReasonLabel(code)}</Tag>)}
        <Tag>建议 {line.supply_blocked ? "0 件（已阻断）" : line.suggested_qty > 0 ? `${line.suggested_qty} 件` : "暂不补货"}</Tag>
      </Space>

      <Descriptions size="small" column={1} className="mt-16 mb-12">
        <Descriptions.Item label={line.supply_blocked ? "补货建议（已阻断）" : "建议补货 / 成本"}>
          {line.supply_blocked ? (
            <strong className="text-danger">暂不出建议（阻断原因：{receiptBlockReasonText(line.block_reasons)}）</strong>
          ) : (
            <>
              <strong>{line.suggested_qty > 0 ? `${line.suggested_qty} 件` : "—"}</strong>
              {line.est_cost_cents > 0 ? ` · ${formatMoneyCents(line.est_cost_cents)}` : ""}
            </>
          )}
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
        <Descriptions.Item label="在途批次合计">
          {line.in_transit_qty} 件（及时 {line.on_time_in_transit_qty} · 迟到 {line.late_in_transit_qty} · 逾期 {line.overdue_in_transit_qty} · 未分批 {line.unallocated_in_transit_qty} · 计划期外 {line.after_horizon_in_transit_qty} · 超出投影 {line.beyond_projection_in_transit_qty}）
        </Descriptions.Item>
      </Descriptions>

      <div className="drawer-section">
        <div className="section-label">预测与供给明细</div>
        <Descriptions size="small" column={1}>
          <Descriptions.Item label="日均销量与促销">
            <strong>{line.base_daily.toFixed(2)}</strong> 件/天
            <span className="identity-meta">
              （清洗前 {line.raw_base_daily.toFixed(2)}；促销 {line.promo_days} 天 · 上浮 {line.promo_uplift_pct}% · {promoUpliftSourceLabel(line.promo_uplift_source)} · 增量 {formatNumber(line.promo_extra_qty)} 件）
            </span>
          </Descriptions.Item>
          <Descriptions.Item label="14 天预测 / 安全库存">
            <strong>{line.forecast_14d}</strong> / <strong>{line.safety_stock}</strong> 件
            <span className="identity-meta">
              （{(plan.policy.service_level_bps / 100).toFixed(0)}% 服务水平，交期 {line.lead_time_days} 天 / {leadModeText(line)}，交期波动 σ={line.lead_time_sigma_days} 天）
            </span>
          </Descriptions.Item>
          <Descriptions.Item label="可售库存分桶">
            <strong>{line.sellable_qty}</strong>
            <span className="identity-meta">
              （可售 = 在库 {line.on_hand_qty} - 预留 {line.reserved_qty} - 冻结 {line.frozen_qty} - 不可售 {line.unusable_qty}；冻结与不可售不参与补货预测）
            </span>
          </Descriptions.Item>
          <Descriptions.Item label="可售在库 / 目标可计入在途 / 14 天目标供给">
            <strong>{line.available_now} / {line.counted_in_transit_qty} / {line.effective_supply}</strong>
            <span className="identity-meta">（目标可计入在途 = ETA 不晚于 14 天计划期末的批次，含迟到在途）</span>
          </Descriptions.Item>
          <Descriptions.Item label="目标缺口 / 过渡缺口 / 原始补货需求">
            {line.gap_qty} / {formatNumber(line.bridge_gap_qty)} / {formatNumber(line.required_qty_raw)} 件
            <span className="identity-meta">（过渡缺口=新单到货后至计划期末的缺口；原始需求取两者较大值）</span>
          </Descriptions.Item>
        </Descriptions>
      </div>

      {blockWarnings.length > 0 && (
        <Alert
          type="error"
          showIcon
          className="mb-12"
          message="收货质检阻断提示"
          description={(
            <ul style={{ margin: 0, paddingLeft: 18 }}>
              {blockWarnings.map((w, idx) => <li key={`${w.code}-${idx}`}>{w.message}</li>)}
            </ul>
          )}
        />
      )}

      {transitWarnings.length > 0 && (
        <Alert
          type="warning"
          showIcon
          className="mb-12"
          message="在途批次提示"
          description={(
            <ul style={{ margin: 0, paddingLeft: 18 }}>
              {transitWarnings.map((w, idx) => <li key={`${w.code}-${idx}`}>{w.message}</li>)}
            </ul>
          )}
        />
      )}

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
            <strong>5. 库存分桶与目标取整</strong>：可售在库 {line.sellable_qty} = 在库 {line.on_hand_qty} - 预留 {line.reserved_qty}
            - 冻结 {line.frozen_qty} - 不可售 {line.unusable_qty}；目标 {line.forecast_14d} + 安全 {line.safety_stock} = {line.target_qty}；
            可售在库 {line.available_now}；按 ETA 计入 14 天目标供给的在途 {line.counted_in_transit_qty}（及时 {line.on_time_in_transit_qty}、迟到 {line.late_in_transit_qty}）；
            目标供给 {line.effective_supply}；目标缺口 {line.gap_qty}；新单到货后至计划期末过渡缺口 {formatNumber(line.bridge_gap_qty)}；
            原始需求 {formatNumber(line.required_qty_raw)} 件，按箱规 {line.pack_size}、MOQ 向上取整 {line.moq_qty}
            → {line.supply_blocked
              ? `收货/质检异常（${receiptBlockReasonText(line.block_reasons)}），不输出补货建议`
              : `建议 ${line.suggested_qty > 0 ? `${line.suggested_qty} 件` : "不补货"}`}。
          </div>
          <div className="explain-step">
            <strong>6. 在途按 ETA 排期</strong>：起始库存只取可售在库 {line.available_now} 件，在途合计 {line.in_transit_qty} 件不并入起始库存，
            按批次 ETA 到货日逐日入账；逾期未到 {line.overdue_in_transit_qty} 件、未分批 {line.unallocated_in_transit_qty} 件、
            计划期外 {line.after_horizon_in_transit_qty} 件、超出投影 {line.beyond_projection_in_transit_qty} 件均保守不计入可用供给。
            迟到在途不能避免断货日前的缺口，需用上面的过渡缺口单独覆盖
            {line.arrival_after_stockout && line.arrival_date
              ? `；最早到货 ${line.arrival_date} 晚于预计断货日 ${line.pre_arrival_stockout_days} 天，需同步催货/调拨/加急`
              : ""}。
          </div>
          <div className="explain-step">
            <strong>7. 时间风险</strong>：不补货基线预计 {line.stockout_date ?? "窗口内不断货"} 断货；
            立即下单预计 {line.arrival_date ?? "—"} 到货；最晚下单日 {line.latest_order_date ?? "—"}
            {line.order_urgent ? "（已晚于数据时点，需立即处理）" : ""}
            {line.supply_blocked ? "；当前已被收货/质检事实阻断，需先处理 WMS 收货或质检差异。" : "。"}
          </div>
        </div>
      </div>

      <div className="drawer-section">
        <div className="section-label">收货与质检事实</div>
        {receipts.length === 0 ? (
          <div className="identity-meta">当前快照没有收货质检事实（schema {plan.snapshot_schema}），不触发收货/质检阻断。</div>
        ) : (
          <Table<ReceiptFact>
            rowKey="receipt_id"
            size="small"
            columns={receiptColumns}
            dataSource={receipts}
            pagination={false}
            scroll={{ x: 540 }}
          />
        )}
      </div>

      <div className="drawer-section">
        <div className="section-label">库存投影（{plan.policy.projection_days} 天）</div>
        <InventoryProjectionChart line={line} />
      </div>

      <div className="drawer-section">
        <div className="section-label">在途批次（ETA 排期）</div>
        {batches.length === 0 ? (
          <div className="identity-meta">
            {line.in_transit_qty > 0
              ? `在途合计 ${line.in_transit_qty} 件但没有批次明细，差额按未分批处理并保守不计入供给。`
              : "当前快照没有在途批次。"}
          </div>
        ) : (
          <Table<InboundBatch>
            rowKey="batch_id"
            size="small"
            columns={batchColumns}
            dataSource={batches}
            pagination={false}
            scroll={{ x: 520 }}
          />
        )}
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
  const navigate = useNavigate();
  const defaultWarehouse = identity.warehouse_id ?? "WH-US-01";
  const [searchParams] = useSearchParams();
  const replanFrom = searchParams.get("replan_from") ?? undefined;
  const [warehouse, setWarehouse] = useState(defaultWarehouse);
  const [filter, setFilter] = useState("all");
  const [selectedSku, setSelectedSku] = useState<string | null>(null);
  const screens = Grid.useBreakpoint();
  const compactTable = screens.md === false;
  const [policyOpen, setPolicyOpen] = useState(false);

  const plan = useQuery({
    queryKey: ["replenishment", ...identityScope(identity), warehouse, replanFrom ?? "current"],
    queryFn: () => api.replenishmentPlan(warehouse, undefined, replanFrom),
  });
  const procurementHint = useQuery({
    queryKey: ["procurement-supplier-hint", ...identityScope(identity), warehouse],
    queryFn: () => api.procurementOverview(warehouse),
    retry: false,
    staleTime: 30_000,
  });
  const supplierRiskItems = useMemo(
    () => (procurementHint.data ? procurementSupplierRiskItems(procurementHint.data.summary) : []),
    [procurementHint.data],
  );
  const data = plan.data;
  const sortedLines = useMemo(() => sortReplenishmentLines(data?.lines ?? []), [data]);
  const counts = useMemo(() => ({
    all: sortedLines.length,
    suggested: sortedLines.filter((l) => l.suggested_qty > 0).length,
    urgent: sortedLines.filter((l) => l.order_urgent).length,
    blocked: sortedLines.filter((l) => l.supply_blocked).length,
    transit: filterReplenishmentLines(sortedLines, "transit").length,
    STOCKOUT_RISK: sortedLines.filter((l) => l.classification === "STOCKOUT_RISK").length,
    PROMO_STOCK: sortedLines.filter((l) => l.classification === "PROMO_STOCK").length,
    REGULAR: sortedLines.filter((l) => l.classification === "REGULAR").length,
    HEALTHY: sortedLines.filter((l) => l.classification === "HEALTHY").length,
    SLOW_MOVING: sortedLines.filter((l) => l.classification === "SLOW_MOVING").length,
  }), [sortedLines]);
  const visibleLines = useMemo(
    () => filterReplenishmentLines(sortedLines, filter),
    [filter, sortedLines],
  );
  const toggleFilter = (next: string) => setFilter((current) => (current === next ? "all" : next));
  const selectedLine = data?.lines.find((line) => line.sku_id === selectedSku) ?? null;
  const selectedProduct = selectedLine ? productDisplay(selectedLine.sku_id, selectedLine.title) : null;

  const columns: ColumnsType<ReplenishmentLine> = [
    {
      title: "SKU / 商品", dataIndex: "sku_id", width: compactTable ? 196 : 226,
      fixed: compactTable ? undefined : "left",
      render: (_: unknown, r) => <ProductCell line={r} />,
    },
    {
      title: "商品分类", dataIndex: "sku_id", width: 96, responsive: ["md"],
      render: (_: unknown, r) => {
        const product = productDisplay(r.sku_id, r.title);
        return (
          <Tag bordered={false} className={`replenishment-category-tag tone-${product.categoryKey}`}>
            {product.category}
          </Tag>
        );
      },
    },
    {
      title: "风险分类", dataIndex: "classification", width: compactTable ? 104 : 116,
      render: (value: string, r) => {
        const cls = replenishmentClassDisplay(value);
        return (
          <Space size={4} wrap>
            <Tag color={cls.color}>{cls.label}</Tag>
            {r.supply_blocked && <Tag color="red">已阻断</Tag>}
          </Space>
        );
      },
    },
    {
      title: "可售 / 在途", key: "supply", width: 148, responsive: ["md"],
      render: (_: unknown, r) => {
        const exceptions = [
          r.overdue_in_transit_qty > 0 ? `逾期 ${r.overdue_in_transit_qty}` : null,
          r.unallocated_in_transit_qty > 0 ? `未分批 ${r.unallocated_in_transit_qty}` : null,
          r.beyond_projection_in_transit_qty > 0 ? `超投影 ${r.beyond_projection_in_transit_qty}` : null,
          r.in_transit_mismatch ? "批次不一致" : null,
        ].filter(Boolean) as string[];
        return (
          <div>
            <strong className="replenishment-metric">{r.available_now}</strong>
            <div
              className="identity-meta replenishment-nowrap"
              title={`可售在库 ${r.available_now}（在库 ${r.on_hand_qty} - 预留 ${r.reserved_qty} - 冻结 ${r.frozen_qty} - 不可售 ${r.unusable_qty}）；及时 ${r.on_time_in_transit_qty} · 迟到 ${r.late_in_transit_qty}`}
            >
              及时 {r.on_time_in_transit_qty} · 迟到 {r.late_in_transit_qty}
            </div>
            {exceptions.length > 0 && (
              <div className="identity-meta text-danger replenishment-nowrap" title={exceptions.join(" · ")}>
                {exceptions.join(" · ")}
              </div>
            )}
          </div>
        );
      },
    },
    {
      title: "建议补货", key: "suggested", width: compactTable ? 128 : 156,
      sorter: (a, b) => a.suggested_qty - b.suggested_qty,
      sortDirections: ["descend", "ascend"],
      render: (_: unknown, r) => (r.supply_blocked ? (
        <div>
          <Tag color="red">已阻断 · 建议 0 件</Tag>
          <div
            className="identity-meta text-danger replenishment-clamp"
            title={receiptBlockReasonText(r.block_reasons)}
          >
            {receiptBlockReasonText(r.block_reasons)}
          </div>
        </div>
      ) : (
        <div>
          <strong className="replenishment-metric">{r.suggested_qty > 0 ? r.suggested_qty : "—"}</strong>
          <div className="identity-meta replenishment-nowrap">
            箱规 {r.pack_size}{r.est_cost_cents > 0 ? ` · ${formatMoneyCents(r.est_cost_cents)}` : ""}
          </div>
          {r.suggested_qty > 0 && r.transport && (
            <div className="identity-meta replenishment-nowrap">
              {transportLabel(r.transport)} · {r.arrival_date ?? "到货待定"}
            </div>
          )}
        </div>
      )),
    },
    {
      title: "断货日", key: "stockout", width: compactTable ? 96 : 104,
      sorter: (a, b) => compareNullableDateAsc(a.stockout_date, b.stockout_date),
      sortDirections: ["ascend", "descend"],
      render: (_: unknown, r) => {
        if (r.suggested_qty <= 0) return <span className="muted">—</span>;
        if (!r.stockout_date) return <span className="muted">窗口内未断货</span>;
        return <span className="replenishment-nowrap">{r.stockout_date}</span>;
      },
    },
    {
      title: "最晚下单", key: "latest_order", width: 128, responsive: ["md"],
      sorter: (a, b) => compareNullableDateAsc(a.latest_order_date, b.latest_order_date),
      sortDirections: ["ascend", "descend"],
      render: (_: unknown, r) => (r.suggested_qty > 0 && r.latest_order_date ? (
        <div>
          <div className="replenishment-nowrap">{r.latest_order_date}</div>
          {r.order_urgent && <Tag color="red" className="replenishment-inline-tag">已过期</Tag>}
        </div>
      ) : <span className="muted">—</span>),
    },
    {
      title: "操作", key: "action", width: 84, fixed: compactTable ? undefined : "right", responsive: ["md"],
      render: (_: unknown, r) => (
        <Button
          type="link"
          size="small"
          className="replenishment-action-btn"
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
    <div className="replenishment-page">
      <div className="page-header">
        <div>
          <h1 className="page-title">补货计划</h1>
          <div className="page-subtitle">
            按 SKU 给出补货建议，说明断货、最晚下单与库存依据；只读决策支持，不直接写入采购单。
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
          <Button
            type="primary"
            ghost
            icon={<RobotOutlined />}
            title="跳转到经营问答并预填补货规划场景（只读，不自动提交、不冻结变更）"
            onClick={() => navigate(`/analysis?scene=REPLENISHMENT_PLAN&warehouse_id=${encodeURIComponent(warehouse)}`)}
          >
            Agent 补货规划
          </Button>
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
          {data.replan_diff && (
            <Alert
              type="warning"
              showIcon
              className="alert-banner"
              message="原补货需求已失效，以下为按最新快照重算的结果"
              description={(
                <div>
                  <div className="mb-8">
                    对比原需求 {data.replan_diff.compare_change_id}（{data.replan_diff.reason === "PROPOSAL_EXPIRED" ? "需求超时" : data.replan_diff.reason === "REPLAN_REQUIRED" ? "计划已变化" : "状态变化"}）：
                    原快照 v{data.replan_diff.old.snapshot_version ?? "—"} {data.replan_diff.old.policy_version ?? ""}
                    → 当前快照 v{data.replan_diff.current.snapshot_version ?? "—"} {data.replan_diff.current.policy_version ?? ""}，变化 {data.replan_diff.changed ? "有" : "无"}。
                    若确认采用新计划，请重新向审批人提交补货申请。
                  </div>
                  <Table<ReplanDiffLine>
                    rowKey="sku_id"
                    size="small"
                    pagination={false}
                    scroll={{ x: 720 }}
                    dataSource={data.replan_diff.lines}
                    locale={{ emptyText: "新旧建议无差异" }}
                    columns={[
                      { title: "SKU", dataIndex: "sku_id", width: 96 },
                      {
                        title: "数量（原 → 新）", key: "qty", width: 128,
                        render: (_: unknown, r) => `${r.old_qty} → ${r.new_qty}`,
                      },
                      {
                        title: "运输（原 → 新）", key: "transport", width: 120,
                        render: (_: unknown, r) => `${r.old_transport ? transportLabel(r.old_transport) : "—"} → ${r.new_transport ? transportLabel(r.new_transport) : "—"}`,
                      },
                      {
                        title: "到货日（原 → 新）", key: "arrival", width: 176,
                        render: (_: unknown, r) => `${r.old_arrival_date ?? "—"} → ${r.new_arrival_date ?? "—"}`,
                      },
                      {
                        title: "最晚下单日（原 → 新）", key: "latest", width: 190,
                        render: (_: unknown, r) => `${r.old_latest_order_date ?? "—"} → ${r.new_latest_order_date ?? "—"}`,
                      },
                      {
                        title: "变化", dataIndex: "change", width: 88,
                        render: (value: string) => (
                          <Tag color={value === "CHANGED" ? "orange" : value === "ADDED" ? "green" : value === "REMOVED" ? "red" : "default"}>
                            {value === "CHANGED" ? "已变化" : value === "ADDED" ? "新增" : value === "REMOVED" ? "移除" : "未变化"}
                          </Tag>
                        ),
                      },
                    ]}
                  />
                </div>
              )}
            />
          )}
          <div className="replenishment-status-bar">
            <div className="replenishment-status-main">
              <span className="replenishment-status-dot" aria-hidden="true" />
              <span className="replenishment-status-label">数据更新于 {fmtTime(data.snapshot_as_of)}</span>
              <span className="replenishment-status-sep" aria-hidden="true">·</span>
              <span>策略 {shortPolicyVersion(data.policy_version)}</span>
              {data.validity && (
                <>
                  <span className="replenishment-status-sep" aria-hidden="true">·</span>
                  <span title={data.validity.ttl_note}>
                    需求时效 常规 {data.validity.proposal_ttl_minutes} 分钟 / 紧急 {data.validity.urgent_proposal_ttl_minutes} 分钟
                  </span>
                </>
              )}
              <span className="replenishment-status-sep" aria-hidden="true">·</span>
              <span>{data.warehouse_id}</span>
              <Tag color="blue" bordered={false}>仿真演示数据</Tag>
            </div>
            <div className="replenishment-status-actions">
              <div className="replenishment-risk-chips" role="group" aria-label="风险摘要，点击筛选">
                {data.summary.supply_blocked_sku_count > 0 && (
                  <button
                    type="button"
                    className="replenishment-risk-chip replenishment-risk-chip--danger"
                    aria-pressed={filter === "blocked"}
                    title="点击筛选已阻断 SKU"
                    onClick={() => toggleFilter("blocked")}
                  >
                    阻断 <strong className="replenishment-risk-count">{data.summary.supply_blocked_sku_count}</strong>
                  </button>
                )}
                {data.summary.urgent_order_count > 0 && (
                  <button
                    type="button"
                    className="replenishment-risk-chip replenishment-risk-chip--danger"
                    aria-pressed={filter === "urgent"}
                    title="点击筛选已过最晚下单日的 SKU"
                    onClick={() => toggleFilter("urgent")}
                  >
                    已过期 <strong className="replenishment-risk-count">{data.summary.urgent_order_count}</strong>
                  </button>
                )}
                {data.summary.in_transit_warning_sku_count > 0 && (
                  <button
                    type="button"
                    className="replenishment-risk-chip replenishment-risk-chip--warning"
                    aria-pressed={filter === "transit"}
                    title="点击筛选存在在途批次风险提示的 SKU"
                    onClick={() => toggleFilter("transit")}
                  >
                    在途风险 <strong className="replenishment-risk-count">{data.summary.in_transit_warning_sku_count}</strong>
                  </button>
                )}
                {data.budget_exceeded && (
                  <button
                    type="button"
                    className="replenishment-risk-chip replenishment-risk-chip--danger"
                    title="查看预算超支说明"
                    onClick={() => setPolicyOpen(true)}
                  >
                    预算超支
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
                数据口径
              </Button>
            </div>
          </div>

          <div className="kpi-grid replenishment-summary-grid">
            <Card size="small" className="summary-card">
              <div className="kpi-label">建议补货 SKU</div>
              <div className="kpi-value">
                {data.summary.suggestion_count}
                <span className="kpi-unit">/ {data.summary.sku_total} SKU</span>
              </div>
              <div className="summary-card-footer">
                <Tag color={data.summary.urgent_order_count > 0 ? "red" : "green"}>立即下单 {data.summary.urgent_order_count}</Tag>
                {data.summary.in_transit_warning_sku_count > 0 && (
                  <Tag color="orange">在途 {data.summary.in_transit_warning_sku_count}</Tag>
                )}
                {data.summary.supply_blocked_sku_count > 0 && (
                  <Tag color="red">阻断 {data.summary.supply_blocked_sku_count}</Tag>
                )}
              </div>
            </Card>
            <Card size="small" className="summary-card">
              <div className="kpi-label">预计最早断货日</div>
              <div className="kpi-value">{data.summary.earliest_stockout_date ?? "无"}</div>
              <div className="summary-card-footer">
                <Tag color={data.summary.stockout_risk_count > 0 ? "red" : "green"}>断货风险 {data.summary.stockout_risk_count} 个</Tag>
                <span className="identity-meta" title="按需补货 SKU 的不补货基线（含在途 ETA 批次）">不补货基线</span>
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

          {supplierRiskItems.length > 0 && procurementHint.data && (
            <Alert
              type="warning"
              showIcon
              className="alert-banner procurement-hint-alert"
              message="供应商交期风险提示"
              description={(
                <span>
                  {supplierRiskItems.join(" · ")}
                  {procurementHint.data.summary.scored_supplier_count > 0 && procurementHint.data.summary.on_time_rate_bps !== null
                    ? ` · 近 ${procurementHint.data.scorecard_window_days} 天供应商准时率 ${formatRateBps(procurementHint.data.summary.on_time_rate_bps)}`
                    : ""}
                  {" "}· 仅作只读参考，不改变当前补货数量与建议。
                </span>
              )}
              action={(
                <Button
                  size="small"
                  onClick={() => navigate(`/procurement?warehouse=${encodeURIComponent(warehouse)}`)}
                >
                  查看采购履约
                </Button>
              )}
            />
          )}

          <Card
            size="small"
            title={<span>SKU 补货建议</span>}
          >
            <div className="replenishment-toolbar mb-12">
              <Space size={8} wrap>
                <span className="muted">筛选</span>
                <Select
                  aria-label="筛选风险分类"
                  value={filter}
                  onChange={setFilter}
                  style={{ width: 180 }}
                  options={FILTER_OPTIONS.map((opt) => ({
                    value: opt.value,
                    label: `${opt.label} (${counts[opt.value as keyof typeof counts]})`,
                  }))}
                />
              </Space>
              <Typography.Text type="secondary" className="replenishment-result-count">
                显示 {visibleLines.length} / {sortedLines.length} 个 SKU
              </Typography.Text>
            </div>
            <p className="replenishment-mobile-hint">左右滑动查看完整列 · 点按任意行查看补货拆解</p>
            <Table<ReplenishmentLine>
              className="replenishment-table"
              rowKey="sku_id"
              size="small"
              columns={columns}
              dataSource={visibleLines}
              pagination={false}
              scroll={{ x: compactTable ? 524 : 1058 }}
              rowClassName={(record) => (record.supply_blocked ? "replenishment-blocked-row" : record.order_urgent ? "replenishment-urgent-row" : "")}
              onRow={(record) => ({
                tabIndex: 0,
                "aria-label": `查看 ${record.sku_id} 补货拆解`,
                onClick: () => setSelectedSku(record.sku_id),
                onKeyDown: (event) => {
                  if (event.key === "Enter" || event.key === " ") {
                    event.preventDefault();
                    setSelectedSku(record.sku_id);
                  }
                },
                style: { cursor: "pointer" },
              })}
              locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="当前筛选下没有 SKU" /> }}
            />
          </Card>
        </div>
      )}

      <Drawer
        title={selectedLine && selectedProduct
          ? `${selectedLine.sku_id} · ${selectedProduct.name} · ${selectedProduct.spec}`
          : "补货拆解"}
        open={Boolean(selectedLine)}
        onClose={() => setSelectedSku(null)}
        width={typeof window !== "undefined" ? Math.min(760, window.innerWidth) : 760}
      >
        {selectedLine && data && <ReplenishmentDetail line={selectedLine} plan={data} />}
      </Drawer>

      <Drawer
        title="数据口径与限制"
        open={policyOpen}
        onClose={() => setPolicyOpen(false)}
        width={typeof window !== "undefined" ? Math.min(620, window.innerWidth) : 620}
      >
        {data && (
          <div>
            <div className="drawer-section">
              <div className="section-label">数据版本与来源</div>
              <Descriptions size="small" column={1} className="mb-12">
                <Descriptions.Item label="策略版本">
                  {data.policy_version}（{shortPolicyVersion(data.policy_version)}；历史 v1–v4 口径保持冻结）
                </Descriptions.Item>
                {data.validity && (
                  <Descriptions.Item label="需求时效">
                    常规 {data.validity.proposal_ttl_minutes} 分钟 / 紧急 {data.validity.urgent_proposal_ttl_minutes} 分钟（提交后开始计时，过期需重新计算）
                  </Descriptions.Item>
                )}
                <Descriptions.Item label="快照版本">
                  v{data.snapshot_version} · 快照 schema {data.snapshot_schema}
                </Descriptions.Item>
                <Descriptions.Item label="数据时点">{fmtTime(data.snapshot_as_of)}</Descriptions.Item>
                <Descriptions.Item label="仓库 / 来源">
                  {data.warehouse_id}{data.source_system ? ` · ${data.source_system}` : ""}
                </Descriptions.Item>
                <Descriptions.Item label="快照校验">
                  <span className="break">{data.snapshot_hash}</span>
                </Descriptions.Item>
              </Descriptions>
            </div>

            <div className="drawer-section">
              <div className="section-label">计算口径</div>
              <ul className="replenishment-assumptions">
                {data.assumptions.map((item) => <li key={item}>{item}</li>)}
              </ul>
            </div>

            {(data.summary.supply_blocked_sku_count > 0
              || data.summary.urgent_order_count > 0
              || data.summary.in_transit_warning_sku_count > 0
              || data.budget_exceeded) && (
              <div className="drawer-section">
                <div className="section-label">当前风险提示</div>
                {data.summary.supply_blocked_sku_count > 0 && (
                  <Alert
                    type="error" showIcon className="mb-12"
                    message={`${data.summary.supply_blocked_sku_count} 个 SKU 被收货/质检事实阻断补货`}
                    description={`收货数量差异 ${data.summary.receiving_discrepancy_sku_count} 个 · 待检 ${data.summary.pending_inspection_sku_count} 个 · 质检差异 ${data.summary.quality_discrepancy_sku_count} 个；阻断 SKU 建议置 0，请先核对 WMS 收货单与质检结果，再重新导入只读快照。`}
                  />
                )}
                {data.summary.urgent_order_count > 0 && (
                  <Alert
                    type="warning" showIcon className="mb-12"
                    message={`${data.summary.urgent_order_count} 个 SKU 已过最晚下单日`}
                    description="按当前交期与在途批次 ETA 逐日模拟，立即下单最早到货日仍晚于预计断货日，需优先处理并同步催在途/调拨/加急。"
                  />
                )}
                {data.summary.in_transit_warning_sku_count > 0 && (
                  <Alert
                    type="warning" showIcon className="mb-12"
                    message={`${data.summary.in_transit_warning_sku_count} 个 SKU 存在在途批次风险提示`}
                    description={`迟到在途 ${data.summary.late_in_transit_sku_count} 个 SKU（${data.summary.late_in_transit_qty_total} 件）、逾期未到 ${data.summary.overdue_in_transit_sku_count} 个、未分批在途 ${data.summary.unallocated_in_transit_sku_count} 个；这些在途不会按总数直接抵扣供给，请展开 SKU 核对批次 ETA。`}
                  />
                )}
                {data.budget_exceeded && (
                  <Alert
                    type="error" showIcon className="mb-12"
                    message="计划采购金额超出预算"
                    description="工作台仍展示全部建议，请缩减范围或调整预算后再发起正式申请。"
                  />
                )}
              </div>
            )}

            <div className="drawer-section">
              <div className="section-label">仿真说明</div>
              <div className="identity-meta">
                商品名称、规格与品类为仿真演示映射，不对应真实品牌或商品；数据为只读演示快照，v4 工作台口径中可售在库 = 在库 - 预留 - 冻结 - 不可售，在途按批次 ETA 逐日入账，收货/质检异常阻断建议；不接真实生产平台或支付系统。
              </div>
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