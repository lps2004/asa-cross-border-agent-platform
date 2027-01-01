import { useMemo, useState } from "react";
import { Alert, Button, Card, Descriptions, Drawer, Empty, Space, Table, Tag, Typography } from "antd";
import type { ColumnsType } from "antd/es/table";
import { MessageOutlined } from "@ant-design/icons";
import { fmtTime } from "../api/client";
import type {
  CompetitorDiffPayload,
  CompetitorDiffRow,
  CompetitorManualQueueItem,
  CompetitorOffer,
  CompetitorSuggestion,
} from "../api/types";
import {
  competitorCoreDiff,
  competitorGapLabel,
  competitorMatchReasonLines,
  competitorMatchStatusDisplay,
  competitorMatchSummary,
  competitorPositioningDisplay,
  competitorPriorityDisplay,
  competitorPrioritySummary,
  competitorSuggestionLabel,
  competitorSuggestionSummary,
  formatBps,
  formatCurrencyCents,
  productCategoryLabel,
  productDisplay,
  signedBpsText,
  snapshotSourceTypeLabel,
} from "../presentation";
import ProductIcon from "./ProductIcon";

const POSITIONING_ORDER = ["PREMIUM", "PARITY", "VALUE", "UNKNOWN"];

function SuggestionTags({ suggestions }: { suggestions: CompetitorSuggestion[] }) {
  if (suggestions.length === 0) return <span className="muted">暂无建议</span>;
  const top = suggestions.slice(0, 2);
  return (
    <div className="competitor-suggestion-tags">
      <Space size={4} wrap>
        {top.map((item) => {
          const priority = competitorPriorityDisplay(item.priority);
          return (
            <Tag key={item.code} color={priority.color}>
              {competitorSuggestionLabel(item.code)}
            </Tag>
          );
        })}
      </Space>
      {suggestions.length > top.length && (
        <div className="identity-meta">另有 {suggestions.length - top.length} 条建议</div>
      )}
    </div>
  );
}

function OfferBlock({ offer, threshold, currency = "USD" }: { offer: CompetitorOffer; threshold: number; currency?: string }) {
  const matchStatus = offer.match_status ? competitorMatchStatusDisplay(offer.match_status) : null;
  return (
    <li className="competitor-offer-card">
      <div className="competitor-offer-head">
        <span className="competitor-offer-title">{offer.title}</span>
        <Space size={4} wrap>
          {matchStatus && <Tag color={matchStatus.color}>{matchStatus.label}</Tag>}
          <Tag>{offer.platform_label}</Tag>
          <Tag>{offer.competitor_name}</Tag>
          {offer.promo_flag && <Tag color="orange">促销中</Tag>}
        </Space>
      </div>
      <div className="competitor-offer-meta">
        <span className="mono">{offer.offer_id}</span> · 快照价 {formatCurrencyCents(offer.price_cents, offer.currency || currency)}
        {" · "}评分 {offer.rating ?? "—"} / 评论 {offer.review_count} 条
        {" · "}匹配置信度 {Number(offer.match_confidence).toFixed(2)}（阈值 {threshold.toFixed(2)}）
      </div>
      {offer.selling_points.length > 0 && (
        <div className="competitor-offer-points">
          <span className="identity-meta">卖点：</span>
          <Space size={4} wrap>
            {offer.selling_points.map((point) => <Tag key={point}>{point}</Tag>)}
          </Space>
        </div>
      )}
      <div className="identity-meta">
        演示来源 <span className="mono break">{offer.source_ref}</span>
        {offer.collected_at ? ` · 采集于 ${fmtTime(offer.collected_at)}` : ""}
      </div>
    </li>
  );
}

