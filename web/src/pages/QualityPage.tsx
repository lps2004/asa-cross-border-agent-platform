import { useQuery } from "@tanstack/react-query";
import { Alert, Button, Card, Col, Descriptions, Empty, Progress, Row, Space, Table, Tag, Typography } from "antd";
import { ReloadOutlined } from "@ant-design/icons";
import { api, emptyDash, fmtTime, formatError, identityScope, loadIdentity } from "../api/client";
import StatusStrip from "../components/StatusStrip";
import {
  dataDomainLabel, entityTypeLabel, friendlyStatusLabel, importStatusDisplay,
  issueStatusDisplay, issueTypeLabel, qualitySummary, receiptBlockReasonText, receiptInspectionDisplay,
  severityDisplay,
} from "../presentation";

interface CoverageRow {
  data_domain: string;
  expected_count: number;
  covered_count: number;
  coverage_rate: number;
  missing_ids?: string[];
  stale_ids?: string[];
  fresh?: boolean;
  last_source_updated_at?: string | null;
  last_observed_at?: string | null;
}

function issueRows(value: unknown): Array<Record<string, unknown>> {
  return Array.isArray(value) ? (value as Array<Record<string, unknown>>) : [];
}

function JsonDetails({ value }: { value: unknown }) {
  if (value === null || value === undefined) return <span className="muted">—</span>;
  if (typeof value !== "object") return <span>{String(value)}</span>;
  if (Object.keys(value as Record<string, unknown>).length === 0) return <span className="muted">—</span>;
  return (
    <details className="tech-details" style={{ marginTop: 0 }}>
      <summary>查看明细</summary>
      <div className="code-block">{JSON.stringify(value, null, 2)}</div>
    </details>
  );
}

