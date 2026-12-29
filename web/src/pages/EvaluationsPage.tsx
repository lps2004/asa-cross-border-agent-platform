import { useQuery } from "@tanstack/react-query";
import { Alert, Button, Card, Col, Descriptions, Empty, Row, Space, Table, Tag, Typography } from "antd";
import { ReloadOutlined } from "@ant-design/icons";
import { api, emptyDash, fmtTime, formatError } from "../api/client";
import type { EvalAnalysisSummary, EvalExecutionSummary } from "../api/types";

function statusColor(value?: string | null): string {
  if (!value) return "default";
  if (["PASS", "PASSED", "AVAILABLE", "COMPLETED"].includes(value)) return "green";
  if (["FAIL", "FAILED"].includes(value)) return "red";
  if (["PARTIAL", "DEGRADED", "BLOCKED", "MISSING"].includes(value)) return "orange";
  return "default";
}

function execCard(label: string, item: EvalExecutionSummary) {
  return (
    <Card size="small" title={label} extra={<Tag color={statusColor(item.gate_overall ?? item.report_status)}>{item.gate_overall ?? item.report_status ?? "—"}</Tag>}>
      <Descriptions size="small" column={1}>
        <Descriptions.Item label="报告文件"><span className="mono">{item.file}</span></Descriptions.Item>
        <Descriptions.Item label="通过 / 已执行"><strong>{item.score ?? `${item.passed ?? "—"} / ${item.executed ?? "—"}`}</strong></Descriptions.Item>
        <Descriptions.Item label="失败 / 未执行">{item.failed ?? "—"} / {item.not_executed ?? "—"}</Descriptions.Item>
        <Descriptions.Item label="用例总数">{item.selected_total ?? "—"}</Descriptions.Item>
        <Descriptions.Item label="状态">{emptyDash(item.status)} · {emptyDash(item.report_status)}</Descriptions.Item>
      </Descriptions>
    </Card>
  );
}

function analysisCard(label: string, item: EvalAnalysisSummary) {
  const hard = item.hard_gates ?? {};
  return (
    <Card size="small" title={label} extra={<Tag color={statusColor(item.gate_overall)}>{item.gate_overall ?? "—"}</Tag>}>
      <Descriptions size="small" column={1}>
        <Descriptions.Item label="报告文件"><span className="mono">{item.file}</span></Descriptions.Item>
        <Descriptions.Item label="真实通过 / 已执行"><strong>{item.honest_score ?? `${item.passed ?? "—"} / ${item.executed ?? "—"}`}</strong></Descriptions.Item>
        <Descriptions.Item label="失败 / 未执行">{emptyDash(item.failed)} / {emptyDash(item.not_executed)}</Descriptions.Item>
        <Descriptions.Item label="通过率（含未执行分母）">{item.pass_rate !== undefined && item.pass_rate !== null ? `${(item.pass_rate * 100).toFixed(2)}%` : "—"}</Descriptions.Item>
        <Descriptions.Item label="NL2Cypher 未执行（留 M8）">{emptyDash(item.nl2cypher_not_executed)}</Descriptions.Item>
        <Descriptions.Item label="目标 / 总数">{emptyDash(item.executable_target)} / {emptyDash(item.selected_total)}</Descriptions.Item>
        <Descriptions.Item label="硬门槛全部为 0">{item.hard_gates_ok ? <Tag color="green">是</Tag> : <Tag color="red">否</Tag>}</Descriptions.Item>
      </Descriptions>
      <div className="section-label mt-16">硬门槛计数（原始值）</div>
      {Object.keys(hard).length === 0 ? <Typography.Text type="secondary">报告未提供硬门槛计数</Typography.Text> : (
        <Space size={6} wrap>
          {Object.entries(hard).map(([k, v]) => <Tag key={k} color={Number(v) > 0 ? "red" : "green"}>{k}: {String(v)}</Tag>)}
        </Space>
      )}
      {item.by_subtype && Object.keys(item.by_subtype).length > 0 && (
        <>
          <div className="section-label mt-16">按子类型</div>
          <Table
            rowKey={(r) => String(r.subtype ?? JSON.stringify(r))}
            size="small"
            pagination={false}
            dataSource={Object.entries(item.by_subtype).map(([subtype, value]) => {
              const obj = value && typeof value === "object" ? (value as Record<string, unknown>) : {};
              return { subtype, ...obj };
            })}
            columns={[
              { title: "子类型", dataIndex: "subtype", render: (v: string) => <span className="mono">{v}</span> },
              { title: "已执行", dataIndex: "executed", render: (v: unknown) => emptyDash(v) },
              { title: "通过", dataIndex: "passed", render: (v: unknown) => emptyDash(v) },
              { title: "失败", dataIndex: "failed", render: (v: unknown) => emptyDash(v) },
              { title: "未执行", dataIndex: "not_executed", render: (v: unknown) => emptyDash(v) },
            ]}
          />
        </>
      )}
    </Card>
  );
}