function CompetitorDiffDrawer({
  data,
  row,
  open,
  onClose,
}: {
  data: CompetitorDiffPayload;
  row: CompetitorDiffRow | null;
  open: boolean;
  onClose: () => void;
}) {
  const currency = data.snapshot.currency || "USD";
  const threshold = data.match_confidence_threshold;
  if (!row) {
    return <Drawer open={open} onClose={onClose} width={680} title="竞品差异依据" />;
  }
  const product = productDisplay(row.sku_id, row.product_title);
  const categoryLabel = product.category !== "其他商品"
    ? product.category
    : (productCategoryLabel(row.category) || product.category);
  const positioning = competitorPositioningDisplay(row.positioning);
  const price = row.price_comparison;
  const review = row.review_comparison;
  const selling = row.selling_point_comparison;
  const core = competitorCoreDiff(row, currency);
  const matchLines = competitorMatchReasonLines(row, threshold);
  const rating = review.average_rating_x100 === null ? "—" : (review.average_rating_x100 / 100).toFixed(2);

  return (
    <Drawer
      open={open}
      onClose={onClose}
      width={680}
      rootClassName="operations-competitor-drawer"
      title={`竞品差异 · ${row.sku_id}`}
    >
      <div className="drawer-section">
        <Typography.Title level={5} style={{ margin: "0 0 6px" }}>{product.name}</Typography.Title>
        <Space size={6} wrap className="mb-12">
          <Tag color={positioning.color}>{positioning.label}</Tag>
          <Tag>{categoryLabel}</Tag>
          <Tag>已确认竞品 {row.confirmed_offer_count} 条</Tag>
          {row.pending_offer_count > 0 && <Tag color="orange">待确认匹配 {row.pending_offer_count} 条</Tag>}
        </Space>
        <div className="operations-reason-callout">
          <div className="section-label">一句话竞品差异结论</div>
          <p className="operations-reason-main">{core.sentence}</p>
        </div>
        <div className="competitor-match-basis">
          <div className="section-label">为什么算竞品</div>
          <ul className="operations-gap-list">
            {matchLines.map((line) => <li key={line}>{line}</li>)}
          </ul>
        </div>
        <Descriptions size="small" column={{ xs: 1, sm: 2 }} className="mt-8">
          <Descriptions.Item label="SKU / 规格">{row.sku_id} · {product.spec}</Descriptions.Item>
          <Descriptions.Item label="我方参考价">
            {formatCurrencyCents(row.own_reference_price_cents, currency)}
            <span className="identity-meta">（{row.own_reference_price_basis === "OWN_WINDOW_NET_AVG" ? "近窗口净货款均价" : "缺少窗口内自有销量"}）</span>
          </Descriptions.Item>
          <Descriptions.Item label="估算毛利率">{formatBps(row.own_margin_rate_bps)}</Descriptions.Item>
          <Descriptions.Item label="单位成本">{formatCurrencyCents(row.own_unit_cost_cents, currency)}</Descriptions.Item>
        </Descriptions>
        {row.data_gaps.length > 0 && (
          <div className="competitor-gap-box">
            <div className="section-label">数据缺口（{row.data_gaps.length}）</div>
            <ul className="operations-gap-list">
              {row.data_gaps.map((gap) => {
                const label = competitorGapLabel(gap);
                const detail = gap.includes(":") ? gap.slice(gap.indexOf(":") + 1).trim() : "";
                return <li key={gap}>{detail ? `${label}：${detail}` : label}</li>;
              })}
            </ul>
          </div>
        )}
      </div>

      <div className="drawer-section">
        <div className="section-label">价格差异（仅已确认匹配）</div>
        {price.status === "NO_CONFIRMED_OFFER" ? (
          <Typography.Text type="secondary">暂无可确认的竞品价格，待较低置信度匹配经人工确认后再比较。</Typography.Text>
        ) : (
          <Descriptions size="small" column={{ xs: 1, sm: 2 }}>
            <Descriptions.Item label="竞品最低价">
              {formatCurrencyCents(price.lowest_price_cents, currency)}
              {price.lowest_price_offer_id ? ` · ${price.lowest_price_offer_id}` : ""}
            </Descriptions.Item>
            <Descriptions.Item label="竞品中位价">{formatCurrencyCents(price.median_price_cents, currency)}</Descriptions.Item>
            <Descriptions.Item label="竞品最高价">{formatCurrencyCents(price.highest_price_cents, currency)}</Descriptions.Item>
            <Descriptions.Item label="促销 offer">{price.promo_offer_count} 条</Descriptions.Item>
            <Descriptions.Item label="我方相对最低价">{signedBpsText(price.own_vs_lowest_bps)}</Descriptions.Item>
            <Descriptions.Item label="我方相对中位价">{signedBpsText(price.own_vs_median_bps)}</Descriptions.Item>
          </Descriptions>
        )}
      </div>

      <div className="drawer-section">
        <div className="section-label">评论差异（仅已确认匹配）</div>
        {review.status === "NO_CONFIRMED_OFFER" ? (
          <Typography.Text type="secondary">暂无已确认竞品评论数据。</Typography.Text>
        ) : (
          <>
            <Descriptions size="small" column={{ xs: 1, sm: 2 }}>
              <Descriptions.Item label="竞品平均评分">{rating}</Descriptions.Item>
              <Descriptions.Item label="竞品最高评分">
                {review.max_rating ?? "—"} · {review.max_rating_offer_id ?? "—"}
              </Descriptions.Item>
              <Descriptions.Item label="单条最多评论">
                {review.max_review_count ?? "—"} 条 · {review.max_review_offer_id ?? "—"}
              </Descriptions.Item>
              <Descriptions.Item label="评论总数">{review.total_review_count ?? "—"} 条</Descriptions.Item>
            </Descriptions>
            <Typography.Paragraph type="secondary" style={{ margin: "8px 0 0", fontSize: 12 }}>
              {review.own_rating_available
                ? "已提供我方同口径评分数据，请结合上方竞品基线人工核对。"
                : "我方暂无同口径评分与评论数据，不判断我方口碑优劣。"}
            </Typography.Paragraph>
          </>
        )}
      </div>

      <div className="drawer-section">
        <div className="section-label">卖点差异（字符串精确匹配）</div>
        {selling.status === "NO_CONFIRMED_OFFER" ? (
          <Typography.Text type="secondary">暂无已确认竞品卖点，待人工确认匹配后再比较。</Typography.Text>
        ) : (
          <div className="competitor-point-groups">
            <div>
              <div className="identity-meta">我方卖点档案（{selling.own_selling_points.length}）</div>
              <Space size={4} wrap>
                {selling.own_selling_points.length > 0
                  ? selling.own_selling_points.map((point) => <Tag key={point}>{point}</Tag>)
                  : <span className="muted">缺少自有卖点档案</span>}
              </Space>
            </div>
            <div>
              <div className="identity-meta">共有卖点（{selling.common_points.length}）</div>
              <Space size={4} wrap>
                {selling.common_points.length > 0
                  ? selling.common_points.map((point) => <Tag key={point} color="blue">{point}</Tag>)
                  : <span className="muted">—</span>}
              </Space>
            </div>
            <div>
              <div className="identity-meta">我方独有（{selling.unique_to_own.length}）</div>
              <Space size={4} wrap>
                {selling.unique_to_own.length > 0
                  ? selling.unique_to_own.map((point) => <Tag key={point} color="green">{point}</Tag>)
                  : <span className="muted">—</span>}
              </Space>
            </div>
            <div>
              <div className="identity-meta">竞品侧重且我方未覆盖（{selling.competitor_exclusive_points.length}）</div>
              <Space size={4} wrap>
                {selling.competitor_exclusive_points.length > 0
                  ? selling.competitor_exclusive_points.map((item) => (
                    <Tag key={item.point} color="gold">
                      {item.point} · {item.offer_count} 条 / {formatBps(item.share_bps)}
                    </Tag>
                  ))
                  : <span className="muted">—</span>}
              </Space>
            </div>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              卖点仅按字符串精确匹配，不做语义近义推断；使用前需人工确认。
            </Typography.Text>
          </div>
        )}
      </div>

      <div className="drawer-section">
        <div className="section-label">已确认竞品 offer（{row.confirmed_offers.length}）</div>
        {row.confirmed_offers.length === 0 ? (
          <Typography.Text type="secondary">无已确认匹配的竞品 offer。</Typography.Text>
        ) : (
          <ul className="competitor-offer-list">
            {row.confirmed_offers.map((offer) => (
              <OfferBlock key={offer.offer_id} offer={offer} threshold={threshold} currency={currency} />
            ))}
          </ul>
        )}
      </div>

      {row.pending_match_offers.length > 0 && (
        <div className="drawer-section">
          <div className="section-label">待人工确认匹配（{row.pending_match_offers.length}）</div>
          <Typography.Paragraph type="secondary" style={{ margin: "0 0 8px", fontSize: 12 }}>
            置信度低于阈值 {threshold.toFixed(2)}，已暂缓计入价格、评论与卖点结论。
          </Typography.Paragraph>
          <ul className="competitor-offer-list">
            {row.pending_match_offers.map((offer) => (
              <OfferBlock key={offer.offer_id} offer={offer} threshold={threshold} currency={currency} />
            ))}
          </ul>
        </div>
      )}

      <div className="drawer-section">
        <div className="section-label">调整建议（{row.suggestions.length} · 全部需人工确认）</div>
        {row.suggestions.length === 0 ? (
          <Typography.Text type="secondary">当前没有触发调整建议。</Typography.Text>
        ) : (
          <ul className="competitor-suggestion-list">
            {row.suggestions.map((item) => {
              const priority = competitorPriorityDisplay(item.priority);
              return (
                <li key={item.code} className="competitor-suggestion-item">
                  <div className="competitor-suggestion-head">
                    <Tag color={priority.color}>{priority.label}</Tag>
                    <span className="competitor-suggestion-title">{item.title}</span>
                  </div>
                  <div className="identity-meta">
                    {competitorSuggestionLabel(item.code)} · <span className="mono">{item.code}</span>
                  </div>
                  <p className="competitor-suggestion-detail">{item.detail}</p>
                  <Space size={4} wrap>
                    <Tag color="gold">需人工确认</Tag>
                    {(item.related_offer_ids ?? []).map((offerId) => <Tag key={offerId} className="mono">{offerId}</Tag>)}
                  </Space>
                  {item.evidence_citations.length > 0 && (
                    <details className="competitor-evidence">
                      <summary>证据引用（{item.evidence_citations.length}）</summary>
                      <Space size={4} wrap className="mt-8">
                        {item.evidence_citations.map((citation) => (
                          <Tag key={citation} color="geekblue" className="mono operations-citation-tag">{citation}</Tag>
                        ))}
                      </Space>
                    </details>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </div>

      <div className="drawer-section">
        <div className="section-label">演示来源与引用</div>
        <Descriptions size="small" column={1}>
          <Descriptions.Item label="市场快照">
            <span className="mono">{data.snapshot.snapshot_id}</span> · 截至 {fmtTime(data.snapshot.as_of)}
          </Descriptions.Item>
          <Descriptions.Item label="自有卖点档案">
            <span className="mono">{data.snapshot.own_profile_snapshot_id}</span> · 截至 {fmtTime(data.snapshot.own_profile_as_of)}
          </Descriptions.Item>
        </Descriptions>
        <Space size={6} wrap className="mt-8">
          {data.snapshot.own_profile_source_note && (
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>{data.snapshot.own_profile_source_note}</Typography.Text>
          )}
        </Space>
        <Typography.Paragraph type="secondary" className="mt-8" style={{ marginBottom: 0, fontSize: 12 }}>
          来源为仓库内合成演示市场快照与合成自有卖点档案（demo://），不是真实平台抓取，不包含真实竞品内部信息；全部建议只作参考，不自动改价、上架、下架、补货、审批或执行。
        </Typography.Paragraph>
      </div>
    </Drawer>
  );
}

export default function CompetitorDiffPanel({
  data,
  onAgent,
}: {
  data: CompetitorDiffPayload;
  onAgent: () => void;
}) {
  const [selectedSkuId, setSelectedSkuId] = useState<string | null>(null);
  const summary = data.summary;
  const snapshot = data.snapshot;
  const selectedRow = useMemo(
    () => (selectedSkuId ? data.rows.find((row) => row.sku_id === selectedSkuId) ?? null : null),
    [data.rows, selectedSkuId],
  );

  const queueColumns: ColumnsType<CompetitorManualQueueItem> = [
    {
      title: "竞品 offer",
      key: "offer",
      width: 250,
      render: (_: unknown, item) => (
        <div>
          <div className="replenishment-sku-title">{item.title}</div>
          <div className="identity-meta">{item.platform_label} · {item.competitor_name}</div>
          <div className="identity-meta mono">{item.offer_id}</div>
        </div>
      ),
    },
    {
      title: "建议匹配 SKU",
      key: "sku",
      width: 116,
      render: (_: unknown, item) => <span className="mono">{item.matched_sku_id}</span>,
    },
    {
      title: "置信度 / 阈值",
      key: "confidence",
      width: 120,
      render: (_: unknown, item) => (
        <div>
          <Tag color="orange">{Number(item.match_confidence).toFixed(2)}</Tag>
          <div className="identity-meta">阈值 {Number(item.threshold).toFixed(2)}</div>
        </div>
      ),
    },
    {
      title: "快照价",
      key: "price",
      width: 96,
      render: (_: unknown, item) => formatCurrencyCents(item.price_cents, item.currency),
    },
    {
      title: "暂缓原因",
      key: "reason",
      width: 220,
      render: (_: unknown, item) => <span className="identity-meta">{item.reason}</span>,
    },
  ];

  const unmatchedColumns: ColumnsType<CompetitorOffer> = [
    {
      title: "未匹配 offer",
      key: "offer",
      width: 250,
      render: (_: unknown, offer) => (
        <div>
          <div className="replenishment-sku-title">{offer.title}</div>
          <div className="identity-meta">{offer.platform_label} · {offer.competitor_name}</div>
          <div className="identity-meta mono">{offer.offer_id}</div>
        </div>
      ),
    },
    {
      title: "快照价",
      key: "price",
      width: 96,
      render: (_: unknown, offer) => formatCurrencyCents(offer.price_cents, offer.currency || snapshot.currency),
    },
    {
      title: "评分 / 评论",
      key: "review",
      width: 116,
      render: (_: unknown, offer) => `${offer.rating ?? "—"} 分 · ${offer.review_count} 条`,
    },
    {
      title: "卖点",
      key: "points",
      width: 260,
      render: (_: unknown, offer) => (
        <Space size={4} wrap>
          {offer.selling_points.map((point) => <Tag key={point}>{point}</Tag>)}
        </Space>
      ),
    },
    {
      title: "观察原因",
      key: "reason",
      width: 150,
      render: (_: unknown, offer) => (
        <span className="identity-meta">
          {offer.reason === "SKU_NOT_IN_WAREHOUSE" ? "匹配 SKU 不在当前仓库" : "无匹配 SKU"}
        </span>
      ),
    },
  ];

  const rowColumns: ColumnsType<CompetitorDiffRow> = [
    {
      title: "商品 / SKU",
      key: "product",
      width: 184,
      render: (_: unknown, row) => {
        const product = productDisplay(row.sku_id, row.product_title);
        const categoryLabel = product.category !== "其他商品"
          ? product.category
          : (productCategoryLabel(row.category) || product.category);
        return (
          <div className="replenishment-product-cell operations-product-cell">
            <span className={`replenishment-product-icon tone-${product.categoryKey}`} aria-hidden="true">
              <ProductIcon categoryKey={product.categoryKey} />
            </span>
            <div className="replenishment-product-copy">
              <div className="replenishment-product-name">{product.name}</div>
              <div className="replenishment-product-meta">{row.sku_id} · {categoryLabel} · {product.spec}</div>
            </div>
          </div>
        );
      },
    },
    {
      title: "竞品判定",
      key: "match",
      width: 184,
      render: (_: unknown, row) => {
        const meta = competitorPositioningDisplay(row.positioning);
        const match = competitorMatchSummary(row, data.match_confidence_threshold);
        return (
          <div>
            <Tag color={meta.color}>{meta.label}</Tag>
            <div className="operations-match-headline">{match.headline}</div>
            <div className="identity-meta">{match.detail}</div>
            {row.data_gaps.length > 0 && (
              <div className="identity-meta">数据缺口 {row.data_gaps.length} 项</div>
            )}
          </div>
        );
      },
    },
    {
      title: "我方参考价 / 估算毛利",
      key: "own",
      width: 116,
      render: (_: unknown, row) => (
        <div>
          <div className="operations-money">{formatCurrencyCents(row.own_reference_price_cents, snapshot.currency)}</div>
          <div className="identity-meta">估算毛利率 {formatBps(row.own_margin_rate_bps)}</div>
        </div>
      ),
    },
    {
      title: "竞品价格带（已确认）",
      key: "range",
      width: 148,
      render: (_: unknown, row) => {
        const price = row.price_comparison;
        if (price.status === "NO_CONFIRMED_OFFER" || price.lowest_price_cents === null) {
          return <span className="muted">无已确认竞品</span>;
        }
        return (
          <div>
            <div>{formatCurrencyCents(price.lowest_price_cents, snapshot.currency)} ~ {formatCurrencyCents(price.highest_price_cents, snapshot.currency)}</div>
            <div className="identity-meta">中位价 {formatCurrencyCents(price.median_price_cents, snapshot.currency)}</div>
          </div>
        );
      },
    },
    {
      title: "核心差异",
      key: "core",
      width: 230,
      render: (_: unknown, row) => {
        const core = competitorCoreDiff(row, snapshot.currency);
        return (
          <div className="competitor-core-diff">
            <div className="competitor-core-diff-line"><span className="identity-meta">价格</span>{core.price}</div>
            <div className="competitor-core-diff-line"><span className="identity-meta">口碑</span>{core.review}</div>
            <div className="competitor-core-diff-line"><span className="identity-meta">卖点</span>{core.sellingPoint}</div>
          </div>
        );
      },
    },
    {
      title: "调整建议",
      key: "suggestions",
      width: 164,
      render: (_: unknown, row) => <SuggestionTags suggestions={row.suggestions} />,
    },
    {
      title: "操作",
      key: "action",
      width: 80,
      render: (_: unknown, row) => (
        <Button
          type="link"
          size="small"
          aria-label={`查看 ${row.sku_id} 竞品差异依据`}
          onClick={() => setSelectedSkuId(row.sku_id)}
        >
          查看差异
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
            市场快照 <span className="mono">{snapshot.snapshot_id}</span> · 自有卖点档案 <span className="mono">{snapshot.own_profile_snapshot_id}</span>（截至 {fmtTime(snapshot.own_profile_as_of)}）·
            来源：{snapshotSourceTypeLabel(snapshot.source_type)}（演示）· {snapshot.source_note}
          </span>
        )}
      />

      <div className="kpi-grid operations-summary-grid">
        <Card size="small" className="summary-card">
          <div className="kpi-label">参与对比 SKU</div>
          <div className="kpi-value">{summary.sku_count}<span className="kpi-unit">个</span></div>
          <div className="kpi-label">其中存在数据缺口 {summary.data_gap_sku_count} 个</div>
        </Card>
        <Card size="small" className="summary-card">
          <div className="kpi-label">已确认竞品 offer</div>
          <div className="kpi-value">{summary.confirmed_offer_count}<span className="kpi-unit">条</span></div>
          <div className="kpi-label">高置信度匹配，计入差异对比</div>
        </Card>
        <Card size="small" className="summary-card">
          <div className="kpi-label">待人工确认匹配</div>
          <div className="kpi-value">{summary.pending_match_offer_count}<span className="kpi-unit">条</span></div>
          <div className="kpi-label">未匹配新品观察 {summary.unmatched_offer_count} 条</div>
        </Card>
        <Card size="small" className="summary-card">
          <div className="kpi-label">调整建议</div>
          <div className="kpi-value">{summary.suggestion_count}<span className="kpi-unit">条</span></div>
          <div className="kpi-label">高优先级 {summary.high_priority_suggestion_count} 条 · 全部需人工确认</div>
        </Card>
      </div>

      <Card size="small" title="对比方法与建议汇总">
        <div className="operations-selection-toolbar">
          <div className="operations-selection-meta">
            <Tag color="geekblue">{data.policy_version}</Tag>
            <Tag>置信度阈值 {data.match_confidence_threshold.toFixed(2)}</Tag>
            <Tag>窗口近 {data.window_days} 天</Tag>
          </div>
          <Button type="primary" icon={<MessageOutlined />} onClick={onAgent}>
            用 Agent 解读
          </Button>
        </div>
        <div className="operations-weights competitor-positioning-tags">
          <span className="identity-meta">价格定位：</span>
          <Space size={4} wrap>
            {POSITIONING_ORDER.map((key) => {
              const meta = competitorPositioningDisplay(key);
              return (
                <Tag key={key} color={meta.color}>
                  {meta.label} {Number(summary.positioning_counts[key] ?? 0)}
                </Tag>
              );
            })}
          </Space>
        </div>
        <p className="operations-weights">
          {competitorPrioritySummary(summary.priority_counts)} · {competitorSuggestionSummary(summary.suggestion_counts)}
        </p>
        <div className="operations-gap-summary" role="status">
          <div className="operations-gap-title">人工确认与数据边界</div>
          <Space size={6} wrap>
            <Tag color="orange">待人工确认匹配 {summary.pending_match_offer_count} 条</Tag>
            <Tag>未匹配新品观察 {summary.unmatched_offer_count} 条</Tag>
            <Tag color="gold">数据缺口 SKU {summary.data_gap_sku_count} 个</Tag>
          </Space>
          <p className="identity-meta">
            仅将匹配置信度 ≥ {data.match_confidence_threshold.toFixed(2)} 的已确认 offer 计入价格、评论与卖点差异；低于阈值的进入待人工确认队列，不参与结论。
            所有建议只读且需要人工确认，本页不自动改价、上架、下架、补货、审批或执行，也不写入人工确认结果。
          </p>
        </div>
        <details className="section-disclosure operations-assumptions">
          <summary>
            <span className="section-disclosure-heading">
              <span className="section-disclosure-title">竞品对比口径与局限</span>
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

      {data.manual_confirmation_queue.length > 0 && (
        <Card size="small" title={`待人工确认匹配（${data.manual_confirmation_queue.length}）`}>
          <Typography.Paragraph type="secondary" style={{ marginTop: 0, fontSize: 12 }}>
            以下 offer 的匹配置信度低于阈值，已暂缓计入任何价格、评论或卖点结论；请人工确认是否为同款。
          </Typography.Paragraph>
          <div className="operations-scroll-hint">左右滑动查看完整表格</div>
          <Table<CompetitorManualQueueItem>
            size="small"
            rowKey="offer_id"
            pagination={false}
            columns={queueColumns}
            dataSource={data.manual_confirmation_queue}
            scroll={{ x: 802 }}
            className="operations-table"
          />
        </Card>
      )}

      {data.unmatched_offers.length > 0 && (
        <Card size="small" title={`未匹配新品观察（${data.unmatched_offers.length}）`}>
          <Typography.Paragraph type="secondary" style={{ marginTop: 0, fontSize: 12 }}>
            以下 offer 未匹配到当前仓库 SKU，仅作为新品观察，不参与任何差异结论。
          </Typography.Paragraph>
          <div className="operations-scroll-hint">左右滑动查看完整表格</div>
          <Table<CompetitorOffer>
            size="small"
            rowKey="offer_id"
            pagination={false}
            columns={unmatchedColumns}
            dataSource={data.unmatched_offers}
            scroll={{ x: 872 }}
            className="operations-table"
          />
        </Card>
      )}

      <Card size="small" title={`SKU 竞品差异对比（${data.rows.length}）`}>
        {data.rows.length === 0 ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="当前仓库在演示市场快照中暂无竞品差异记录" />
        ) : (
          <>
            <div className="operations-scroll-hint">左右滑动查看完整表格</div>
            <Table<CompetitorDiffRow>
              size="small"
              rowKey="sku_id"
              pagination={false}
              columns={rowColumns}
              dataSource={data.rows}
              scroll={{ x: 1106 }}
              className="operations-table competitor-diff-table"
            />
          </>
        )}
      </Card>

      <CompetitorDiffDrawer
        data={data}
        row={selectedRow}
        open={Boolean(selectedRow)}
        onClose={() => setSelectedSkuId(null)}
      />
    </div>
  );
}
