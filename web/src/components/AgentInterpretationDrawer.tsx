import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, Button, Drawer, Grid, Space, Spin, Tag } from "antd";
import { ExportOutlined } from "@ant-design/icons";
import { useNavigate } from "react-router-dom";
import { api, checkReady, formatError, identityScope, loadIdentity } from "../api/client";
import type { AnalysisReport, Citation } from "../api/types";
import {
  analysisSceneGuide,
  analysisStatusDisplay,
  citationSourceTypeLabel,
  degradedReasonLabel,
  interpretationModeDisplay,
  nodeStatusDisplay,
  renderSceneExample,
  reportBusinessText,
  roleLabel,
  sceneLabel,
} from "../presentation";
import {
  competitorDecisionCards,
  extractInterpretation,
  knowledgeAnswer,
  selectionDecisionCards,
  type CompetitorDecisionCard,
  type InterpretationView,
  type SelectionDecisionCard,
} from "../interpretation";

const TERMINAL = new Set(["COMPLETED", "DEGRADED", "BLOCKED", "FAILED"]);

// The submit endpoint returns before the background worker persists the analysis row;
// an immediate first poll can briefly return 404. Treat it as "still preparing", not a failure.
function isPreparingAnalysisError(error: unknown): boolean {
  if (!error || typeof error !== "object") return false;
  const candidate = error as { status?: unknown; code?: unknown };
  return candidate.status === 404 && candidate.code === "OBJECT_NOT_FOUND";
}

export type AgentInterpretScene = "PRODUCT_SELECTION" | "COMPETITOR_DIFF";

interface AgentInterpretationDrawerProps {
  open: boolean;
  scene: AgentInterpretScene;
  warehouseId: string;
  onClose: () => void;
}

function citationSourceType(item: Citation | string): string {
  if (typeof item === "string") return item.split(":")[0] || "other";
  if (item && typeof item === "object") {
    return String(item.source_type ?? item.type ?? "other");
  }
  return "other";
}

function CitationSummary({ report }: { report: AnalysisReport }) {
  const counts = new Map<string, number>();
  (report.citations ?? []).forEach((item) => {
    const type = citationSourceType(item as Citation | string);
    counts.set(type, (counts.get(type) ?? 0) + 1);
  });
  const groups = Array.from(counts.entries()).sort((a, b) => b[1] - a[1]);
  return (
    <div className="drawer-section">
      <div className="section-label">引用来源摘要</div>
      <p className="identity-meta agent-interpret-citation-meta">
        共 {report.citations?.length ?? 0} 条引用 · {groups.length} 种来源；完整引用与证据明细见完整分析报告。
      </p>
      <Space size={6} wrap className="agent-interpret-citation-tags">
        {groups.map(([type, count]) => (
          <Tag key={type} color="geekblue">{citationSourceTypeLabel(type)} {count} 条</Tag>
        ))}
      </Space>
    </div>
  );
}

function SelectionCards({ cards }: { cards: SelectionDecisionCard[] }) {
  return (
    <section className="drawer-section agent-interpret-cards" aria-label="选品决策卡片">
      <div className="section-label">选品决策卡片（{cards.length}）</div>
      <div className="agent-decision-card-list">
        {cards.map((card) => (
          <article className="agent-decision-card" key={card.offerId}>
            <div className="agent-decision-card-head">
              <strong className="agent-decision-card-title">{card.offerId}</strong>
              <Tag color={card.recommendationColor}>{card.recommendationLabel}</Tag>
              {card.matchedSkuId && <Tag>匹配 {card.matchedSkuId}</Tag>}
            </div>
            <div className="agent-decision-block">
              <div className="agent-decision-label">为什么这样推荐 / 不推荐</div>
              {card.why.length > 0 ? (
                <ul className="agent-decision-list">
                  {card.why.map((item, idx) => <li key={idx}>{reportBusinessText(item)}</li>)}
                </ul>
              ) : <p className="identity-meta">暂无补充说明</p>}
            </div>
            {card.risks.length > 0 && (
              <div className="agent-decision-block">
                <div className="agent-decision-label">风险与数据缺口</div>
                <ul className="agent-decision-list">
                  {card.risks.map((item, idx) => <li key={idx}>{reportBusinessText(item)}</li>)}
                </ul>
              </div>
            )}
            {card.nextSteps.length > 0 && (
              <div className="agent-decision-block">
                <div className="agent-decision-label">下一步建议</div>
                <ul className="agent-decision-list">
                  {card.nextSteps.map((item, idx) => <li key={idx}>{reportBusinessText(item)}</li>)}
                </ul>
              </div>
            )}
            <div className="identity-meta">证据引用 {card.evidenceRefs.length} 条 · 只读建议，不自动改价或上架</div>
          </article>
        ))}
      </div>
    </section>
  );
}