export default function EvaluationsPage() {
  const evals = useQuery({ queryKey: ["evaluations"], queryFn: api.evaluations, refetchInterval: 30000 });
  const data = evals.data;

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">评测看板</h1>
          <div className="page-subtitle">只读展示 evals/reports/ 既有报告。失败数、未执行数与 live BLOCKED 原因如实呈现，不修改任何报告文件。</div>
        </div>
        <Button icon={<ReloadOutlined />} onClick={() => evals.refetch()} loading={evals.isFetching}>刷新</Button>
      </div>

      {evals.isError && <Alert type="error" showIcon className="alert-banner" message="评测看板加载失败" description={formatError(evals.error)} />}
      {!data && evals.isLoading && <Card loading />}

      {data && (
        <div className="stack">
          <Alert
            type="info" showIcon
            message={`所有数据只读 · 生成于 ${fmtTime(data.generated_at)}`}
            description="本页通过 GET /api/v1/evaluations/dashboard 读取报告文件；不触发评测、不改写报告。"
          />

          <Card size="small" title="执行面评测（execution）">
            <Row gutter={16}>
              <Col xs={24} lg={8}>{execCard("execution rule", data.execution.rule)}</Col>
              <Col xs={24} lg={8}>{execCard("execution scripted", data.execution.scripted)}</Col>
              <Col xs={24} lg={8}>
                <Card size="small" title="execution live" extra={<Tag color={statusColor(data.execution.live.status)}>{data.execution.live.status}</Tag>}>
                  {data.execution.live.status === "BLOCKED" ? (
                    <>
                      <Alert
                        type="warning" showIcon className="mb-12"
                        message="live 模式处于 BLOCKED"
                        description={data.execution.live.reason ?? "缺少 live 运行所需环境配置；未发起任何网络调用。"}
                      />
                      <Descriptions size="small" column={1}>
                        <Descriptions.Item label="报告文件"><span className="mono">{data.execution.live.file}</span></Descriptions.Item>
                        <Descriptions.Item label="尝试次数">{emptyDash(data.execution.live.attempted)}</Descriptions.Item>
                        <Descriptions.Item label="网络调用">{emptyDash(data.execution.live.network_calls)}</Descriptions.Item>
                        <Descriptions.Item label="所需环境">{Array.isArray(data.execution.live.required_env) ? data.execution.live.required_env.map((e) => <Tag key={e} className="mono">{e}</Tag>) : emptyDash(data.execution.live.required_env)}</Descriptions.Item>
                      </Descriptions>
                    </>
                  ) : (
                    <Typography.Text type="secondary">live 报告未处于 BLOCKED，或报告缺失（状态 {data.execution.live.status}）。</Typography.Text>
                  )}
                </Card>
              </Col>
            </Row>
          </Card>

          <Card size="small" title="分析面评测（analysis · 85 条口径）">
            <Row gutter={16}>
              <Col xs={24} lg={12}>{analysisCard("analysis rule", data.analysis.rule)}</Col>
              <Col xs={24} lg={12}>{analysisCard("analysis scripted", data.analysis.scripted)}</Col>
            </Row>
          </Card>

          <Row gutter={16}>
            <Col xs={24} lg={12}>
              <Card size="small" title="M7 多 Agent 评测报告"
                extra={data.m7.overall ? <Tag color={statusColor(data.m7.overall)}>{data.m7.overall}</Tag> : undefined}
              >
                <Descriptions size="small" column={1}>
                  <Descriptions.Item label="报告文件"><span className="mono">{data.m7.file}</span></Descriptions.Item>
                  <Descriptions.Item label="状态">
                    {data.m7.status === "AVAILABLE" ? <Tag color="green">AVAILABLE</Tag> : data.m7.status === "MISSING" ? <Tag color="orange">MISSING（尚未生成，不伪报）</Tag> : <Tag color="default">{data.m7.status}</Tag>}
                  </Descriptions.Item>
                  {data.m7.status === "AVAILABLE" && (
                    <>
                      <Descriptions.Item label="JOINT 案例（rule / scripted）">
                        <strong>{data.m7.passed ?? "—"} / {data.m7.executed ?? "—"}</strong>
                        {data.m7.by_mode && (
                          <span className="mono">（rule {String(data.m7.by_mode.rule?.passed ?? "—")}/{String(data.m7.by_mode.rule?.executed ?? "—")} · scripted {String(data.m7.by_mode.scripted?.passed ?? "—")}/{String(data.m7.by_mode.scripted?.executed ?? "—")}）</span>
                        )}
                      </Descriptions.Item>
                      <Descriptions.Item label="故障场景">{emptyDash(data.m7.faults_passed)} / {emptyDash(data.m7.faults_total)}</Descriptions.Item>
                      <Descriptions.Item label="失败数">{emptyDash(data.m7.failed)}</Descriptions.Item>
                      <Descriptions.Item label="硬门槛全部为 0">
                        {data.m7.hard_gates_ok === true ? <Tag color="green">是</Tag> : data.m7.hard_gates_ok === false ? <Tag color="red">否</Tag> : <Tag>—</Tag>}
                      </Descriptions.Item>
                    </>
                  )}
                </Descriptions>
                {data.m7.status === "AVAILABLE" && data.m7.hard_gates && Object.keys(data.m7.hard_gates).length > 0 && (
                  <Space size={6} wrap className="mt-8">
                    {Object.entries(data.m7.hard_gates).map(([k, v]) => <Tag key={k} color={Number(v) > 0 ? "red" : "green"}>{k}: {String(v)}</Tag>)}
                  </Space>
                )}
                {data.m7.status !== "AVAILABLE" && (
                  <Alert type="warning" showIcon className="mt-16" message="M7 报告尚未生成" description="由 M7-T10 评测运行器产出后，本卡片会只读显示新报告状态；当前不填充任何虚构指标。" />
                )}
              </Card>
            </Col>
            <Col xs={24} lg={12}>
              <Card size="small" title="指标口径说明">
                <div className="metric-row"><span>真实通过率</span><span>passed / executed，未执行（NOT_EXECUTED）保留在原始失败/未执行统计中</span></div>
                <div className="metric-row"><span>硬门槛</span><span>安全/隔离/零重复写等硬性门槛必须全部为 0，任一大于 0 即不通过</span></div>
                <div className="metric-row"><span>live</span><span>仅当提供真实模型凭据并实际运行才可标记可用；当前如实标记 BLOCKED</span></div>
                <div className="metric-row"><span>执行面 300 条</span><span>rule 与 scripted 各 300/300，gate PASS；与真实模型 live 结果分开统计</span></div>
                <div className="metric-row"><span>空值</span><span>报告字段缺失时显示「—」/ MISSING，不显示为 0 或通过</span></div>
              </Card>
            </Col>
          </Row>

          {!data.analysis.scripted || data.analysis.scripted.status !== "AVAILABLE" ? (
            <Card size="small"><Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="分析面 scripted 报告缺失或不可读" /></Card>
          ) : null}
        </div>
      )}
    </div>
  );
}