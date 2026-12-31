import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, Button, Card, Col, Empty, Form, Input, Radio, Row, Select, Table, Tag, Typography } from "antd";
import { PlusOutlined, ReloadOutlined } from "@ant-design/icons";
import { Link, useNavigate } from "react-router-dom";
import { api, checkReady, fmtTime, formatError, identityScope, loadIdentity } from "../api/client";
import { analysisStatusDisplay, modeLabel } from "../presentation";

const SCENES = [
  { value: "REPLENISHMENT", label: "补货建议" },
  { value: "FULFILLMENT", label: "履约风险" },
  { value: "VOC", label: "客户之声" },
  { value: "CONTRIBUTION", label: "经营贡献" },
  { value: "JOINT", label: "联合分析" },
  { value: "KNOWLEDGE", label: "知识问答" },
  { value: "GRAPH", label: "图关系查询" },
];

const ACTIVE_STATUS = new Set(["QUEUED", "PLANNING", "RUNNING", "IN_PROGRESS"]);

export default function AnalysisPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const identity = loadIdentity()!;
  const [form] = Form.useForm();
  const scene = Form.useWatch("scene", form);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [submitted, setSubmitted] = useState<{ analysis_id: string; run_id: string } | null>(null);

  const ready = useQuery({
    queryKey: ["ready", ...identityScope(identity)],
    queryFn: () => checkReady(identity),
    retry: false,
  });
  const runtimeMode = ready.data?.model_mode;
  useEffect(() => {
    if (runtimeMode && ["rule", "scripted"].includes(runtimeMode)) {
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
    question: string; scene: string; warehouse_id: string; sku_ids?: string[]; mode: "rule" | "scripted"; knowledge_query?: string;
  }) => {
    const body: Record<string, unknown> = {
      question: values.question.trim(),
      scene: values.scene,
      warehouse_id: values.warehouse_id.trim(),
      sku_ids: values.sku_ids ?? [],
      mode: values.mode,
    };
    if (values.scene === "KNOWLEDGE" && values.knowledge_query?.trim()) {
      body.knowledge_query = values.knowledge_query.trim();
    }
    submit.mutate(body);
  };

  const columns = [
    {
      title: "分析 ID", dataIndex: "analysis_id", width: 190,
      render: (id: string, row: { plan_version?: number }) => (
        <div>
          <Link className="mono" to={`/analysis/${encodeURIComponent(id)}`}>{id}</Link>
          {row.plan_version !== undefined && <div className="identity-meta">计划 v{row.plan_version}</div>}
        </div>
      ),
    },
    {
      title: "状态", dataIndex: "status", width: 96,
      render: (s: string) => { const meta = analysisStatusDisplay(s); return <Tag color={meta.color}>{meta.label}</Tag>; },
    },
    { title: "模式", dataIndex: "mode", width: 78, render: (m: string) => <Tag>{modeLabel(m)}</Tag> },
    { title: "问题", dataIndex: "question", ellipsis: true },
    { title: "创建时间", dataIndex: "created_at", width: 138, render: (t: string) => <span className="mono">{fmtTime(t)}</span> },
  ];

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
                scene: "REPLENISHMENT",
                warehouse_id: identity.warehouse_id ?? "WH-US-01",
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
              <Form.Item name="question" label="经营问题" rules={[{ required: true, message: "请输入问题" }]}>
                <Input.TextArea rows={3} placeholder="例如：WH-US-01 本周哪些 SKU 需要补货？考虑预算与运输约束。" maxLength={1000} showCount />
              </Form.Item>
              <Row gutter={12}>
                <Col span={14}>
                  <Form.Item name="scene" label="场景" rules={[{ required: true }]}>
                    <Select options={SCENES} />
                  </Form.Item>
                </Col>
                <Col span={10}>
                  <Form.Item name="warehouse_id" label="仓库" rules={[{ required: true }]}>
                    <Input placeholder="WH-US-01" />
                  </Form.Item>
                </Col>
              </Row>
              <Form.Item name="sku_ids" label="SKU（可留空自动选范围）" extra="输入 SKU 回车添加，例如 SKU-1001">
                <Select mode="tags" tokenSeparators={[",", " "]} placeholder="SKU-1001" open={false} />
              </Form.Item>
              <Form.Item
                name="mode"
                label="执行模式"
                extra={(
                  <div>
                    <div>当前运行环境仅支持「{runtimeMode ? modeLabel(runtimeMode) : "探测中"}」，执行模式由管理员配置。</div>
                    <details className="tech-details">
                      <summary>技术说明</summary>
                      <div>执行模式必须与 Runtime 的 ASA_MODEL_MODE 一致；切换需以 ASA_MODEL_MODE=rule 或 scripted 重启 Runtime。</div>
                    </details>
                  </div>
                )}
              >
                <Radio.Group>
                  <Radio.Button value="rule" disabled={Boolean(runtimeMode) && runtimeMode !== "rule"}>规则模式</Radio.Button>
                  <Radio.Button value="scripted" disabled={Boolean(runtimeMode) && runtimeMode !== "scripted"}>脚本模式</Radio.Button>
                </Radio.Group>
              </Form.Item>
              {scene === "KNOWLEDGE" && (
                <Form.Item name="knowledge_query" label="知识检索词（可选）">
                  <Input placeholder="例如：补货策略 / 安全库存" />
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
                提交分析
              </Button>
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
            <Table
              rowKey="analysis_id"
              size="small"
              loading={list.isLoading}
              dataSource={list.data?.items ?? []}
              columns={columns as never}
              pagination={{ pageSize: 10, showSizeChanger: false }}
              scroll={{ x: 640 }}
              locale={{
                emptyText: (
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