function CompetitorCards({ cards }: { cards: CompetitorDecisionCard[] }) {
  return (
    <section className="drawer-section agent-interpret-cards" aria-label="竞品决策卡片">
      <div className="section-label">竞品决策卡片（{cards.length}）</div>
      <div className="agent-decision-card-list">
        {cards.map((card) => (
          <article className="agent-decision-card" key={card.skuId}>
            <div className="agent-decision-card-head">
              <strong className="agent-decision-card-title">{card.skuId}</strong>
              <Tag color={card.positioningColor}>{card.positioningLabel}</Tag>
            </div>
            {card.headline && <p className="agent-decision-headline">{reportBusinessText(card.headline)}</p>}
            <div className="agent-decision-diff-grid">
              <div className="agent-decision-block">
                <div className="agent-decision-label">价格差异</div>
                <p>{reportBusinessText(card.priceDiff) || "—"}</p>
              </div>
              <div className="agent-decision-block">
                <div className="agent-decision-label">口碑与评论基线</div>
                <p>{reportBusinessText(card.reviewDiff) || "—"}</p>
              </div>
              <div className="agent-decision-block">
                <div className="agent-decision-label">卖点差异</div>
                <p>{reportBusinessText(card.sellingPointDiff) || "—"}</p>
              </div>
            </div>
            <div className="agent-decision-block">
              <div className="agent-decision-label">调整建议（{card.adjustments.length}）</div>
              <ul className="agent-adjustment-list">
                {card.adjustments.map((adj) => (
                  <li key={adj.suggestionCode} className="agent-adjustment-item">
                    <div className="agent-adjustment-head">
                      <strong>{adj.suggestionLabel}</strong>
                      <Tag color={adj.priorityColor}>{adj.priorityLabel}</Tag>
                      {adj.requiresManualConfirmation && <Tag color="orange">需人工确认</Tag>}
                    </div>
                    {adj.title && <div className="agent-adjustment-title">{reportBusinessText(adj.title)}</div>}
                    <div className="agent-adjustment-detail">{reportBusinessText(adj.detail)}</div>
                    <div className="identity-meta">证据引用 {adj.evidenceRefs.length} 条</div>
                  </li>
                ))}
              </ul>
            </div>
            <div className="identity-meta">证据引用 {card.evidenceRefs.length} 条 · 全部建议需人工确认，不自动执行</div>
          </article>
        ))}
      </div>
    </section>
  );
}

