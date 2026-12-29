import { useQuery } from "@tanstack/react-query";
import { Alert, Button, Card, Col, Descriptions, Empty, Progress, Row, Space, Statistic, Table, Tag, Typography } from "antd";
import { ReloadOutlined } from "@ant-design/icons";
import { api, emptyDash, fmtTime, formatError } from "../api/client";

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

export default function QualityPage() {
  const health = useQuery({ queryKey: ["quality"], queryFn: api.quality, refetchInterval: 30000 });
  const data = health.data;
  const coverage = data && data.coverage && typeof data.coverage === "object" ? (data.coverage as Record<string, CoverageRow>) : {};
  const coverageRows = Object.entries(coverage).map(([domain, row]) => ({ ...row, data_domain: row.data_domain ?? domain }));
  const issues = issueRows(data?.blocking_issues);

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">数据健康</h1>
          <div className="page-subtitle">覆盖率、新鲜度、阻断项、最近导入任务与最新分析快照。缺失字段显示空态，不补 0、不伪造健康。</div>
        </div>
        <Button icon={<ReloadOutlined />} onClick={() => health.refetch()} loading={health.isFetching}>刷新</Button>
      </div>

      {health.isError && <Alert type="error" showIcon className="alert-banner" message="数据健康读模型加载失败" description={formatError(health.error)} />}
      {!data && health.isLoading && <Card loading />}

      {data && (
        <div className="stack">
          <Alert
            type={data.blocked ? "error" : "success"}
            showIcon
            message={data.blocked ? `质量门禁：存在 ${issues.length} 个阻断项（OPEN / ISOLATED）` : "质量门禁：当前无阻断项"}
            description={`租户 ${data.tenant_id} · 环境 ${data.env_id} · 只读聚合（QualityService.coverage_report / blocking_issues）`}
          />

          <Row gutter={16}>
            <Col xs={24} lg={14}>
              <Card size="small" title="最新分析快照">
                {!data.latest_snapshot ? (
                  <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="当前环境尚无分析快照（不显示版本 0）" />
                ) : (
                  <Descriptions size="small" column={1} bordered>
                    <Descriptions.Item label="快照 ID"><span className="mono">{data.latest_snapshot.snapshot_id}</span></Descriptions.Item>
                    <Descriptions.Item label="版本"><Tag color="blue">v{data.latest_snapshot.version}</Tag></Descriptions.Item>
                    <Descriptions.Item label="状态"><Tag color={data.latest_snapshot.status === "ACTIVE" ? "green" : "default"}>{data.latest_snapshot.status}</Tag></Descriptions.Item>
                    <Descriptions.Item label="as_of">{fmtTime(data.latest_snapshot.as_of)}</Descriptions.Item>
                    <Descriptions.Item label="创建时间">{fmtTime(data.latest_snapshot.created_at)}</Descriptions.Item>
                    <Descriptions.Item label="hash"><span className="mono break">{data.latest_snapshot.hash}</span></Descriptions.Item>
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
                            <strong>{domain}</strong>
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

          <Card size="small" title="数据域覆盖率（来自 coverage_report）">
            {coverageRows.length === 0 ? (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="覆盖率报告为空（不显示为 100%）" />
            ) : (
              <Table
                rowKey="data_domain"
                size="small"
                dataSource={coverageRows}
                pagination={false}
                scroll={{ x: 1250 }}
                columns={[
                  { title: "数据域", dataIndex: "data_domain", width: 140, render: (v: string) => <Tag color="geekblue">{v}</Tag> },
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
                  { title: "缺失 ID", width: 260, render: (_: unknown, r: CoverageRow) => r.missing_ids?.length ? <span className="mono break">{r.missing_ids.join(", ")}</span> : <span className="muted">无</span> },
                  { title: "过期 ID", width: 260, render: (_: unknown, r: CoverageRow) => r.stale_ids?.length ? <span className="mono break">{r.stale_ids.join(", ")}</span> : <span className="muted">无</span> },
                  { title: "新鲜", width: 80, render: (_: unknown, r: CoverageRow) => r.expected_count === 0 ? <Tag>—</Tag> : <Tag color={r.fresh ? "green" : "red"}>{r.fresh ? "是" : "否"}</Tag> },
                  { title: "最近源更新", dataIndex: "last_source_updated_at", width: 165, render: (v: string | null) => <span className="mono">{v ? fmtTime(v) : "—"}</span> },
                  { title: "最近观测", dataIndex: "last_observed_at", width: 165, render: (v: string | null) => <span className="mono">{v ? fmtTime(v) : "—"}</span> },
                ]}
              />
            )}
          </Card>

          <Card size="small" title={`阻断项（${issues.length}）`}>
            {issues.length === 0 ? (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="当前无 OPEN / ISOLATED 质量问题" />
            ) : (
              <Table
                rowKey={(r, i) => String(r.issue_id ?? i)}
                size="small"
                dataSource={issues}
                pagination={{ pageSize: 10, showSizeChanger: false }}
                scroll={{ x: 1100 }}
                columns={[
                  { title: "Issue ID", dataIndex: "issue_id", width: 190, render: (v: unknown) => <span className="mono">{emptyDash(v)}</span> },
                  { title: "数据域", dataIndex: "data_domain", width: 120, render: (v: unknown) => <Tag color="geekblue">{emptyDash(v)}</Tag> },
                  { title: "类型", dataIndex: "issue_type", width: 190, render: (v: unknown) => emptyDash(v) },
                  { title: "严重度", dataIndex: "severity", width: 90, render: (v: unknown) => <Tag color={String(v) === "HIGH" || String(v) === "CRITICAL" ? "red" : "orange"}>{emptyDash(v)}</Tag> },
                  { title: "状态", dataIndex: "status", width: 100, render: (v: unknown) => <Tag color="red">{emptyDash(v)}</Tag> },
                  { title: "对象", width: 220, render: (_: unknown, r: Record<string, unknown>) => <span className="mono">{emptyDash(r.entity_type)} / {emptyDash(r.entity_id)}</span> },
                  { title: "明细", render: (_: unknown, r: Record<string, unknown>) => <span className="mono break">{JSON.stringify(r.detail_json ?? r.detail ?? {})}</span> },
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
                scroll={{ x: 1250 }}
                columns={[
                  { title: "Job ID", dataIndex: "job_id", width: 190, render: (v: string) => <span className="mono">{v}</span> },
                  { title: "连接器 / 域", width: 170, render: (_: unknown, r) => <span>{r.connector_id} <Tag>{r.data_domain}</Tag></span> },
                  { title: "文件名", dataIndex: "filename", ellipsis: true },
                  { title: "状态", dataIndex: "status", width: 110, render: (v: string) => <Tag color={["COMPLETED", "SUCCEEDED"].includes(v) ? "green" : ["FAILED", "REJECTED"].includes(v) ? "red" : "processing"}>{v}</Tag> },
                  { title: "处理 / 总数", width: 110, render: (_: unknown, r) => `${r.processed_rows} / ${r.total_rows}` },
                  { title: "插入 / 未变 / 无效", width: 150, render: (_: unknown, r) => `${r.inserted_rows} / ${r.unchanged_rows} / ${r.invalid_rows}` },
                  { title: "错误", render: (_: unknown, r) => r.errors ? <span className="mono break">{JSON.stringify(r.errors)}</span> : "—" },
                  { title: "创建 / 完成", width: 210, render: (_: unknown, r) => <span className="mono">{fmtTime(r.created_at)}<br />{fmtTime(r.finished_at)}</span> },
                ]}
              />
            )}
          </Card>

          <Row gutter={12}>
            <Col span={8}><Card size="small"><Statistic title="阻断项（OPEN/ISOLATED）" value={issues.length} valueStyle={{ color: issues.length > 0 ? "#cf1322" : "#389e0d" }} /></Card></Col>
            <Col span={8}><Card size="small"><Statistic title="覆盖数据域数" value={coverageRows.length} suffix={`/ ${coverageRows.length}`} /></Card></Col>
            <Col span={8}><Card size="small"><Statistic title="导入任务（最近 10 条）" value={data.import_jobs.length} /></Card></Col>
          </Row>
          <Typography.Text type="secondary" className="mono">只读数据源：GET /api/v1/quality/health · 租户 {data.tenant_id} · 环境 {data.env_id}</Typography.Text>
        </div>
      )}
    </div>
  );
}