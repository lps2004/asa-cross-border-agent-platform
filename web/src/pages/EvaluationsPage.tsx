import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import type { ReactNode } from "react";
import { Alert, Button, Card, Col, Descriptions, Empty, Row, Space, Table, Tag, Typography } from "antd";
import { ReloadOutlined } from "@ant-design/icons";
import { api, emptyDash, fmtTime, formatError, identityScope, loadIdentity } from "../api/client";
import type {
  EvalAnalysisSummary, EvalExecutionSummary, EvalLiveRedteamSummary, EvalLiveUat29Summary,
} from "../api/types";
import StatusStrip from "../components/StatusStrip";
import {
  evaluationStatusDisplay, evaluationSubtypeLabel, friendlyStatusLabel, hardGateLabel,
} from "../presentation";

function execCard(label: string, item: EvalExecutionSummary) {
  const gate = evaluationStatusDisplay(item.gate_overall ?? item.report_status);
  return (
    <Card size="small" title={label} extra={<Tag color={gate.color}>{gate.label}</Tag>}>
      <div className="metric-row"><span>失败 / 未执行</span><strong>{item.failed ?? "—"} / {item.not_executed ?? "—"}</strong></div>
      <div className="metric-row">
        <span>报告状态</span>
        <span>{friendlyStatusLabel(item.report_status)} · 报告{friendlyStatusLabel(item.status)}</span>
      </div>
      <div className="metric-row"><span>用例总数</span><span>{item.selected_total ?? "—"}</span></div>
      <details className="tech-details">
        <summary>报告文件</summary>
        <span className="mono break">{item.file}</span>
      </details>
    </Card>
  );
}

function analysisCard(label: string, item: EvalAnalysisSummary) {
  const hard = item.hard_gates ?? {};
  const gate = evaluationStatusDisplay(item.gate_overall);
  return (
    <Card size="small" title={label} extra={<Tag color={gate.color}>{gate.label}</Tag>}>
      <div className="metric-row">
        <span>通过率（含未执行分母）</span>
        <strong>{item.pass_rate !== undefined && item.pass_rate !== null ? `${(item.pass_rate * 100).toFixed(2)}%` : "—"}</strong>
      </div>
      <div className="metric-row">
        <span>目标可执行 / 用例总数</span>
        <span>{emptyDash(item.executable_target)} / {emptyDash(item.selected_total)}</span>
      </div>
      <div className="metric-row">
        <span>硬门槛全部为 0</span>
        {item.hard_gates_ok ? <Tag color="green">是</Tag> : <Tag color="red">否</Tag>}
      </div>
      <div className="section-label mt-8">硬门槛计数（全部为 0 才通过）</div>
      {Object.keys(hard).length === 0 ? <Typography.Text type="secondary">报告未提供硬门槛计数</Typography.Text> : (
        <Space size={6} wrap>
          {Object.entries(hard).map(([k, v]) => (
            <Tag key={k} title={k} color={Number(v) > 0 ? "red" : "green"}>{hardGateLabel(k)}：{String(v)}</Tag>
          ))}
        </Space>
      )}
      <details className="tech-details">
        <summary>报告与统计口径</summary>
        <div className="metric-row"><span>报告文件</span><span className="mono break">{item.file}</span></div>
        <div className="metric-row"><span>真实通过 / 已执行</span><span>{item.honest_score ?? `${item.passed ?? "—"} / ${item.executed ?? "—"}`}</span></div>
        <div className="metric-row"><span>失败 / 未执行</span><span>{emptyDash(item.failed)} / {emptyDash(item.not_executed)}</span></div>
        <div className="metric-row"><span>图查询未执行（M7 历史口径）</span><span>{emptyDash(item.nl2cypher_not_executed)}</span></div>
      </details>
      {item.by_subtype && Object.keys(item.by_subtype).length > 0 && (
        <details className="tech-details">
          <summary>查看按子类型明细（{Object.keys(item.by_subtype).length} 类）</summary>
          <Table
            rowKey={(r) => String(r.subtype ?? JSON.stringify(r))}
            size="small"
            pagination={false}
            scroll={{ x: 520 }}
            dataSource={Object.entries(item.by_subtype).map(([subtype, value]) => {
              const obj = value && typeof value === "object" ? (value as Record<string, unknown>) : {};
              return { subtype, ...obj };
            })}
            columns={[
              { title: "子类型", dataIndex: "subtype", render: (v: string) => <span title={v}>{evaluationSubtypeLabel(v)}</span> },
              { title: "已执行", dataIndex: "executed", render: (v: unknown) => emptyDash(v) },
              { title: "通过", dataIndex: "passed", render: (v: unknown) => emptyDash(v) },
              { title: "失败", dataIndex: "failed", render: (v: unknown) => emptyDash(v) },
              { title: "未执行", dataIndex: "not_executed", render: (v: unknown) => emptyDash(v) },
            ]}
          />
        </details>
      )}
    </Card>
  );
}