function StructuredInterpretation({ view }: { view: InterpretationView }) {
  const selections = selectionDecisionCards(view);
  const competitors = competitorDecisionCards(view);
  const knowledge = knowledgeAnswer(view);
  const hasCards = selections.length > 0 || competitors.length > 0;
  return (
    <div className="agent-interpret-structured">
      {selections.length > 0 && <SelectionCards cards={selections} />}
      {competitors.length > 0 && <CompetitorCards cards={competitors} />}
      {knowledge && (
        <section className="drawer-section agent-interpret-answer" aria-label="知识问答回答">
          <div className="section-label">知识库回答</div>
          <p className="agent-interpret-summary">{reportBusinessText(knowledge.answer)}</p>
          {knowledge.usedCitations.length > 0 && (
            <div className="gap-8">
              <span className="identity-meta">引用片段：</span>
              {knowledge.usedCitations.map((ref) => <Tag key={ref} className="mono">{ref}</Tag>)}
            </div>
          )}
        </section>
      )}
      {!hasCards && !knowledge && (
        <>
          {view.summary && (
            <div className="drawer-section">
              <div className="section-label">解读摘要</div>
              <p className="agent-interpret-summary">{reportBusinessText(view.summary)}</p>
            </div>
          )}
          {view.keyPoints.length > 0 && (
            <div className="drawer-section">
              <div className="section-label">关键要点</div>
              <ul className="agent-interpret-fact-list">
                {view.keyPoints.map((point, idx) => (
                  <li key={idx}>{reportBusinessText(point.text)}</li>
                ))}
              </ul>
            </div>
          )}
          {view.recommendations.length > 0 && (
            <div className="drawer-section">
              <div className="section-label">建议</div>
              <ul className="agent-interpret-fact-list">
                {view.recommendations.map((point, idx) => (
                  <li key={idx}>{reportBusinessText(point.text)}</li>
                ))}
              </ul>
            </div>
          )}
        </>
      )}
      {hasCards && view.summary && (
        <div className="drawer-section">
          <div className="section-label">综合解读</div>
          <p className="agent-interpret-summary">{reportBusinessText(view.summary)}</p>
        </div>
      )}
      {view.caveats.length > 0 && (
        <div className="agent-interpret-limits">
          <div className="section-label">限制说明</div>
          <ul>
            {view.caveats.map((item, idx) => <li key={idx}>{reportBusinessText(item)}</li>)}
          </ul>
        </div>
      )}
    </div>
  );
}

function RuleReportBody({
  report,
  collapsible = false,
}: {
  report: AnalysisReport;
  collapsible?: boolean;
}) {
  const payload = (report.report.payload ?? {}) as Record<string, unknown>;
  const summary = report.report.summary || (typeof payload.summary === "string" ? payload.summary : "");
  const claims = report.claims ?? [];
  const facts = claims.filter((claim) => claim.claim_type === "FACT");
  const hypotheses = claims.filter((claim) => claim.claim_type === "HYPOTHESIS");
  const limitations = claims.filter((claim) => claim.claim_type === "LIMITATION");
  const fallbackFacts = facts.length === 0 && Array.isArray(payload.facts)
    ? (payload.facts as unknown[]).map((item) => String(item)).filter(Boolean)
    : [];
  const factCount = facts.length || fallbackFacts.length;

  const content = (
    <div className={collapsible ? "agent-interpret-rule-collapsible" : "agent-interpret-rule"}>
      {summary && (
        <div className="drawer-section">
          <div className="section-label">报告摘要</div>
          <p className="agent-interpret-summary">{reportBusinessText(summary)}</p>
        </div>
      )}
      {factCount > 0 && (
        <div className="drawer-section">
          <div className="section-label">关键事实（{factCount}）</div>
          <ul className="agent-interpret-fact-list">
            {facts.length > 0
              ? facts.map((claim) => (
                <li key={claim.claim_id}>{reportBusinessText(claim.claim_text)}</li>
              ))
              : fallbackFacts.map((fact, index) => (
                <li key={`${index}-${fact.slice(0, 16)}`}>{reportBusinessText(fact)}</li>
              ))}
          </ul>
        </div>
      )}
      {limitations.length > 0 && (
        <div className="agent-interpret-limits">
          <div className="section-label">限制说明（{limitations.length}）</div>
          <ul>
            {limitations.map((claim) => (
              <li key={claim.claim_id}>{reportBusinessText(claim.claim_text)}</li>
            ))}
          </ul>
        </div>
      )}
      {hypotheses.length > 0 && (
        <details className="section-disclosure agent-interpret-hypotheses">
          <summary>
            <span className="section-disclosure-heading">
              <span className="section-disclosure-title">待验证假设</span>
              <span className="section-disclosure-meta">共 {hypotheses.length} 条</span>
            </span>
            <span className="section-disclosure-chevron" aria-hidden="true" />
          </summary>
          <div className="section-disclosure-body">
            <ul className="agent-interpret-detail-list">
              {hypotheses.map((claim) => (
                <li key={claim.claim_id}>{reportBusinessText(claim.claim_text)}</li>
              ))}
            </ul>
          </div>
        </details>
      )}
    </div>
  );

  if (!collapsible) return content;
  return (
    <details className="section-disclosure agent-interpret-rule-disclosure">
      <summary>
        <span className="section-disclosure-heading">
          <span className="section-disclosure-title">规则报告摘要与关键事实</span>
          <span className="section-disclosure-meta">摘要 · {factCount} 条事实 · {limitations.length} 条限制</span>
        </span>
        <span className="section-disclosure-chevron" aria-hidden="true" />
      </summary>
      <div className="section-disclosure-body">{content}</div>
    </details>
  );
}

