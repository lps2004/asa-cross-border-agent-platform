import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, Button, Card, Col, Empty, Form, Grid, Input, Modal, Radio, Row, Select, Table, Tag, Typography } from "antd";
import { ExclamationCircleOutlined, PlusOutlined, ReloadOutlined, SearchOutlined, SwapOutlined } from "@ant-design/icons";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api, checkReady, fmtTime, formatError, identityScope, loadIdentity } from "../api/client";
import {
  analysisQuestionFeedback,
  analysisSceneGuide,
  analysisStatusDisplay,
  modeLabel,
  renderSceneExample,
  sceneLabel,
} from "../presentation";
import type { SceneExample } from "../presentation";

const SCENES = [
  { value: "REPLENISHMENT", label: "补货建议" },
  { value: "REPLENISHMENT_PLAN", label: "补货规划" },
  { value: "FULFILLMENT", label: "履约风险" },
  { value: "VOC", label: "客户之声" },
  { value: "CONTRIBUTION", label: "经营贡献" },
  { value: "COMPETITOR_DIFF", label: "竞品差异" },
  { value: "PRODUCT_SELECTION", label: "选品评估" },
  { value: "JOINT", label: "联合分析" },
  { value: "KNOWLEDGE", label: "知识问答" },
  { value: "GRAPH", label: "图关系查询" },
];

const ACTIVE_STATUS = new Set(["QUEUED", "PLANNING", "RUNNING", "IN_PROGRESS"]);