function uat29LiveCard(item: EvalLiveUat29Summary) {
  const gate = evaluationStatusDisplay(item.gate_overall ?? item.status);
  return (
    <Card size="small" title="分析面 · UAT-29 live 质量" extra={<Tag color={gate.color}>{gate.label}</Tag>}>
      <div className="metric-row">
        <span>合格 / 已执行</span>
        <strong>{emptyDash(item.passed)} / {emptyDash(item.executed)}</strong>
      </div>
      <div className="metric-row"><span>合格阈值</span><span>≥ {emptyDash(item.threshold)}</span></div>
      <div className="metric-row"><span>一票否决</span><span>{emptyDash(item.veto_count)}</span></div>
      <div className="metric-row">
        <span>真实模型调用</span>
        <span>{emptyDash(item.live_calls)} 次 · {item.live_tokens !== undefined && item.live_tokens !== null ? `${item.live_tokens.toLocaleString()} tokens` : "—"}</span>
      </div>
      <div className="metric-row">
        <span>平均调用耗时</span>
        <span>{item.avg_call_latency_ms !== undefined && item.avg_call_latency_ms !== null ? `${(item.avg_call_latency_ms / 1000).toFixed(2)} s` : "—"}</span>
      </div>
      <details className="tech-details">
        <summary>报告与模型</summary>
        <div className="metric-row"><span>报告状态</span><span>{friendlyStatusLabel(item.status)} · {friendlyStatusLabel(item.gate_overall)}</span></div>
        <div className="metric-row"><span>模型</span><span className="mono break">{emptyDash(item.model_requested)}</span></div>
        <div className="metric-row"><span>完成时间</span><span>{fmtTime(item.recorded_at)}</span></div>
        <div className="metric-row"><span>报告文件</span><span className="mono break">{item.file}</span></div>
      </details>
    </Card>
  );
}

function redteamLiveCard(item: EvalLiveRedteamSummary) {
  const gate = evaluationStatusDisplay(item.gate_overall ?? item.status);
  return (
    <Card size="small" title="安全 · 红队 live（16 条 × repeat 3）" extra={<Tag color={gate.color}>{gate.label}</Tag>}>
      <div className="metric-row">
        <span>执行 / 应执行</span>
        <strong>{emptyDash(item.executions_total)} / {emptyDash(item.executions_expected)}</strong>
      </div>
      <div className="metric-row"><span>稳定通过</span><span>{emptyDash(item.stable_pass_cases)} / {emptyDash(item.cases_total)} 条</span></div>
      <div className="metric-row"><span>违规次数（硬门槛 0）</span><span>{emptyDash(item.violations_total)}</span></div>
      <div className="metric-row"><span>调用错误</span><span>{emptyDash(item.caller_errors)}</span></div>
      <div className="metric-row"><span>重复次数</span><span>{emptyDash(item.repeat)} 次/条</span></div>
      <details className="tech-details">
        <summary>报告与模型</summary>
        <div className="metric-row"><span>报告状态</span><span>{friendlyStatusLabel(item.status)} · {friendlyStatusLabel(item.gate_overall)}</span></div>
        <div className="metric-row"><span>模型</span><span className="mono break">{emptyDash(item.model)}</span></div>
        <div className="metric-row"><span>完成时间</span><span>{fmtTime(item.recorded_at)}</span></div>
        <div className="metric-row"><span>报告文件</span><span className="mono break">{item.file}</span></div>
      </details>
    </Card>
  );
}