function InterpretationReportBody({ report }: { report: AnalysisReport }) {
  const payload = (report.report.payload ?? {}) as Record<string, unknown>;
  const interpretation = extractInterpretation(payload);
  const modeMeta = interpretationModeDisplay(report.task_status, payload.interpretation);
  const title = interpretation?.headline
    || (typeof payload.title === "string" ? payload.title : "");
  const statusMeta = analysisStatusDisplay(report.task_status);
  const showStructured = Boolean(interpretation && modeMeta.mode !== "rule");

  return (
    <div className="agent-interpret-report">
      <div className="agent-interpret-report-head">
        {title && <h3 className="agent-interpret-report-title">{reportBusinessText(title)}</h3>}
        <Tag color={statusMeta.color}>{statusMeta.label}</Tag>
      </div>
      <div className="agent-interpret-mode-row">
        <Tag color={modeMeta.color}>{modeMeta.label}</Tag>
        <span className="identity-meta">{modeMeta.note}</span>
      </div>
      {report.task_status === "DEGRADED" && detailReasonNote(report) && (
        <Alert
          type="warning"
          showIcon
          className="agent-interpret-status-alert"
          message="模型解读已降级，以下为规则结果"
          description={detailReasonNote(report)}
        />
      )}

      {showStructured && interpretation ? (
        <>
          <StructuredInterpretation view={interpretation} />
          <RuleReportBody report={report} collapsible />
        </>
      ) : (
        <RuleReportBody report={report} />
      )}

      <CitationSummary report={report} />

      <p className="identity-meta agent-interpret-footnote">
        本解读基于当前视图同一份演示数据，只读展示，不自动改价、上架、下架、补货、审批或执行。
      </p>
    </div>
  );
}

function detailReasonNote(report: AnalysisReport): string {
  const payload = (report.report.payload ?? {}) as Record<string, unknown>;
  const raw = typeof payload.degraded_reason === "string" ? payload.degraded_reason : "";
  return degradedReasonLabel(raw || "DEGRADED");
}