export default function AnalysisPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const identity = loadIdentity()!;
  const screens = Grid.useBreakpoint();
  const compactTable = screens.sm === false;
  const [form] = Form.useForm();
  const [searchParams] = useSearchParams();
  const queryScene = searchParams.get("scene");
  const queryWarehouse = searchParams.get("warehouse_id")?.trim() ?? "";
  const initialScene = SCENES.some((item) => item.value === queryScene) ? (queryScene as string) : "REPLENISHMENT";
  const initialWarehouse = queryWarehouse || identity.warehouse_id || "WH-US-01";
  const scene = Form.useWatch("scene", form);
  const watchedWarehouse = Form.useWatch("warehouse_id", form);
  const watchedQuestion = Form.useWatch("question", form);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [submitted, setSubmitted] = useState<{ analysis_id: string; run_id: string } | null>(null);
  const [sceneFilter, setSceneFilter] = useState("ALL");
  const [statusFilter, setStatusFilter] = useState("ALL");
  const [keyword, setKeyword] = useState("");
  const [taskPage, setTaskPage] = useState(1);

  const activeScene = scene ?? initialScene;
  const activeGuide = analysisSceneGuide(activeScene);
  const exampleWarehouse = watchedWarehouse || initialWarehouse;
  const questionFeedback = analysisQuestionFeedback(activeScene, watchedQuestion);

  useEffect(() => {
    if (queryScene && SCENES.some((item) => item.value === queryScene)) {
      form.setFieldsValue({
        scene: queryScene,
        ...(queryWarehouse ? { warehouse_id: queryWarehouse } : {}),
      });
    }
  }, [queryScene, queryWarehouse, form]);

  const applyExample = (example: SceneExample) => {
    const rendered = renderSceneExample(example, exampleWarehouse);
    form.setFieldsValue({
      question: rendered.question,
      ...(activeScene === "KNOWLEDGE" ? { knowledge_query: rendered.knowledgeQuery ?? "" } : {}),
    });
    setSubmitError(null);
  };

  const ready = useQuery({
    queryKey: ["ready", ...identityScope(identity)],
    queryFn: () => checkReady(identity),
    retry: false,
  });
  const runtimeMode = ready.data?.model_mode;
  useEffect(() => {
    if (runtimeMode && ["rule", "scripted", "live"].includes(runtimeMode)) {
      form.setFieldValue("mode", runtimeMode);
    }
  }, [runtimeMode, form]);

  const list = useQuery({
    queryKey: ["analyses", ...identityScope(identity)],
    queryFn: () => api.analyses(80),
    refetchInterval: (query) => {
      const items = query.state.data?.items ?? [];
      return items.some((it) => ACTIVE_STATUS.has(it.status)) ? 3000 : 15000;
    },
  });

  const submit = useMutation({
    mutationFn: (values: Record<string, unknown>) => api.submitAnalysis(values),
    onSuccess: (data) => {
      setSubmitError(null);
      setSubmitted({ analysis_id: data.analysis_id, run_id: data.run_id });
      queryClient.invalidateQueries({ queryKey: ["analyses"] });
      navigate(`/analysis/${encodeURIComponent(data.analysis_id)}`);
    },
    onError: (err) => setSubmitError(formatError(err)),
  });

  const onFinish = (values: {
    question: string; scene: string; warehouse_id: string; sku_ids?: string[]; mode: "rule" | "scripted" | "live"; knowledge_query?: string;
  }) => {
    const body: Record<string, unknown> = {
      question: values.question.trim(),
      scene: values.scene,
      warehouse_id: values.warehouse_id.trim(),
      sku_ids: values.sku_ids ?? [],
      mode: values.mode,
    };
    if (values.scene === "KNOWLEDGE") {
      const knowledgeQuery = values.knowledge_query?.trim() || values.question.trim();
      if (knowledgeQuery) body.knowledge_query = knowledgeQuery;
    }
    const feedback = analysisQuestionFeedback(values.scene, values.question.trim());
    const doSubmit = () => submit.mutate(body);
    if (feedback) {
      Modal.confirm({
        title: feedback.title,
        content: feedback.detail,
        okText: "仍然提交",
        cancelText: "返回修改",
        onOk: doSubmit,
      });
      return;
    }
    doSubmit();
  };

  const columns = [
    {
      title: "分析 ID", dataIndex: "analysis_id", width: 196, responsive: ["sm"],
      render: (id: string, row: { plan_version?: number; mode?: string; effective_mode?: string | null }) => (
        <div>
          <Link className="mono" to={`/analysis/${encodeURIComponent(id)}`}>{id}</Link>
          <div className="identity-meta">
            {row.plan_version !== undefined ? `计划 v${row.plan_version}` : "计划"} · {modeLabel(row.effective_mode || row.mode)}
            {row.mode === "live" && row.effective_mode && row.effective_mode !== "live" ? "（已降级）" : ""}
          </div>
        </div>
      ),
    },
    {
      title: "场景", dataIndex: "scene", width: 88,
      render: (s: string | null | undefined) => <span title={s ?? undefined}>{sceneLabel(s)}</span>,
    },
    {
      title: "状态", dataIndex: "status", width: 76,
      render: (s: string) => { const meta = analysisStatusDisplay(s); return <Tag color={meta.color}>{meta.label}</Tag>; },
    },
    {
      title: "问题", dataIndex: "question", ellipsis: true,
      render: (question: string, row: { analysis_id: string }) => (
        compactTable
          ? <Link className="analysis-question-link" to={`/analysis/${encodeURIComponent(row.analysis_id)}`}>{question}</Link>
          : question
      ),
    },
    { title: "创建时间", dataIndex: "created_at", width: 124, responsive: ["md"], render: (t: string) => <span className="mono">{fmtTime(t)}</span> },
  ];

  const taskItems = useMemo(() => list.data?.items ?? [], [list.data]);
  const filteredItems = useMemo(() => {
    const needle = keyword.trim().toLowerCase();
    return taskItems.filter((item) => {
      if (sceneFilter !== "ALL" && (item.scene ?? "") !== sceneFilter) return false;
      if (statusFilter !== "ALL" && item.status !== statusFilter) return false;
      if (!needle) return true;
      return `${item.question} ${item.analysis_id}`.toLowerCase().includes(needle);
    });
  }, [taskItems, sceneFilter, statusFilter, keyword]);
  const hasTaskFilter = sceneFilter !== "ALL" || statusFilter !== "ALL" || keyword.trim() !== "";
  const sceneFilterOptions = useMemo(() => [
    { value: "ALL", label: "全部场景" },
    ...SCENES.map((item) => ({
      value: item.value,
      label: `${item.label}（${taskItems.filter((task) => task.scene === item.value).length}）`,
    })),
  ], [taskItems]);
  const statusFilterOptions = useMemo(() => {
    const counts = new Map<string, number>();
    taskItems.forEach((task) => counts.set(task.status, (counts.get(task.status) ?? 0) + 1));
    return [
      { value: "ALL", label: "全部状态" },
      ...Array.from(counts.entries()).map(([status, count]) => ({
        value: status,
        label: `${analysisStatusDisplay(status).label}（${count}）`,
      })),
    ];
  }, [taskItems]);
  const resetTaskFilters = () => {
    setSceneFilter("ALL");
    setStatusFilter("ALL");
    setKeyword("");
    setTaskPage(1);
  };

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">经营问答</h1>
          <div className="page-subtitle">提交分析任务，多 Agent 在共享预算内并行协作；结果以已完成 / 已降级 / 已阻断 / 失败如实呈现。</div>
        </div>
      </div>

      <Row gutter={16}>
        <Col xs={24} xl={9}>
          <Card size="small" title="提交新分析" style={{ marginBottom: 16 }}>
            <Form
              form={form}
              layout="vertical"
              initialValues={{
                scene: initialScene,
                warehouse_id: initialWarehouse,
                sku_ids: [],
                mode: "rule",
              }}
              onFinish={onFinish}
              onKeyDown={(event) => {
                const target = event.target as HTMLElement;
                if (event.key === "Enter" && target.closest(".ant-select")) {
                  event.preventDefault();
                }
              }}
            >
              <Row gutter={12}>
                <Col xs={24} sm={14}>
                  <Form.Item
                    name="scene"
                    label="场景"
                    rules={[{ required: true }]}
                    extra="不同场景能回答的问题不同，下方会给出对应示例。"
                  >
                    <Select options={SCENES} listHeight={400} />
                  </Form.Item>
                </Col>
                <Col xs={24} sm={10}>
                  <Form.Item name="warehouse_id" label="仓库" rules={[{ required: true }]}>
                    <Input placeholder="WH-US-01" />
                  </Form.Item>
                </Col>
              </Row>

              <section className="scene-guide" aria-labelledby="scene-guide-title">
                <div className="scene-guide-head">
                  <h2 id="scene-guide-title" className="scene-guide-title">「{sceneLabel(activeScene)}」能回答什么</h2>
                  <span className="scene-guide-hint">点按示例填入</span>
                </div>
                <p className="scene-guide-summary">{activeGuide.summary}</p>
                <ul className="scene-guide-examples" aria-label="示例问题">
                  {activeGuide.examples.map((example, index) => {
                    const rendered = renderSceneExample(example, exampleWarehouse);
                    return (
                      <li key={index}>
                        <button
                          type="button"
                          className="scene-example-btn"
                          aria-label={`填入示例：${rendered.question}`}
                          onClick={() => applyExample(example)}
                        >
                          <span className="scene-example-text">{rendered.question}</span>
                          <span className="scene-example-hint" aria-hidden="true">填入</span>
                        </button>
                      </li>
                    );
                  })}
                </ul>
                <p className="scene-guide-tip">{activeGuide.tip}</p>
              </section>

              {activeScene === "REPLENISHMENT_PLAN" && (
                <Alert
                  type="info"
                  showIcon
                  className="mb-12"
                  message="补货规划为只读分析"
                  description="严格采用 SP-2027-04-v5 工作台正建议并叠加供应商履约风险；不改写补货数量，不冻结变更，不审批、不执行。"
                />
              )}

              {activeScene === "PRODUCT_SELECTION" && (
                <Alert
                  type="info"
                  showIcon
                  className="mb-12"
                  message="选品评估为只读分析"
                  description="基于仓库内合成演示市场快照（非真实抓取），只按固定权重给出候选档位与数据缺口；只给建议，不改价、不上架、不下架、不补货、不审批、不执行。"
                />
              )}

              {activeScene === "COMPETITOR_DIFF" && (
                <Alert
                  type="info"
                  showIcon
                  className="mb-12"
                  message="竞品差异为只读分析"
                  description="基于仓库内合成演示市场快照与自有卖点档案（非真实抓取，不含真实竞品内部信息）；低置信度匹配暂缓计入对比，全部建议需人工确认，不自动改价、上架、下架、补货、审批或执行。"
                />
              )}

              <Form.Item
                name="question"
                label="经营问题"
                rules={[{ required: true, message: "请输入问题" }]}
              >
                <Input.TextArea rows={3} placeholder={activeGuide.placeholder} maxLength={1000} showCount />
              </Form.Item>

              {questionFeedback && (
                <div className="scene-feedback" role="status">
                  <div className="scene-feedback-head">
                    <ExclamationCircleOutlined className="scene-feedback-icon" aria-hidden="true" />
                    <span className="scene-feedback-title">{questionFeedback.title}</span>
                  </div>
                  <p className="scene-feedback-detail">{questionFeedback.detail}</p>
                  {questionFeedback.code === "OTHER_SCENE" && questionFeedback.suggestedScene ? (
                    <button
                      type="button"
                      className="scene-feedback-action"
                      onClick={() => form.setFieldValue("scene", questionFeedback.suggestedScene)}
                    >
                      <SwapOutlined aria-hidden="true" />
                      切换到「{sceneLabel(questionFeedback.suggestedScene)}」
                    </button>
                  ) : (
                    <button
                      type="button"
                      className="scene-feedback-action"
                      onClick={() => applyExample(activeGuide.examples[0])}
                    >
                      填入示例
                    </button>
                  )}
                </div>
              )}

              {scene === "KNOWLEDGE" && (
                <Form.Item name="knowledge_query" label="知识检索词（可选，默认使用问题本身）">
                  <Input placeholder="例如：退货政策 / 补货策略 安全库存 预算" />
                </Form.Item>
              )}
              {submitError && <Alert type="error" showIcon message={submitError} className="mb-12" />}
              {submitted && (
                <Alert
                  type="success"
                  showIcon
                  className="mb-12"
                  message="已提交，正在跳转…"
                  description={<span className="mono">analysis {submitted.analysis_id} · run {submitted.run_id}</span>}
                />
              )}
              <Button type="primary" htmlType="submit" block loading={submit.isPending} icon={<PlusOutlined />}>
                提交分析{runtimeMode === "live" ? "（模型模式）" : ""}
              </Button>
              <details className="section-disclosure analysis-advanced">
                <summary>
                  <span className="section-disclosure-heading">
                    <span className="section-disclosure-title">高级选项</span>
                    <span className="section-disclosure-meta">SKU 范围、执行模式</span>
                  </span>
                  <span className="section-disclosure-chevron" aria-hidden="true" />
                </summary>
                <div className="section-disclosure-body">
                  <Form.Item name="sku_ids" label="SKU（可留空自动选范围）" extra="输入 SKU 回车添加，例如 SKU-1001">
                    <Select mode="tags" tokenSeparators={[",", " "]} placeholder="SKU-1001" open={false} />
                  </Form.Item>
                  <Form.Item
                    name="mode"
                    label="执行模式"
                    extra={(
                      <div>
                        <div>当前运行环境为「{runtimeMode ? modeLabel(runtimeMode) : "探测中"}」，执行模式由管理员配置。</div>
                        <div>模型模式（NVIDIA）：由受控多 Agent 调用 NVIDIA NIM 生成结构化解读并审校；失败时自动降级为规则结果。</div>
                        <details className="tech-details">
                          <summary>技术说明</summary>
                          <div>执行模式必须与 Runtime 的 ASA_MODEL_MODE 一致；切换需以 ASA_MODEL_MODE=rule、scripted 或 live 重启 Runtime。</div>
                        </details>
                      </div>
                    )}
                  >
                    <Radio.Group>
                      <Radio.Button value="rule" disabled={Boolean(runtimeMode) && runtimeMode !== "rule"}>规则模式</Radio.Button>
                      <Radio.Button value="scripted" disabled={Boolean(runtimeMode) && runtimeMode !== "scripted"}>脚本模式</Radio.Button>
                      <Radio.Button value="live" disabled={Boolean(runtimeMode) && runtimeMode !== "live"}>模型模式（NVIDIA）</Radio.Button>
                    </Radio.Group>
                  </Form.Item>
                </div>
              </details>
              <Typography.Paragraph type="secondary" className="mt-8" style={{ marginBottom: 0, fontSize: 12 }}>
                当前身份 {identity.user_id} · 仓库范围 {identity.warehouse_id ?? "租户内不限"}。超出范围将被服务端 403 拒绝。
              </Typography.Paragraph>
            </Form>
          </Card>
        </Col>
        <Col xs={24} xl={15}>
          <Card
            size="small"
            title={`我的分析任务（${list.data?.total ?? 0}）`}
            extra={<Button size="small" icon={<ReloadOutlined />} onClick={() => list.refetch()} loading={list.isFetching}>刷新</Button>}
          >
            {list.isError && <Alert type="error" showIcon message={formatError(list.error)} className="mb-12" />}
            <div className="analysis-filters" role="search" aria-label="筛选分析任务">
              <Input
                className="analysis-filter-search"
                allowClear
                prefix={<SearchOutlined aria-hidden="true" />}
                placeholder="搜索问题或分析 ID"
                aria-label="搜索分析任务"
                value={keyword}
                onChange={(event) => { setKeyword(event.target.value); setTaskPage(1); }}
              />
              <Select
                className="analysis-filter-select"
                aria-label="按场景筛选"
                value={sceneFilter}
                options={sceneFilterOptions}
                onChange={(value) => { setSceneFilter(value); setTaskPage(1); }}
              />
              <Select
                className="analysis-filter-select"
                aria-label="按状态筛选"
                value={statusFilter}
                options={statusFilterOptions}
                onChange={(value) => { setStatusFilter(value); setTaskPage(1); }}
              />
              {hasTaskFilter && (
                <Button size="small" type="link" onClick={resetTaskFilters}>清除筛选</Button>
              )}
              {hasTaskFilter && (
                <div className="analysis-filter-count" role="status">
                  显示 {filteredItems.length} / {taskItems.length} 条已载入任务
                </div>
              )}
            </div>
            <Table
              className="analysis-table"
              rowKey="analysis_id"
              size="small"
              loading={list.isLoading}
              dataSource={filteredItems}
              columns={columns as never}
              pagination={{ current: taskPage, pageSize: 10, showSizeChanger: false, onChange: setTaskPage }}
              scroll={compactTable ? undefined : { x: 660 }}
              onRow={(record) => ({
                tabIndex: 0,
                "aria-label": `查看分析 ${record.analysis_id}：${record.question}`,
                onClick: (event) => {
                  if ((event.target as HTMLElement).closest("a, button, input, summary")) return;
                  navigate(`/analysis/${encodeURIComponent(record.analysis_id)}`);
                },
                onKeyDown: (event) => {
                  if (event.key !== "Enter") return;
                  if ((event.target as HTMLElement).closest("a, button, input, summary")) return;
                  navigate(`/analysis/${encodeURIComponent(record.analysis_id)}`);
                },
              })}
              locale={{
                emptyText: hasTaskFilter ? (
                  <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="没有符合筛选条件的任务">
                    <Button size="small" onClick={resetTaskFilters}>清除筛选</Button>
                  </Empty>
                ) : (
                  <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="还没有分析任务。填写左侧经营问题并提交，即可查看协作过程与报告。" />
                ),
              }}
            />
          </Card>
        </Col>
      </Row>
    </div>
  );
}