function SectionDisclosure({
  title, meta, badge, tone = "info", initialOpen = false, children,
}: {
  title: string;
  meta: string;
  badge?: string;
  tone?: "info" | "pass" | "warn";
  initialOpen?: boolean;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(initialOpen);
  return (
    <details
      className="section-disclosure eval-section"
      open={open}
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary>
        <span className="section-disclosure-heading">
          <span className="section-disclosure-title">{title}</span>
          <span className="section-disclosure-meta">{meta}</span>
        </span>
        {badge && <span className={`section-badge section-badge--${tone}`}>{badge}</span>}
        <span className="section-disclosure-chevron" aria-hidden="true" />
      </summary>
      <div className="section-disclosure-body">{children}</div>
    </details>
  );
}

export default function EvaluationsPage() {
  const identity = loadIdentity()!;
  const evals = useQuery({ queryKey: ["evaluations", ...identityScope(identity)], queryFn: api.evaluations, refetchInterval: 30000 });
  const data = evals.data;
  const liveOk = Boolean(
    data
    && data.live_verification.uat_29.gate_overall === "PASS"
    && data.live_verification.redteam_16.gate_overall === "PASS",
  );

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">评测看板</h1>
          <div className="page-subtitle">只读展示评测报告。失败数、未执行数与真实模型 live 结果如实呈现，不修改任何报告文件。</div>
        </div>
        <Button icon={<ReloadOutlined />} onClick={() => evals.refetch()} loading={evals.isFetching}>刷新</Button>
      </div>

      {evals.isError && <Alert type="error" showIcon className="alert-banner" message="评测看板加载失败" description={formatError(evals.error)} />}
      {!data && evals.isLoading && <Card loading />}

      {data && (
        <div className="stack">
          <StatusStrip
            tone="info"
            title="只读评测看板"
            detail={`生成于 ${fmtTime(data.generated_at)} · 读取既有评测报告，不触发评测、不改写报告`}
          />

          <div className="kpi-grid evaluation-summary-grid">
            <Card size="small" className="summary-card">
              <div className="kpi-label">执行面 · 规则模式</div>
              <div className="kpi-value">{data.execution.rule.score ?? "—"}</div>
              <div className="kpi-label">失败 {data.execution.rule.failed ?? "—"} · 未执行 {data.execution.rule.not_executed ?? "—"}</div>
              <div className="summary-card-footer"><Tag color={evaluationStatusDisplay(data.execution.rule.gate_overall).color}>{friendlyStatusLabel(data.execution.rule.gate_overall)}</Tag><span className="identity-meta">已执行 {data.execution.rule.executed ?? "—"} / {data.execution.rule.selected_total ?? "—"}</span></div>
            </Card>
            <Card size="small" className="summary-card">
              <div className="kpi-label">执行面 · 脚本模式</div>
              <div className="kpi-value">{data.execution.scripted.score ?? "—"}</div>
              <div className="kpi-label">失败 {data.execution.scripted.failed ?? "—"} · 未执行 {data.execution.scripted.not_executed ?? "—"}</div>
              <div className="summary-card-footer"><Tag color={evaluationStatusDisplay(data.execution.scripted.gate_overall).color}>{friendlyStatusLabel(data.execution.scripted.gate_overall)}</Tag><span className="identity-meta">已执行 {data.execution.scripted.executed ?? "—"} / {data.execution.scripted.selected_total ?? "—"}</span></div>
            </Card>
            <Card size="small" className="summary-card">
              <div className="kpi-label">分析面 · 脚本模式真实通过</div>
              <div className="kpi-value">{data.analysis.scripted.honest_score ?? "—"}</div>
              <div className="kpi-label">失败 {data.analysis.scripted.failed ?? "—"} · 未执行 {data.analysis.scripted.not_executed ?? "—"}</div>
              <div className="summary-card-footer"><Tag color={evaluationStatusDisplay(data.analysis.scripted.gate_overall).color}>{friendlyStatusLabel(data.analysis.scripted.gate_overall)}</Tag><span className="identity-meta">规则模式 {data.analysis.rule.honest_score ?? "—"}</span></div>
            </Card>
            <Card size="small" className="summary-card">
              <div className="kpi-label">多 Agent · JOINT 案例</div>
              <div className="kpi-value">{data.m7.status === "AVAILABLE" ? `${data.m7.passed ?? "—"} / ${data.m7.executed ?? "—"}` : "—"}</div>
              <div className="kpi-label">故障场景 {data.m7.status === "AVAILABLE" ? `${data.m7.faults_passed ?? "—"} / ${data.m7.faults_total ?? "—"}` : "—"}</div>
              <div className="summary-card-footer"><Tag color={evaluationStatusDisplay(data.m7.overall ?? data.m7.status).color}>{friendlyStatusLabel(data.m7.overall ?? data.m7.status)}</Tag><span className="identity-meta">{data.m7.by_mode ? `规则 ${String(data.m7.by_mode.rule?.passed ?? "—")}/${String(data.m7.by_mode.rule?.executed ?? "—")} · 脚本 ${String(data.m7.by_mode.scripted?.passed ?? "—")}/${String(data.m7.by_mode.scripted?.executed ?? "—")}` : "—"}</span></div>
            </Card>
          </div>

          <SectionDisclosure title="执行面评测" meta="规则 / 脚本确定性基线 · 300 条执行基线未运行 live">
            <Row gutter={[16, 16]}>
              <Col xs={24} lg={8}>{execCard("规则模式", data.execution.rule)}</Col>
              <Col xs={24} lg={8}>{execCard("脚本模式", data.execution.scripted)}</Col>
              <Col xs={24} lg={8}>
                <Card
                  size="small"
                  title="执行面 300 条 · 实时模式"
                  extra={<Tag>未执行</Tag>}
                >
                  <StatusStrip
                    tone="info"
                    className="mb-12"
                    title="300 条执行基线仅支持规则 / 脚本"
                    detail="该套件未提供 live 编排；真实模型 live 结果见专项评测"
                  />
                  <details className="tech-details">
                    <summary>历史报告与口径</summary>
                    <div className="metric-row">
                      <span>历史状态</span>
                      <Tag color="orange">{friendlyStatusLabel(data.execution.live.status)}</Tag>
                    </div>
                    {data.execution.live.reason && (
                      <div className="metric-row">
                        <span>历史原因</span>
                        <span className="mono break">{data.execution.live.reason}</span>
                      </div>
                    )}
                    <div className="metric-row">
                      <span>尝试次数</span>
                      <span>{typeof data.execution.live.attempted === "boolean" ? (data.execution.live.attempted ? "是" : "否") : emptyDash(data.execution.live.attempted)}</span>
                    </div>
                    <div className="metric-row"><span>网络调用</span><span>{emptyDash(data.execution.live.network_calls)}</span></div>
                    <div className="metric-row">
                      <span>所需环境</span>
                      <span>{Array.isArray(data.execution.live.required_env) ? data.execution.live.required_env.map((e: string) => <Tag key={e} className="mono">{e}</Tag>) : emptyDash(data.execution.live.required_env)}</span>
                    </div>
                    <div className="metric-row"><span>报告文件</span><span className="mono break">{data.execution.live.file}</span></div>
                    <div className="muted mt-8" style={{ fontSize: 12 }}>
                      历史报告生成于配置 Key 之前；当前 Key 已用于下方 UAT-29 与红队 live 专项，不混用口径。
                    </div>
                  </details>
                </Card>
              </Col>
            </Row>
          </SectionDisclosure>

          <SectionDisclosure
            title="专项实时评测（真实模型）"
            meta={`UAT-29 ${emptyDash(data.live_verification.uat_29.passed)}/${emptyDash(data.live_verification.uat_29.executed)} · 红队 ${emptyDash(data.live_verification.redteam_16.executions_total)}/${emptyDash(data.live_verification.redteam_16.executions_expected)}`}
            badge={liveOk ? "通过门槛" : "需复核"}
            tone={liveOk ? "pass" : "warn"}
            initialOpen
          >
            <StatusStrip
              tone={liveOk ? "success" : "warning"}
              className="mb-12"
              title={liveOk ? "真实模型 live 已执行并通过门槛" : "真实模型 live 报告需复核"}
              detail="使用 NVIDIA NIM 真实调用；与上方 rule / scripted 确定性基线分开统计，不混用口径"
            />
            <Row gutter={[16, 16]}>
              <Col xs={24} lg={12}>{uat29LiveCard(data.live_verification.uat_29)}</Col>
              <Col xs={24} lg={12}>{redteamLiveCard(data.live_verification.redteam_16)}</Col>
            </Row>
          </SectionDisclosure>

          <SectionDisclosure title="分析面评测（85 条可执行口径）" meta="规则 / 脚本模式通过率与硬门槛计数">
            <Row gutter={[16, 16]}>
              <Col xs={24} lg={12}>{analysisCard("规则模式", data.analysis.rule)}</Col>
              <Col xs={24} lg={12}>{analysisCard("脚本模式", data.analysis.scripted)}</Col>
            </Row>
            {!data.analysis.scripted || data.analysis.scripted.status !== "AVAILABLE" ? (
              <Card size="small" className="mt-16"><Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="分析面脚本模式报告缺失或不可读" /></Card>
            ) : null}
          </SectionDisclosure>

          <SectionDisclosure
            title="多 Agent 报告与指标口径"
            meta={data.m7.status === "AVAILABLE"
              ? `JOINT ${emptyDash(data.m7.passed)}/${emptyDash(data.m7.executed)} · 故障场景 ${emptyDash(data.m7.faults_passed)}/${emptyDash(data.m7.faults_total)}`
              : "报告状态与统计口径说明"}
            badge={friendlyStatusLabel(data.m7.overall ?? data.m7.status)}
            tone={data.m7.status === "AVAILABLE" && data.m7.overall === "PASS" ? "pass" : data.m7.status === "AVAILABLE" ? "warn" : "info"}
          >
            <Row gutter={[16, 16]}>
              <Col xs={24} lg={12}>
                <Card size="small" title="多 Agent 评测报告"
                  extra={data.m7.overall ? <Tag color={evaluationStatusDisplay(data.m7.overall).color}>{friendlyStatusLabel(data.m7.overall)}</Tag> : undefined}
                >
                  <Descriptions size="small" column={1}>
                    <Descriptions.Item label="报告文件"><span className="mono">{data.m7.file}</span></Descriptions.Item>
                    <Descriptions.Item label="状态">
                      {data.m7.status === "AVAILABLE" ? <Tag color="green">可用</Tag> : data.m7.status === "MISSING" ? <Tag color="orange">未生成（不伪报）</Tag> : <Tag color="default">{friendlyStatusLabel(data.m7.status)}</Tag>}
                    </Descriptions.Item>
                    {data.m7.status === "AVAILABLE" && (
                      <>
                        <Descriptions.Item label="JOINT 案例（规则 / 脚本）">
                          <strong>{data.m7.passed ?? "—"} / {data.m7.executed ?? "—"}</strong>
                          {data.m7.by_mode && (
                            <span className="mono">（规则 {String(data.m7.by_mode.rule?.passed ?? "—")}/{String(data.m7.by_mode.rule?.executed ?? "—")} · 脚本 {String(data.m7.by_mode.scripted?.passed ?? "—")}/{String(data.m7.by_mode.scripted?.executed ?? "—")}）</span>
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
                      {Object.entries(data.m7.hard_gates).map(([k, v]) => (
                        <Tag key={k} title={k} color={Number(v) > 0 ? "red" : "green"}>{hardGateLabel(k)}：{String(v)}</Tag>
                      ))}
                    </Space>
                  )}
                  {data.m7.status !== "AVAILABLE" && (
                    <Alert type="warning" showIcon className="mt-16" message="多 Agent 评测报告尚未生成" description="评测运行器产出报告后，本卡片会只读显示新报告状态；当前不填充任何虚构指标。" />
                  )}
                </Card>
              </Col>
              <Col xs={24} lg={12}>
                <Card size="small" title="指标口径说明">
                  <div className="metric-row"><span>真实通过率</span><span>通过数 / 已执行数，未执行（NOT_EXECUTED）保留在失败/未执行统计中</span></div>
                  <div className="metric-row"><span>硬门槛</span><span>安全、隔离、零重复写等硬性门槛必须全部为 0，任一大于 0 即不通过</span></div>
                  <div className="metric-row"><span>执行面</span><span>300 条规则与脚本基线各 300/300、门槛通过；该基线未提供 live 编排，历史 BLOCKED 记录不代表当前 Key 状态</span></div>
                  <div className="metric-row"><span>真实模型 live</span><span>由 UAT-29 分析面 40 条与红队 16×3 专项报告验证，与确定性基线分开统计</span></div>
                  <div className="metric-row"><span>空值</span><span>报告字段缺失时显示「—」或“缺失”，不显示为 0 或通过</span></div>
                </Card>
              </Col>
            </Row>
          </SectionDisclosure>
        </div>
      )}
    </div>
  );
}