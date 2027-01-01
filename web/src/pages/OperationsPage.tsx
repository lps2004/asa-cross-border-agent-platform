import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Alert, Button, Card, Descriptions, Drawer, Empty, Select, Space, Table, Tabs, Tag, Typography,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import { CheckCircleOutlined, MessageOutlined, ReloadOutlined } from "@ant-design/icons";
import { api, fmtTime, formatError, identityScope, loadIdentity } from "../api/client";
import type {
  OperationsDataFreshness, OperationsOverview, OperationsProductRow, ProductSelectionPayload, SelectionCandidate,
} from "../api/types";
import AgentInterpretationDrawer, { type AgentInterpretScene } from "../components/AgentInterpretationDrawer";
import CompetitorDiffPanel from "../components/CompetitorDiffPanel";
import ProductIcon from "../components/ProductIcon";
import {
  formatBps, formatCurrencyCents, formatMoneyCents, productCategoryLabel, productDisplay, selectionCostBasisLabel,
  selectionDimensionLabel, selectionDimensionSummary, selectionGapDetail, selectionGapLabel, selectionPriceBasisLabel,
  selectionReasonSummary, selectionReasonText, selectionRecommendationDisplay, selectionRecommendationReason,
  selectionRecommendationSummary, snapshotSourceTypeLabel, supplierScorecardStatusLabel,
} from "../presentation";

type OperationsTab = "overview" | "selection" | "competitor";

const WINDOW_OPTIONS = [
  { value: 30, label: "近 30 天" },
  { value: 60, label: "近 60 天" },
  { value: 90, label: "近 90 天" },
];

const SELECTION_DIMENSIONS = ["demand", "competition", "margin", "supply", "risk"] as const;

function fmtWindowRange(freshness: OperationsDataFreshness): string {
  if (!freshness.sales_window_start || !freshness.sales_window_end) return "暂无有效已支付订单";
  return `${fmtTime(freshness.sales_window_start)} ~ ${fmtTime(freshness.sales_window_end)}`;
}

function FreshnessStrip({ freshness, windowDays }: { freshness: OperationsDataFreshness; windowDays: number }) {
  return (
    <div className="operations-freshness" aria-label="数据新鲜度">
      <div className="operations-freshness-item">
        <span className="operations-freshness-label">销售窗口</span>
        <span className="operations-freshness-value">{fmtWindowRange(freshness)}</span>
        <span className="identity-meta">
          近 {windowDays} 天 · 锚定有效已支付订单最大 paid_at（销售时点 {fmtTime(freshness.sales_as_of)}）
        </span>
      </div>
      <div className="operations-freshness-item">
        <span className="operations-freshness-label">库存快照</span>
        <span className="operations-freshness-value">{fmtTime(freshness.inventory_as_of)}</span>
        <span className="identity-meta">
          快照 v{freshness.supply_snapshot_version} · 与销售窗口分开披露，不混为同一时刻
        </span>
      </div>
    </div>
  );
}

function ProductGapTags({ gaps }: { gaps: string[] }) {
  if (!gaps || gaps.length === 0) {
    return (
      <span className="operations-gap-none" title="当前销售窗口与库存快照中未识别到口径缺口">
        <CheckCircleOutlined aria-hidden="true" />
        无缺口
      </span>
    );
  }
  return (
    <Space size={4} wrap>
      {gaps.map((gap) => (
        <Tag key={gap} color="gold" title={gap}>{selectionGapLabel(gap)}</Tag>
      ))}
    </Space>
  );
}