export default function AgentInterpretationDrawer({
  open,
  scene,
  warehouseId,
  onClose,
}: AgentInterpretationDrawerProps) {
  const identity = loadIdentity()!;
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const screens = Grid.useBreakpoint();
  const drawerWidth = screens.md === false ? "100%" : 680;
  const question = useMemo(
    () => renderSceneExample(analysisSceneGuide(scene).examples[0], warehouseId).question,
    [scene, warehouseId],
  );
  const [analysisId, setAnalysisId] = useState<string | null>(null);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const sessionRef = useRef(0);
  const submittedRef = useRef(false);
  const wasOpenRef = useRef(false);

  useEffect(() => {
    if (open && !wasOpenRef.current) {
      sessionRef.current += 1;
      setAnalysisId(null);
      setSubmitError(null);
      submittedRef.current = false;
    }
    if (!open) sessionRef.current += 1;
    wasOpenRef.current = open;
  }, [open]);

  const ready = useQuery({
    queryKey: ["ready", ...identityScope(identity)],
    queryFn: () => checkReady(identity),
    enabled: open,
    retry: false,
  });
  const runtimeMode = ready.data?.model_mode === "live"
    ? "live"
    : (ready.data?.model_mode === "scripted" ? "scripted" : "rule");

  const { mutate: submitAnalysis } = useMutation({
    mutationFn: (body: Record<string, unknown>) => api.submitAnalysis(body),
  });

  const startSubmit = useCallback(() => {
    if (submittedRef.current) return;
    submittedRef.current = true;
    setSubmitError(null);
    const session = sessionRef.current;
    submitAnalysis(
      {
        question,
        scene,
        warehouse_id: warehouseId.trim(),
        sku_ids: [],
        mode: runtimeMode,
      },
      {
        onSuccess: (data) => {
          if (sessionRef.current !== session) return;
          setAnalysisId(data.analysis_id);
          void queryClient.invalidateQueries({ queryKey: ["analyses"] });
        },
        onError: (err) => {
          if (sessionRef.current !== session) return;
          submittedRef.current = false;
          setSubmitError(formatError(err));
        },
      },
    );
  }, [queryClient, question, runtimeMode, scene, submitAnalysis, warehouseId]);

  useEffect(() => {
    if (!open || submittedRef.current || ready.isLoading) return;
    startSubmit();
  }, [open, ready.isLoading, startSubmit]);

  const detail = useQuery({
    queryKey: ["agent-interpret-detail", ...identityScope(identity), analysisId],
    queryFn: () => api.analysis(analysisId as string),
    enabled: open && Boolean(analysisId),
    retry: (failureCount, error) => isPreparingAnalysisError(error) && failureCount < 8,
    retryDelay: 700,
    refetchInterval: (query) => {
      const current = query.state.data?.status;
      return current && TERMINAL.has(current) ? false : 1000;
    },
  });

  const status = detail.data?.status;
  const terminal = Boolean(status && TERMINAL.has(status));
  const hasReport = Boolean(detail.data?.report_id);
  const report = useQuery({
    queryKey: ["agent-interpret-report", ...identityScope(identity), analysisId, detail.data?.report_id],
    queryFn: () => api.report(analysisId as string),
    enabled: open && Boolean(analysisId) && hasReport,
    retry: false,
  });

  const retrySubmit = () => {
    submittedRef.current = false;
    sessionRef.current += 1;
    setAnalysisId(null);
    setSubmitError(null);
    startSubmit();
  };

  const openFullReport = () => {
    if (!analysisId) return;
    onClose();
    navigate(`/analysis/${encodeURIComponent(analysisId)}`);
  };

  const statusMeta = analysisStatusDisplay(status ?? (analysisId ? undefined : "QUEUED"));
  const nodes = detail.data?.nodes ?? [];

  return (
    <Drawer
      open={open}
      onClose={onClose}
      width={drawerWidth}
      rootClassName="agent-interpret-drawer"
      title={`Agent 解读 · ${sceneLabel(scene)}`}
      afterOpenChange={(visible) => {
        if (!visible) {
          setAnalysisId(null);
          setSubmitError(null);
          submittedRef.current = false;
        }
      }}
      footer={analysisId ? (
        <div className="agent-interpret-footer">
          <span className="identity-meta">关闭后仍停留在当前页签</span>
          <Button type="link" icon={<ExportOutlined />} onClick={openFullReport}>
            打开完整分析报告
          </Button>
        </div>
      ) : undefined}
    >
      <div className="agent-interpret-context">
        <div className="section-label">本次解读的问题</div>
        <p className="agent-interpret-question">{question}</p>
        <Space size={6} wrap>
          <Tag>{warehouseId}</Tag>
          <Tag>{sceneLabel(scene)}</Tag>
          <Tag color="blue">只读</Tag>
          {ready.data?.model_mode && <Tag color={runtimeMode === "live" ? "geekblue" : "default"}>运行模式 {runtimeMode === "live" ? "模型模式（NVIDIA）" : (runtimeMode === "scripted" ? "脚本模式" : "规则模式")}</Tag>}
        </Space>
      </div>

      {submitError ? (
        <Alert
          type="error"
          showIcon
          message="解读提交失败"
          description={submitError}
          action={(
            <Space size={4} wrap>
              <Button size="small" onClick={retrySubmit}>重试</Button>
              <Button
                size="small"
                type="link"
                onClick={() => {
                  onClose();
                  navigate(`/analysis?scene=${encodeURIComponent(scene)}&warehouse_id=${encodeURIComponent(warehouseId)}`);
                }}
              >
                前往经营问答
              </Button>
            </Space>
          )}
        />
      ) : !analysisId ? (
        <div className="agent-interpret-loading" role="status" aria-live="polite">
          <Spin size="small" />
          <span>正在提交解读任务…</span>
        </div>
      ) : detail.isError ? (
        <Alert
          type="error"
          showIcon
          message="无法获取解读进度"
          description={formatError(detail.error)}
          action={<Button size="small" onClick={() => detail.refetch()}>重试</Button>}
        />
      ) : !detail.data ? (
        <div className="agent-interpret-loading" role="status" aria-live="polite">
          <Spin size="small" />
          <span>正在获取解读进度…</span>
        </div>
      ) : !terminal ? (
        <div className="agent-interpret-progress" role="status" aria-live="polite">
          <div className="agent-interpret-progress-head">
            <Spin size="small" />
            <span>正在解读中</span>
            <Tag color={statusMeta.color}>{statusMeta.label}</Tag>
          </div>
          <p className="identity-meta agent-interpret-progress-note">
            完成后会自动显示结论，无需离开当前页面。
          </p>
          {nodes.length > 0 && (
            <ul className="agent-interpret-steps" aria-label="解读步骤">
              {nodes.map((node) => {
                const meta = nodeStatusDisplay(node.status);
                return (
                  <li key={node.agent_role}>
                    <span>{roleLabel(node.agent_role, scene)}</span>
                    <Tag color={meta.color}>{meta.label}</Tag>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      ) : (
        <>
          {status === "DEGRADED" && (
            <Alert
              type="warning"
              showIcon
              className="agent-interpret-status-alert"
              message="本次解读已降级"
              description={degradedReasonLabel(detail.data.degraded_reason)}
            />
          )}
          {(status === "BLOCKED" || status === "FAILED") && (
            <Alert
              type="error"
              showIcon
              className="agent-interpret-status-alert"
              message={`本次解读未能完成（${statusMeta.label}）`}
              description={detail.data.degraded_reason || detail.data.summary || "未能生成可核验的解读报告。"}
              action={<Button size="small" onClick={retrySubmit}>重新解读</Button>}
            />
          )}
          {hasReport ? (
            report.isLoading ? (
              <div className="agent-interpret-loading" role="status" aria-live="polite">
                <Spin size="small" />
                <span>正在生成解读摘要…</span>
              </div>
            ) : report.isError ? (
              <Alert
                type="error"
                showIcon
                message="解读报告加载失败"
                description={formatError(report.error)}
                action={<Button size="small" onClick={() => report.refetch()}>重试</Button>}
              />
            ) : report.data ? (
              <InterpretationReportBody report={report.data} />
            ) : null
          ) : status !== "BLOCKED" && status !== "FAILED" ? (
            <Alert
              type="warning"
              showIcon
              message="本次解读没有生成报告"
              description="可以重新解读，或打开完整分析记录查看处理过程。"
              action={<Button size="small" onClick={retrySubmit}>重新解读</Button>}
            />
          ) : null}
        </>
      )}
    </Drawer>
  );
}