export default function QualityPage() {
  const identity = loadIdentity()!;
  const health = useQuery({ queryKey: ["quality", ...identityScope(identity)], queryFn: api.quality, refetchInterval: 30000 });
  const warehouseId = identity.warehouse_id ?? "WH-US-01";
  const supplyFacts = useQuery({
    queryKey: ["quality-supply-facts", ...identityScope(identity), warehouseId],
    queryFn: () => api.replenishmentPlan(warehouseId),
    retry: false,
  });
  const data = health.data;
  const plan = supplyFacts.data;
  const blockedLines = plan?.lines.filter((line) => line.supply_blocked) ?? [];
  const receiptLines = plan?.lines.filter((line) => line.receipt_facts.length > 0) ?? [];
  const coverage = data && data.coverage && typeof data.coverage === "object" ? (data.coverage as Record<string, CoverageRow>) : {};
  const coverageRows = Object.entries(coverage).map(([domain, row]) => ({ ...row, data_domain: row.data_domain ?? domain }));
  const issues = issueRows(data?.blocking_issues);
  const summary = data ? qualitySummary({
    blocked: data.blocked,
    issues,
    coverageRows,
    latestSnapshot: data.latest_snapshot,
  }) : null;
  const latestImport = data?.import_jobs[0] ?? null;

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">数据健康</h1>
          <div className="page-subtitle">覆盖率、新鲜度、阻断项、最近导入任务与最新分析快照。缺失字段显示空态，不补 0、不伪造健康。</div>
        </div>
        <Button icon={<ReloadOutlined />} onClick={() => { health.refetch(); supplyFacts.refetch(); }} loading={health.isFetching || supplyFacts.isFetching}>刷新</Button>
      </div>

      {health.isError && <Alert type="error" showIcon className="alert-banner" message="数据健康读模型加载失败" description={formatError(health.error)} />}
      {!data && health.isLoading && <Card loading />}

      {data && summary && (
        <div className="stack">
          <StatusStrip
            tone={data.blocked ? "danger" : "success"}
            title={data.blocked ? `质量门禁：存在 ${issues.length} 个阻断项` : "质量门禁：当前无阻断项"}
            detail={`租户 ${data.tenant_id} · 环境 ${data.env_id} · 缺失字段不补 0、不伪造健康`}
          />

          <div className="kpi-grid evaluation-summary-grid">
            <Card size="small" className="summary-card">
              <div className="kpi-label">质量门禁</div>
              <div className={`kpi-value ${data.blocked ? "text-danger" : "text-success"}`}>{data.blocked ? "存在阻断" : "正常"}</div>
              <div className="kpi-label">阻断项 {summary.issueCount} 个</div>
              <div className="summary-card-footer">
                <Tag color={data.blocked ? "red" : "green"}>{data.blocked ? "已阻断" : "通过"}</Tag>
                <span className="identity-meta">待处理 {summary.openIssues} · 已隔离 {summary.isolatedIssues}</span>
              </div>
            </Card>
            <Card size="small" className="summary-card">
              <div className="kpi-label">已登记数据域</div>
              <div className="kpi-value">{summary.registeredDomains} / {summary.totalDomains}</div>
              <div className="kpi-label">有权威实体登记的数据域</div>
              <div className="summary-card-footer">
                <Tag color={summary.registeredDomains > 0 ? "blue" : "default"}>{summary.registeredDomains > 0 ? "已登记" : "未登记"}</Tag>
                <span className="identity-meta">覆盖率明细见下表</span>
              </div>
            </Card>
            <Card size="small" className="summary-card">
              <div className="kpi-label">最新分析快照</div>
              <div className="kpi-value">{summary.snapshotVersion !== null ? `v${summary.snapshotVersion}` : "—"}</div>
              <div className="kpi-label">{data.latest_snapshot ? `快照状态：${friendlyStatusLabel(data.latest_snapshot.status)}` : "当前环境尚无分析快照"}</div>
              <div className="summary-card-footer">
                {data.latest_snapshot ? (
                  <>
                    <Tag color={data.latest_snapshot.status === "ACTIVE" ? "green" : "default"}>{friendlyStatusLabel(data.latest_snapshot.status)}</Tag>
                    <span className="identity-meta">数据截止 {fmtTime(data.latest_snapshot.as_of)}</span>
                  </>
                ) : <span className="identity-meta">不显示版本 0</span>}
              </div>
            </Card>
            <Card size="small" className="summary-card">
              <div className="kpi-label">最近导入任务</div>
              <div className="kpi-value">{data.import_jobs.length}</div>
              <div className="kpi-label">{latestImport ? `最近：${importStatusDisplay(latestImport.status).label} · ${latestImport.filename}` : "当前环境暂无导入任务"}</div>
              <div className="summary-card-footer">
                {latestImport ? (
                  <>
                    <Tag color={importStatusDisplay(latestImport.status).color}>{importStatusDisplay(latestImport.status).label}</Tag>
                    <span className="identity-meta">已处理 {latestImport.processed_rows} / {latestImport.total_rows}</span>
                  </>
                ) : <span className="identity-meta">只读展示</span>}
              </div>
            </Card>
          </div>

          <Card
            size="small"
            title="补货库存口径（只读仓储事实）"
            extra={<span className="identity-meta">{warehouseId} · 只读，不写库存 / 不确认质检</span>}
          >
            {supplyFacts.isLoading && <div className="muted">正在加载补货快照口径…</div>}
            {supplyFacts.isError && (
              <div className="muted">当前身份无可见补货快照，或补货工作台暂不可用（不视为库存健康）。</div>
            )}
            {plan && (
              <div>
                <div className="identity-meta mb-8">
                  策略 {plan.policy_version} · 快照 v{plan.snapshot_version}（schema {plan.snapshot_schema}）· 数据时点 {fmtTime(plan.snapshot_as_of)}
                  {plan.source_system ? ` · 来源 ${plan.source_system}` : ""}
                  {plan.source_ref ? ` · ${plan.source_ref}` : ""}
                </div>
                <div className="warehouse-fact-kpi">
                  <span>在库 <strong>{plan.summary.on_hand_qty_total}</strong></span>
                  <span>预留 <strong>{plan.summary.reserved_qty_total}</strong></span>
                  <span>冻结 <strong>{plan.summary.frozen_qty_total}</strong></span>
                  <span>不可售 <strong>{plan.summary.unusable_qty_total}</strong></span>
                  <span>可售 <strong>{plan.summary.sellable_qty_total}</strong></span>
                  <span>
                    阻断 SKU{' '}
                    <Tag color={plan.summary.supply_blocked_sku_count > 0 ? "red" : "green"}>
                      {plan.summary.supply_blocked_sku_count}
                    </Tag>
                  </span>
                  <span>收货差异 <strong>{plan.summary.receiving_discrepancy_sku_count}</strong></span>
                  <span>待检 <strong>{plan.summary.pending_inspection_sku_count}</strong></span>
                  <span>质检差异 <strong>{plan.summary.quality_discrepancy_sku_count}</strong></span>
                </div>
                {plan.snapshot_schema < 2 && (
                  <div className="identity-meta">
                    当前快照为 schema {plan.snapshot_schema}（旧版），不含冻结/不可售分桶与收货质检事实；分桶按 0、不触发阻断。
                  </div>
                )}
                {blockedLines.length > 0 ? (
                  <Table
                    rowKey="sku_id"
                    size="small"
                    pagination={false}
                    dataSource={blockedLines}
                    scroll={{ x: 640 }}
                    columns={[
                      { title: "阻断 SKU", dataIndex: "sku_id", width: 130, render: (v: string) => <span className="mono">{v}</span> },
                      { title: "可售 / 在库", width: 110, render: (_: unknown, r) => `${r.sellable_qty} / ${r.on_hand_qty}` },
                      { title: "冻结 / 不可售", width: 110, render: (_: unknown, r) => `${r.frozen_qty} / ${r.unusable_qty}` },
                      {
                        title: "阻断原因", dataIndex: "block_reasons", width: 190,
                        render: (reasons: string[]) => receiptBlockReasonText(reasons),
                      },
                      {
                        title: "收货质检事实", key: "receipts",
                        render: (_: unknown, r) => (r.receipt_facts.length === 0 ? <span className="muted">—</span> : (
                          <div>
                            {r.receipt_facts.map((f) => (
                              <div key={f.receipt_id} className="identity-meta">
                                {f.receipt_id}：{f.expected_qty}/{f.received_qty}/{f.qualified_qty}
                                {' '}
                                <Tag color={receiptInspectionDisplay(f.inspection_status).color}>
                                  {receiptInspectionDisplay(f.inspection_status).label}
                                </Tag>
                              </div>
                            ))}
                          </div>
                        )),
                      },
                    ]}
                  />
                ) : (
                  <div className="identity-meta">
                    {receiptLines.length > 0
                      ? `当前快照有 ${receiptLines.length} 个 SKU 带收货质检事实，均未触发阻断。`
                      : "当前快照无收货/质检阻断 SKU。"}
                  </div>
                )}
              </div>
            )}
          </Card>

          <Row gutter={16}>
            <Col xs={24} lg={14}>
              <Card size="small" title="最新分析快照">
                {!data.latest_snapshot ? (
                  <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="当前环境尚无分析快照（不显示版本 0）" />
                ) : (
                  <Descriptions size="small" column={1} bordered>
                    <Descriptions.Item label="快照 ID"><span className="mono">{data.latest_snapshot.snapshot_id}</span></Descriptions.Item>
                    <Descriptions.Item label="版本"><Tag color="blue">v{data.latest_snapshot.version}</Tag></Descriptions.Item>
                    <Descriptions.Item label="状态"><Tag color={data.latest_snapshot.status === "ACTIVE" ? "green" : "default"}>{friendlyStatusLabel(data.latest_snapshot.status)}</Tag></Descriptions.Item>
                    <Descriptions.Item label="数据截止时间">{fmtTime(data.latest_snapshot.as_of)}</Descriptions.Item>
                    <Descriptions.Item label="创建时间">{fmtTime(data.latest_snapshot.created_at)}</Descriptions.Item>
                    <Descriptions.Item label="内容哈希"><span className="mono break">{data.latest_snapshot.hash}</span></Descriptions.Item>
                  </Descriptions>
                )}
              </Card>
            </Col>
            <Col xs={24} lg={10}>
              <Card size="small" title="新鲜度摘要">
                {Object.keys(data.freshness).length === 0 ? (
                  <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="无新鲜度报告" />
                ) : (
                  <div>
                    {Object.entries(data.freshness).map(([domain, f]) => {
                      const unregistered = coverage[domain]?.expected_count === 0;
                      return (
                        <div key={domain} className="metric-row">
                          <Space size={6}>
                            <Tag color={unregistered ? "default" : f.fresh ? "green" : f.fresh === false ? "red" : "default"}>{unregistered ? "未登记" : f.fresh ? "新鲜" : f.fresh === false ? "过期" : "未知"}</Tag>
                            <strong title={domain}>{dataDomainLabel(domain)}</strong>
                          </Space>
                          <span className="mono">源更新 {fmtTime(f.last_source_updated_at)} · 观测 {fmtTime(f.last_observed_at)}</span>
                        </div>
                      );
                    })}
                  </div>
                )}
              </Card>
            </Col>
          </Row>

          <Card size="small" title="数据域覆盖率">
            {coverageRows.length === 0 ? (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="覆盖率报告为空（不显示为 100%）" />
            ) : (
              <Table
                rowKey="data_domain"
                size="small"
                dataSource={coverageRows}
                pagination={false}
                scroll={{ x: 1000 }}
                columns={[
                  { title: "数据域", dataIndex: "data_domain", width: 160, render: (v: string) => <Tag color="geekblue" title={v}>{dataDomainLabel(v)}</Tag> },
                  {
                    title: "覆盖率", width: 220,
                    render: (_: unknown, r: CoverageRow) => r.expected_count === 0 ? (
                      <Tag>无权威实体登记</Tag>
                    ) : (
                      <div>
                        <Progress percent={Math.round((r.coverage_rate ?? 0) * 100)} size="small" status={(r.missing_ids?.length ?? 0) > 0 ? "exception" : "normal"} />
                        <span className="mono">{r.covered_count} / {r.expected_count}（{(r.coverage_rate * 100).toFixed(1)}%）</span>
                      </div>
                    ),
                  },
                  {
                    title: "缺失 / 过期 ID", width: 300,
                    render: (_: unknown, r: CoverageRow) => {
                      const missing = r.missing_ids ?? [];
                      const stale = r.stale_ids ?? [];
                      if (missing.length === 0 && stale.length === 0) return <span className="muted">无</span>;
                      return (
                        <details className="tech-details" style={{ marginTop: 0 }}>
                          <summary>缺失 {missing.length} · 过期 {stale.length}（展开查看）</summary>
                          <div className="mono break mt-8">
                            <div>缺失：{missing.length ? missing.join(", ") : "无"}</div>
                            <div>过期：{stale.length ? stale.join(", ") : "无"}</div>
                          </div>
                        </details>
                      );
                    },
                  },
                  { title: "新鲜度", width: 100, render: (_: unknown, r: CoverageRow) => r.expected_count === 0 ? <Tag>—</Tag> : <Tag color={r.fresh ? "green" : "red"}>{r.fresh ? "新鲜" : "过期"}</Tag> },
                  {
                    title: "最近源更新 / 观测", width: 220,
                    render: (_: unknown, r: CoverageRow) => (
                      <div className="mono" style={{ fontSize: 12, lineHeight: 1.5 }}>
                        <div>源 {r.last_source_updated_at ? fmtTime(r.last_source_updated_at) : "—"}</div>
                        <div className="muted">观测 {r.last_observed_at ? fmtTime(r.last_observed_at) : "—"}</div>
                      </div>
                    ),
                  },
                ]}
              />
            )}
          </Card>

          <Card size="small" title={`阻断项（${issues.length}）`}>
            {issues.length === 0 ? (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="当前无待处理 / 已隔离的质量问题" />
            ) : (
              <Table
                rowKey={(r, i) => String(r.issue_id ?? i)}
                size="small"
                dataSource={issues}
                pagination={{ pageSize: 10, showSizeChanger: false }}
                scroll={{ x: 1100 }}
                columns={[
                  { title: "问题编号", dataIndex: "issue_id", width: 190, render: (v: unknown) => <span className="mono">{emptyDash(v)}</span> },
                  { title: "数据域", dataIndex: "data_domain", width: 120, render: (v: unknown) => <Tag color="geekblue" title={String(v ?? "")}>{dataDomainLabel(v ? String(v) : null)}</Tag> },
                  { title: "类型", dataIndex: "issue_type", width: 190, render: (v: unknown) => <span title={String(v ?? "")}>{issueTypeLabel(v)}</span> },
                  { title: "严重度", dataIndex: "severity", width: 90, render: (v: unknown) => { const meta = severityDisplay(v); return <Tag color={meta.color}>{meta.label}</Tag>; } },
                  { title: "状态", dataIndex: "status", width: 100, render: (v: unknown) => { const meta = issueStatusDisplay(v); return <Tag color={meta.color}>{meta.label}</Tag>; } },
                  { title: "对象", width: 220, render: (_: unknown, r: Record<string, unknown>) => <span><Tag>{entityTypeLabel(r.entity_type)}</Tag><span className="mono">{emptyDash(r.entity_id)}</span></span> },
                  { title: "明细", render: (_: unknown, r: Record<string, unknown>) => <JsonDetails value={r.detail_json ?? r.detail} /> },
                  { title: "发现时间", dataIndex: "detected_at", width: 160, render: (v: unknown) => <span className="mono">{fmtTime(v ? String(v) : null)}</span> },
                ]}
              />
            )}
          </Card>

          <Card size="small" title={`最近导入任务（${data.import_jobs.length}）`}>
            {data.import_jobs.length === 0 ? (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="当前环境暂无导入任务" />
            ) : (
              <Table
                rowKey="job_id"
                size="small"
                dataSource={data.import_jobs}
                pagination={false}
                scroll={{ x: 1080 }}
                columns={[
                  { title: "任务编号", dataIndex: "job_id", width: 170, render: (v: string) => <span className="mono">{v}</span> },
                  { title: "连接器 / 数据域", width: 170, render: (_: unknown, r) => <span>{r.connector_id} <Tag title={r.data_domain}>{dataDomainLabel(r.data_domain)}</Tag></span> },
                  { title: "文件名", dataIndex: "filename", ellipsis: true },
                  { title: "状态", dataIndex: "status", width: 100, render: (v: string) => { const meta = importStatusDisplay(v); return <Tag color={meta.color}>{meta.label}</Tag>; } },
                  { title: "已处理 / 总数", width: 100, render: (_: unknown, r) => `${r.processed_rows} / ${r.total_rows}` },
                  { title: "新增 / 未变 / 无效", width: 130, render: (_: unknown, r) => `${r.inserted_rows} / ${r.unchanged_rows} / ${r.invalid_rows}` },
                  { title: "错误", width: 80, render: (_: unknown, r) => <JsonDetails value={r.errors} /> },
                  { title: "创建 / 完成时间", width: 190, render: (_: unknown, r) => <span className="mono">{fmtTime(r.created_at)}<br />{fmtTime(r.finished_at)}</span> },
                ]}
              />
            )}
          </Card>

          <Typography.Text type="secondary" className="mono">只读数据源 · 租户 {data.tenant_id} · 环境 {data.env_id}</Typography.Text>
        </div>
      )}
    </div>
  );
}