function OverviewPanel({ data }: { data: OperationsOverview }) {
  const summary = data.summary;
  const activeSkuCount = data.products.filter((row) => row.units_sold > 0).length;
  const columns: ColumnsType<OperationsProductRow> = [
    {
      title: "商品 / SKU",
      key: "product",
      width: 280,
      render: (_: unknown, row) => {
        const product = productDisplay(row.sku_id, row.title);
        return (
          <div className="replenishment-product-cell operations-product-cell">
            <span className={`replenishment-product-icon tone-${product.categoryKey}`} aria-hidden="true">
              <ProductIcon categoryKey={product.categoryKey} />
            </span>
            <div className="replenishment-product-copy">
              <div className="replenishment-product-name">{product.name}</div>
              <div className="replenishment-product-meta">{row.sku_id} · {product.category} · {product.spec}</div>
            </div>
          </div>
        );
      },
    },
    {
      title: "销量 / 退货",
      key: "sales",
      width: 130,
      render: (_: unknown, row) => (
        <div>
          <div>{row.units_sold} 件 / {row.returned_units} 件</div>
          <div className="identity-meta">退货率 {formatBps(row.return_rate_bps)}</div>
        </div>
      ),
    },
    {
      title: "净货款收入",
      key: "revenue",
      width: 130,
      render: (_: unknown, row) => <span className="operations-money">{formatMoneyCents(row.net_goods_revenue_cents)}</span>,
    },
    {
      title: "估算毛利",
      key: "margin",
      width: 136,
      render: (_: unknown, row) => (
        row.estimated_gross_margin_cents === null
          ? <span className="muted">数据不足</span>
          : (
            <div>
              <div className="operations-money">{formatMoneyCents(row.estimated_gross_margin_cents)}</div>
              <div className="identity-meta">毛利率 {formatBps(row.estimated_gross_margin_rate_bps)}</div>
            </div>
          )
      ),
    },
    {
      title: "库存（可用 / 在手 / 在途）",
      key: "stock",
      width: 180,
      render: (_: unknown, row) => (
        <div>
          <div>可用 {row.available_qty} 件</div>
          <div className="identity-meta">在手 {row.on_hand_qty} · 预留 {row.reserved_qty} · 在途 {row.in_transit_qty}</div>
        </div>
      ),
    },
    {
      title: "数据缺口",
      key: "gaps",
      width: 140,
      render: (_: unknown, row) => <ProductGapTags gaps={row.data_gaps} />,
    },
  ];

  return (
    <div className="stack">
      <div className="kpi-grid operations-summary-grid">
        <Card size="small" className="summary-card">
          <div className="kpi-label">净货款收入</div>
          <div className="kpi-value">{formatMoneyCents(summary.net_goods_revenue_cents)}</div>
          <div className="kpi-label">
            成交 {summary.orders_count} 单 · 客单价 {formatMoneyCents(summary.average_order_value_cents)}
          </div>
          <div className="summary-card-footer">
            <Tag>不含运费</Tag>
            <span className="identity-meta">PAID / SHIPPED / DELIVERED</span>
          </div>
        </Card>
        <Card size="small" className="summary-card">
          <div className="kpi-label">估算毛利</div>
          <div className="kpi-value">
            {summary.estimated_gross_margin_cents === null ? "—" : formatMoneyCents(summary.estimated_gross_margin_cents)}
          </div>
          <div className="kpi-label">
            {summary.estimated_gross_margin_cents === null
              ? "部分有销量的 SKU 缺少单位成本，暂不估算"
              : `估算毛利率 ${formatBps(summary.estimated_gross_margin_rate_bps)}`}
          </div>
          <div className="summary-card-footer">
            <Tag color="blue">估算口径</Tag>
            <span className="identity-meta">未含平台费 / 广告 / 物流</span>
          </div>
        </Card>
        <Card size="small" className="summary-card">
          <div className="kpi-label">销量 / 退货</div>
          <div className="kpi-value">{summary.units_sold}<span className="kpi-unit">件</span></div>
          <div className="kpi-label">
            退货 {summary.returned_units} 件 · 退货率 {formatBps(summary.return_rate_bps)}
          </div>
          <div className="summary-card-footer">
            <Tag>窗口内有效订单</Tag>
          </div>
        </Card>
        <Card size="small" className="summary-card">
          <div className="kpi-label">覆盖商品</div>
          <div className="kpi-value">{summary.product_count}<span className="kpi-unit">个 SKU</span></div>
          <div className="kpi-label">其中有销量 {activeSkuCount} 个</div>
          <div className="summary-card-footer">
            <Tag>库存快照 v{data.snapshot_version}</Tag>
            <span className="identity-meta">{data.warehouse_name}</span>
          </div>
        </Card>
      </div>

      <Alert
        type="info"
        showIcon
        message="估算毛利未含平台费/广告/物流，不等同贡献毛利"
        description="销售窗口锚定有效已支付订单的最大 paid_at，库存快照时点单独展示；估算毛利仅用于经营辅助判断，不替代贡献毛利口径。"
      />

      {data.data_gaps.length > 0 && (
        <Alert
          type="warning"
          showIcon
          message="数据缺口"
          description={(
            <ul className="operations-gap-list">
              {data.data_gaps.map((gap) => <li key={gap}>{gap}</li>)}
            </ul>
          )}
        />
      )}

      <Card
        size="small"
        title={`商品经营明细（${data.products.length}）`}
        extra={(
          <Typography.Text type="secondary">
            销售 {fmtWindowRange(data.data_freshness)}
          </Typography.Text>
        )}
      >
        {data.products.length === 0 ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="当前仓库在所选窗口内没有可展示的商品经营记录" />
        ) : (
          <>
            <p className="operations-scroll-hint">左右滑动查看完整列</p>
            <Table<OperationsProductRow>
              size="small"
              rowKey="sku_id"
              pagination={false}
              columns={columns}
              dataSource={data.products}
              scroll={{ x: 996 }}
              className="operations-table"
            />
          </>
        )}
      </Card>

      <Card size="small" title="口径说明">
        <details className="section-disclosure operations-assumptions">
          <summary>
            <span className="section-disclosure-heading">
              <span className="section-disclosure-title">口径、假设与数据归集方式</span>
              <span className="section-disclosure-meta">共 {data.assumptions.length} 条</span>
            </span>
            <span className="section-disclosure-chevron" aria-hidden="true" />
          </summary>
          <div className="section-disclosure-body">
            <ul className="operations-assumption-list">
              {data.assumptions.map((item) => <li key={item}>{item}</li>)}
            </ul>
          </div>
        </details>
      </Card>
    </div>
  );
}

function CandidateDrawer({
  candidate,
  open,
  onClose,
}: {
  candidate: SelectionCandidate | null;
  open: boolean;
  onClose: () => void;
}) {
  const recommendation = selectionRecommendationDisplay(candidate?.recommendation);
  const matchedProduct = candidate?.matched_sku_id ? productDisplay(candidate.matched_sku_id, candidate.title) : null;
  const categoryLabel = matchedProduct && matchedProduct.category !== "其他商品"
    ? matchedProduct.category
    : (productCategoryLabel(candidate?.category) || "—");
  return (
    <Drawer
      open={open}
      onClose={onClose}
      width={640}
      rootClassName="operations-candidate-drawer"
      title={candidate ? `候选依据 · ${candidate.offer_id}` : "候选依据"}
    >
      {candidate && (
        <>
          <div className="drawer-section">
            <Typography.Title level={5} style={{ margin: "0 0 6px" }}>{candidate.title}</Typography.Title>
            <Space size={6} wrap className="mb-12">
              <Tag color={recommendation.color}>{recommendation.label}</Tag>
              <Tag>{candidate.platform_label}</Tag>
              <Tag>{candidate.competitor_name}</Tag>
              {candidate.promo_flag && <Tag color="orange">促销中</Tag>}
            </Space>
            <Descriptions size="small" column={{ xs: 1, sm: 2 }}>
              <Descriptions.Item label="候选 / 仓库">{candidate.offer_id} · {candidate.warehouse_id}</Descriptions.Item>
              <Descriptions.Item label="品类">{categoryLabel}</Descriptions.Item>
              <Descriptions.Item label="匹配 SKU">
                {candidate.matched_sku_id ? <span className="mono">{candidate.matched_sku_id}</span> : "未匹配当前仓库 SKU"}
              </Descriptions.Item>
              <Descriptions.Item label="快照价格">{formatCurrencyCents(candidate.price_cents, candidate.currency)}</Descriptions.Item>
              <Descriptions.Item label="评分 / 评论">
                {candidate.rating ?? "—"} 分 · {candidate.review_count} 条评论
              </Descriptions.Item>
              <Descriptions.Item label="总分 / 估算毛利率">
                {candidate.score_total === null ? "数据不足（不评分）" : `${candidate.score_total} 分`} · {formatBps(candidate.margin_rate_bps)}
              </Descriptions.Item>
            </Descriptions>
          </div>

          <div className="drawer-section">
            <div className="section-label">为什么这样推荐</div>
            <div className="operations-reason-callout">
              <p className="operations-reason-main">{selectionRecommendationReason(candidate)}</p>
              <p className="identity-meta operations-reason-meta">
                维度得分：{selectionDimensionSummary(candidate)}
              </p>
              {candidate.missing_dimensions.length > 0 && (
                <p className="identity-meta operations-reason-meta">
                  缺失维度（{candidate.missing_dimensions.map(selectionDimensionLabel).join("、")}）不补造分数，总分按剩余维度权重归一化。
                </p>
              )}
              <p className="identity-meta operations-reason-meta">
                档位规则：优先考虑 = 综合 ≥ 75 且利润维度 ≥ 60；小范围测试 = 综合 ≥ 60 且利润 ≥ 45；持续观察 = 综合 ≥ 45；毛利率低于 20% 或综合不足时暂不推荐；关键字段缺失记为数据不足。
              </p>
            </div>
          </div>

          <div className="drawer-section">
            <div className="section-label">五维评分与权重使用</div>
            <ul className="operations-dimension-list">
              {SELECTION_DIMENSIONS.map((dimension, index) => {
                const score = candidate.score_breakdown[dimension];
                const weight = candidate.weights_used[dimension];
                return (
                  <li key={dimension} className="operations-dimension-item">
                    <div className="operations-dimension-head">
                      <span className="operations-dimension-name">{selectionDimensionLabel(dimension)}</span>
                      <span className="operations-dimension-score">{score === null || score === undefined ? "未评分" : `${score} 分`}</span>
                      <Tag>{weight === undefined ? "不参与归一化" : `权重 ${weight}%`}</Tag>
                    </div>
                    <div className="identity-meta">
                      {selectionReasonText(candidate.reasons[index] ?? "", candidate.currency) || "—"}
                    </div>
                  </li>
                );
              })}
            </ul>
          </div>

          <div className="drawer-section">
            <div className="section-label">计算依据</div>
            <Descriptions size="small" column={1}>
              <Descriptions.Item label="价格口径">
                {selectionPriceBasisLabel(candidate.basis.price_basis)}
                {candidate.basis.reference_price_cents !== null
                  ? ` · ${formatCurrencyCents(candidate.basis.reference_price_cents, candidate.currency)}`
                  : " · 缺少有效参考价"}
              </Descriptions.Item>
              <Descriptions.Item label="成本口径">
                {selectionCostBasisLabel(candidate.basis.cost_basis)}
                {candidate.basis.cost_cents !== null
                  ? ` · ${formatCurrencyCents(candidate.basis.cost_cents, candidate.currency)}`
                  : " · 缺少成本"}
              </Descriptions.Item>
              <Descriptions.Item label="自有表现">
                {candidate.basis.is_matched
                  ? `近窗口自有销量 ${candidate.basis.own_sales_units} 件 · 退货率 ${formatBps(candidate.basis.return_rate_bps)}`
                  : "未匹配当前仓库 SKU，仅用市场侧字段降级评估"}
              </Descriptions.Item>
              <Descriptions.Item label="供应商评分卡">
                {candidate.basis.supplier_id
                  ? `${candidate.basis.supplier_name ?? candidate.basis.supplier_id}（${candidate.basis.supplier_id}）· 状态 ${supplierScorecardStatusLabel(candidate.basis.supplier_scorecard_status)}`
                  : "无匹配供应商评分卡"}
              </Descriptions.Item>
            </Descriptions>
          </div>

          <div className="drawer-section">
            <div className="section-label">依据缺口（{candidate.data_gaps.length}）</div>
            {candidate.data_gaps.length === 0 ? (
              <Typography.Text type="secondary">无数据缺口，五个维度均有可用数据。</Typography.Text>
            ) : (
              <ul className="operations-gap-list operations-gap-list--boxed">
                {candidate.data_gaps.map((gap) => {
                  const detail = selectionGapDetail(gap);
                  return (
                    <li key={gap}>
                      <span className="operations-gap-label">{selectionGapLabel(gap)}</span>
                      {detail && <span className="identity-meta"> · {detail}</span>}
                    </li>
                  );
                })}
              </ul>
            )}
          </div>

          <div className="drawer-section">
            <div className="section-label">演示来源与引用</div>
            <Descriptions size="small" column={1}>
              <Descriptions.Item label="演示来源"><span className="mono break">{candidate.source_ref}</span></Descriptions.Item>
              <Descriptions.Item label="采集时间">{fmtTime(candidate.collected_at)}</Descriptions.Item>
              <Descriptions.Item label="数据性质">{candidate.data_origin}</Descriptions.Item>
            </Descriptions>
            <Space size={6} wrap className="mt-8">
              {candidate.citations.map((citation) => (
                <Tag key={citation} color="geekblue" className="mono operations-citation-tag">{citation}</Tag>
              ))}
            </Space>
            <Typography.Paragraph type="secondary" className="mt-8" style={{ marginBottom: 0, fontSize: 12 }}>
              来源为仓库内合成演示市场快照（demo://），不是真实平台抓取，不包含真实竞品内部信息；以上只作为评估依据，不触发改价、上架、补货、审批或执行。
            </Typography.Paragraph>
          </div>
        </>
      )}
    </Drawer>
  );
}

function SelectionPanel({
  data,
  onInspect,
  onAgent,
}: {
  data: ProductSelectionPayload;
  onInspect: (offerId: string) => void;
  onAgent: () => void;
}) {
  const snapshot = data.snapshot;
  const missingDimensionCounts = useMemo(() => {
    const counts = new Map<string, number>();
    data.candidates.forEach((candidate) => {
      candidate.missing_dimensions.forEach((dimension) => {
        counts.set(dimension, (counts.get(dimension) ?? 0) + 1);
      });
    });
    return Array.from(counts.entries());
  }, [data.candidates]);
  const gapKindCounts = useMemo(() => {
    const counts = new Map<string, number>();
    data.candidates.forEach((candidate) => {
      const codes = new Set(candidate.data_gaps.map((gap) => gap.split(":")[0].trim()).filter(Boolean));
      codes.forEach((code) => counts.set(code, (counts.get(code) ?? 0) + 1));
    });
    return Array.from(counts.entries());
  }, [data.candidates]);
  const weightOrder = ["demand", "competition", "margin", "supply", "risk"];
  const orderedWeights = [
    ...weightOrder.filter((key) => data.weights[key] !== undefined),
    ...Object.keys(data.weights).filter((key) => !weightOrder.includes(key)),
  ];
  const recommendationCounts = data.summary.recommendation_counts ?? {};

  const columns: ColumnsType<SelectionCandidate> = [
    {
      title: "排名",
      key: "rank",
      width: 48,
      render: (_: unknown, __candidate, index) => <span className="operations-rank">{index + 1}</span>,
    },
    {
      title: "商品 / 竞品",
      key: "offer",
      width: 242,
      render: (_: unknown, candidate) => {
        const product = productDisplay(candidate.matched_sku_id ?? "", candidate.title);
        return (
          <div className="replenishment-product-cell operations-product-cell">
            <span className={`replenishment-product-icon tone-${candidate.matched_sku_id ? product.categoryKey : "other"}`} aria-hidden="true">
              <ProductIcon categoryKey={candidate.matched_sku_id ? product.categoryKey : "other"} />
            </span>
            <div className="replenishment-product-copy">
              <div className="replenishment-product-name">{candidate.title}</div>
              <div className="replenishment-product-meta">
                {candidate.platform_label} · {candidate.competitor_name} · {candidate.matched_sku_id ? product.category : productCategoryLabel(candidate.category)}
              </div>
              <div className="replenishment-product-meta mono">{candidate.offer_id}{candidate.promo_flag ? " · 促销中" : ""}</div>
            </div>
          </div>
        );
      },
    },
    {
      title: "匹配 SKU / 快照价",
      key: "match",
      width: 112,
      render: (_: unknown, candidate) => (
        <div>
          <div>{candidate.matched_sku_id ? <span className="mono">{candidate.matched_sku_id}</span> : "未匹配（新候选）"}</div>
          <div className="identity-meta">{formatCurrencyCents(candidate.price_cents, candidate.currency)}</div>
        </div>
      ),
    },
    {
      title: "推荐档位",
      key: "recommendation",
      width: 88,
      render: (_: unknown, candidate) => {
        const meta = selectionRecommendationDisplay(candidate.recommendation);
        return <Tag color={meta.color}>{meta.label}</Tag>;
      },
    },
    {
      title: "推荐理由摘要",
      key: "reason",
      width: 288,
      render: (_: unknown, candidate) => (
        <div className="operations-selection-reason">
          <div className="operations-selection-reason-main" title={selectionRecommendationReason(candidate)}>
            {selectionReasonSummary(candidate)}
          </div>
          <div className="identity-meta">{selectionDimensionSummary(candidate)}</div>
          {candidate.missing_dimensions.length > 0 && (
            <div className="identity-meta">
              缺失维度（{candidate.missing_dimensions.map(selectionDimensionLabel).join("、")}）按剩余权重归一化
            </div>
          )}
        </div>
      ),
    },
    {
      title: "估算毛利率",
      key: "margin",
      width: 86,
      render: (_: unknown, candidate) => formatBps(candidate.margin_rate_bps),
    },
    {
      title: "总分",
      key: "score",
      width: 58,
      render: (_: unknown, candidate) => (
        candidate.score_total === null ? <span className="muted">不评分</span> : <span className="operations-score">{candidate.score_total}</span>
      ),
    },
    {
      title: "缺失维度",
      key: "missing",
      width: 112,
      render: (_: unknown, candidate) => (
        candidate.missing_dimensions.length === 0
          ? <span className="muted">维度完整</span>
          : <Space size={4} wrap>{candidate.missing_dimensions.map((dimension) => (
            <Tag key={dimension} color="gold">{selectionDimensionLabel(dimension)}</Tag>
          ))}</Space>
      ),
    },
    {
      title: "操作",
      key: "action",
      width: 82,
      render: (_: unknown, candidate) => (
        <Button
          type="link"
          size="small"
          aria-label={`查看 ${candidate.offer_id} 依据`}
          onClick={() => onInspect(candidate.offer_id)}
        >
          查看依据
        </Button>
      ),
    },
  ];

  return (
    <div className="stack">
      <Alert
        type="warning"
        showIcon
        className="operations-demo-alert"
        message={`演示市场快照 · 非真实抓取 · 截至 ${fmtTime(snapshot.as_of)}`}
        description={(
          <span>
            快照 <span className="mono">{snapshot.snapshot_id}</span> · 采集于 {fmtTime(snapshot.collected_at)} ·
            来源：{snapshotSourceTypeLabel(snapshot.source_type)} · {snapshot.source_note}
          </span>
        )}
      />

      <Card size="small" title="选品方法与缺口汇总">
        <div className="operations-selection-toolbar">
          <div className="operations-selection-meta">
            <Tag color="geekblue">{data.policy_version}</Tag>
            <Tag>候选 {data.summary.candidate_count} 条</Tag>
            <span>{selectionRecommendationSummary(recommendationCounts)}</span>
          </div>
          <Button type="primary" icon={<MessageOutlined />} onClick={onAgent}>
            用 Agent 解读
          </Button>
        </div>
        <p className="operations-weights">
          固定权重：{orderedWeights.map((key) => `${selectionDimensionLabel(key)} ${data.weights[key]}%`).join(" · ")}
          <span className="identity-meta"> · 窗口近 {data.window_days} 天 · 不作销量、利润或竞争结果保证</span>
        </p>
        <p className="operations-weights">
          档位规则：优先考虑 = 综合 ≥ 75 且利润维度 ≥ 60；小范围测试 = 综合 ≥ 60 且利润 ≥ 45；持续观察 = 综合 ≥ 45；毛利率低于 20% 或综合不足时暂不推荐；关键字段缺失记为「数据不足」。
        </p>
        <div className="operations-gap-summary" role="status">
          <div className="operations-gap-title">缺口汇总</div>
          <Space size={6} wrap>
            {data.summary.low_data_count > 0
              ? <Tag color="gold">低数据候选 {data.summary.low_data_count} 条</Tag>
              : <Tag color="green">候选维度完整</Tag>}
            {missingDimensionCounts.map(([dimension, count]) => (
              <Tag key={dimension} color="gold">{selectionDimensionLabel(dimension)}缺失 {count} 条</Tag>
            ))}
            {gapKindCounts.map(([code, count]) => (
              <Tag key={code}>{selectionGapLabel(code)} {count} 条</Tag>
            ))}
          </Space>
          <p className="identity-meta">
            缺失维度不补造分数，按剩余可用维度权重归一化；参考价或成本缺失导致总分留空时标记「数据不足」。
            本页只输出评估建议，不修改商品、不定价、不上架、不下架、不补货、不审批、不执行。
          </p>
        </div>
        <details className="section-disclosure operations-assumptions">
          <summary>
            <span className="section-disclosure-heading">
              <span className="section-disclosure-title">选品口径与局限</span>
              <span className="section-disclosure-meta">共 {data.assumptions.length} 条</span>
            </span>
            <span className="section-disclosure-chevron" aria-hidden="true" />
          </summary>
          <div className="section-disclosure-body">
            <ul className="operations-assumption-list">
              {data.assumptions.map((item) => <li key={item}>{item}</li>)}
            </ul>
          </div>
        </details>
      </Card>

      <Card size="small" title={`候选商品（${data.candidates.length}）`}>
        {data.candidates.length === 0 ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="当前仓库暂无演示市场候选" />
        ) : (
          <>
            <p className="operations-scroll-hint">左右滑动查看完整列 · 点按「查看依据」查看档位规则与评分拆解</p>
            <Table<SelectionCandidate>
              size="small"
              rowKey="offer_id"
              pagination={false}
              columns={columns}
              dataSource={data.candidates}
              scroll={{ x: 1116 }}
              className="operations-table"
            />
          </>
        )}
      </Card>
    </div>
  );
}

export default function OperationsPage() {
  const identity = loadIdentity()!;
  const [warehouse, setWarehouse] = useState(identity.warehouse_id ?? "WH-US-01");
  const [windowDays, setWindowDays] = useState(30);
  const [tab, setTab] = useState<OperationsTab>("overview");
  const [selectedOfferId, setSelectedOfferId] = useState<string | null>(null);
  const [agentScene, setAgentScene] = useState<AgentInterpretScene | null>(null);

  const overview = useQuery({
    queryKey: ["operations-overview", ...identityScope(identity), warehouse, windowDays],
    queryFn: () => api.operationsOverview(warehouse, windowDays),
    retry: false,
  });
  const selection = useQuery({
    queryKey: ["operations-selection", ...identityScope(identity), warehouse, windowDays],
    queryFn: () => api.selectionCandidates(warehouse, windowDays),
    retry: false,
  });
  const competitor = useQuery({
    queryKey: ["operations-competitor-diff", ...identityScope(identity), warehouse, windowDays],
    queryFn: () => api.competitorDiff(warehouse, windowDays),
    retry: false,
  });

  const loading = overview.isFetching || selection.isFetching || competitor.isFetching;
  const freshness = overview.data?.data_freshness ?? selection.data?.data_freshness;
  const selectedCandidate = selectedOfferId
    ? selection.data?.candidates.find((candidate) => candidate.offer_id === selectedOfferId) ?? null
    : null;

  const changeWarehouse = (value: string) => {
    setSelectedOfferId(null);
    setWarehouse(value);
  };
  const changeWindow = (value: number) => {
    setSelectedOfferId(null);
    setWindowDays(value);
  };
  const refreshAll = () => {
    void overview.refetch();
    void selection.refetch();
    void competitor.refetch();
  };
  const openAgent = () => {
    setAgentScene("PRODUCT_SELECTION");
  };
  const openCompetitorAgent = () => {
    setAgentScene("COMPETITOR_DIFF");
  };

  const overviewContent = overview.isLoading ? (
    <Card loading />
  ) : overview.isError ? (
    <Alert
      type="error"
      showIcon
      message="经营概览加载失败"
      description={formatError(overview.error)}
      action={<Button size="small" onClick={() => overview.refetch()}>重试</Button>}
    />
  ) : overview.data ? (
    <OverviewPanel data={overview.data} />
  ) : null;

  const selectionContent = selection.isLoading ? (
    <Card loading />
  ) : selection.isError ? (
    <Alert
      type="error"
      showIcon
      message="选品评估加载失败"
      description={formatError(selection.error)}
      action={<Button size="small" onClick={() => selection.refetch()}>重试</Button>}
    />
  ) : selection.data ? (
    <SelectionPanel data={selection.data} onInspect={setSelectedOfferId} onAgent={openAgent} />
  ) : null;

  const competitorContent = competitor.isLoading ? (
    <Card loading />
  ) : competitor.isError ? (
    <Alert
      type="error"
      showIcon
      message="竞品差异加载失败"
      description={formatError(competitor.error)}
      action={<Button size="small" onClick={() => competitor.refetch()}>重试</Button>}
    />
  ) : competitor.data ? (
    <CompetitorDiffPanel
      key={`${warehouse}-${windowDays}`}
      data={competitor.data}
      onAgent={openCompetitorAgent}
    />
  ) : null;

  return (
    <div className="operations-page">
      <div className="page-header operations-page-header">
        <div>
          <h1 className="page-title">经营视图</h1>
          <div className="page-subtitle">
            用统一口径查看销售与估算毛利，并在演示市场快照上评估选品候选与竞品差异；只读视图，不修改商品、不自动改价或触发审批执行。
          </div>
        </div>
        <Space wrap>
          {identity.warehouse_id ? (
            <Tag color="cyan">{identity.warehouse_id}</Tag>
          ) : (
            <Select
              aria-label="选择仓库"
              value={warehouse}
              onChange={changeWarehouse}
              style={{ width: 140 }}
              options={[
                { value: "WH-US-01", label: "WH-US-01" },
                { value: "WH-DE-01", label: "WH-DE-01" },
              ]}
            />
          )}
          <Select
            aria-label="选择时间窗"
            value={windowDays}
            onChange={changeWindow}
            style={{ width: 130 }}
            options={WINDOW_OPTIONS}
          />
          <Button icon={<ReloadOutlined />} onClick={refreshAll} loading={loading}>刷新</Button>
        </Space>
      </div>

      {freshness && <FreshnessStrip freshness={freshness} windowDays={windowDays} />}

      <Tabs
        activeKey={tab}
        onChange={(key) => {
          setSelectedOfferId(null);
          setTab(key as OperationsTab);
        }}
        items={[
          { key: "overview", label: "经营概览", children: overviewContent },
          { key: "selection", label: "选品评估", children: selectionContent },
          { key: "competitor", label: "竞品差异", children: competitorContent },
        ]}
      />

      <CandidateDrawer
        candidate={tab === "selection" ? selectedCandidate : null}
        open={tab === "selection" && Boolean(selectedCandidate)}
        onClose={() => setSelectedOfferId(null)}
      />
      <AgentInterpretationDrawer
        open={agentScene !== null}
        scene={agentScene ?? "PRODUCT_SELECTION"}
        warehouseId={warehouse}
        onClose={() => setAgentScene(null)}
      />
    </div>
  );
}
