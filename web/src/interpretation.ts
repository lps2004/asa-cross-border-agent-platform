import { competitorPriorityDisplay, competitorPositioningDisplay, competitorSuggestionLabel, modeLabel, selectionRecommendationDisplay } from "./presentation";

export interface InterpretationPoint {
  text: string;
  evidenceRefs: string[];
}

export interface InterpretationModelInfo {
  purpose: string;
  mode: string;
  model: string;
  revision: number;
}

export interface InterpretationView {
  scene: string;
  headline: string;
  summary: string;
  keyPoints: InterpretationPoint[];
  recommendations: InterpretationPoint[];
  caveats: string[];
  answer: string;
  usedCitations: string[];
  rawDecisionCards: Array<Record<string, unknown>>;
  model: InterpretationModelInfo | null;
}

export interface SelectionDecisionCard {
  offerId: string;
  matchedSkuId: string | null;
  recommendation: string;
  recommendationLabel: string;
  recommendationColor: string;
  why: string[];
  risks: string[];
  nextSteps: string[];
  evidenceRefs: string[];
}

export interface CompetitorAdjustmentView {
  suggestionCode: string;
  suggestionLabel: string;
  priority: string;
  priorityLabel: string;
  priorityColor: string;
  title: string;
  detail: string;
  requiresManualConfirmation: boolean;
  evidenceRefs: string[];
}

export interface CompetitorDecisionCard {
  skuId: string;
  positioning: string;
  positioningLabel: string;
  positioningColor: string;
  headline: string;
  priceDiff: string;
  reviewDiff: string;
  sellingPointDiff: string;
  adjustments: CompetitorAdjustmentView[];
  evidenceRefs: string[];
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function textValue(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

export function stringList(value: unknown, max = 30): string[] {
  if (!Array.isArray(value)) return [];
  return value
    .map((item) => {
      if (typeof item === "string") return item.trim();
      if (isRecord(item)) return textValue(item.text ?? item.message ?? item.title);
      return "";
    })
    .filter(Boolean)
    .slice(0, max);
}

function refsList(value: unknown, max = 20): string[] {
  return stringList(value, max);
}

function pointList(value: unknown): InterpretationPoint[] {
  if (!Array.isArray(value)) return [];
  return value
    .map((item) => {
      if (typeof item === "string") return { text: item.trim(), evidenceRefs: [] };
      if (!isRecord(item)) return null;
      const text = textValue(item.text ?? item.message);
      if (!text) return null;
      return { text, evidenceRefs: refsList(item.evidence_refs ?? item.evidenceRefs) };
    })
    .filter((item): item is InterpretationPoint => Boolean(item))
    .slice(0, 12);
}

export function extractInterpretation(payload: unknown): InterpretationView | null {
  if (!isRecord(payload)) return null;
  const raw = payload.interpretation;
  if (!isRecord(raw)) return null;
  const modelRaw = isRecord(raw.model) ? raw.model : null;
  const model: InterpretationModelInfo | null = modelRaw
    ? {
      purpose: textValue(modelRaw.purpose),
      mode: textValue(modelRaw.mode),
      model: textValue(modelRaw.model),
      revision: Number.isFinite(Number(modelRaw.revision)) ? Number(modelRaw.revision) : 0,
    }
    : null;
  return {
    scene: textValue(raw.scene),
    headline: textValue(raw.headline),
    summary: textValue(raw.summary),
    keyPoints: pointList(raw.key_points),
    recommendations: pointList(raw.recommendations),
    caveats: stringList(raw.caveats, 8),
    answer: textValue(raw.answer),
    usedCitations: refsList(raw.used_citations),
    rawDecisionCards: Array.isArray(raw.decision_cards)
      ? raw.decision_cards.filter(isRecord).slice(0, 40)
      : [],
    model,
  };
}

export function selectionDecisionCards(view: InterpretationView | null): SelectionDecisionCard[] {
  if (!view) return [];
  return view.rawDecisionCards
    .filter((card) => textValue(card.card_type) === "selection_candidate")
    .map((card) => {
      const recommendation = textValue(card.recommendation);
      const display = selectionRecommendationDisplay(recommendation);
      return {
        offerId: textValue(card.offer_id),
        matchedSkuId: textValue(card.matched_sku_id) || null,
        recommendation,
        recommendationLabel: display.label,
        recommendationColor: display.color,
        why: stringList(card.why, 4),
        risks: stringList(card.risks, 4),
        nextSteps: stringList(card.next_steps, 4),
        evidenceRefs: refsList(card.evidence_refs),
      };
    });
}

export function competitorDecisionCards(view: InterpretationView | null): CompetitorDecisionCard[] {
  if (!view) return [];
  return view.rawDecisionCards
    .filter((card) => textValue(card.card_type) === "competitor_sku")
    .map((card) => {
      const positioning = textValue(card.positioning);
      const positioningDisplay = competitorPositioningDisplay(positioning);
      const adjustments = Array.isArray(card.adjustments) ? card.adjustments.filter(isRecord) : [];
      return {
        skuId: textValue(card.sku_id),
        positioning,
        positioningLabel: positioningDisplay.label,
        positioningColor: positioningDisplay.color,
        headline: textValue(card.headline),
        priceDiff: textValue(card.price_diff),
        reviewDiff: textValue(card.review_diff),
        sellingPointDiff: textValue(card.selling_point_diff),
        adjustments: adjustments.map((adj) => {
          const code = textValue(adj.suggestion_code);
          const priority = textValue(adj.priority);
          const priorityDisplay = competitorPriorityDisplay(priority);
          return {
            suggestionCode: code,
            suggestionLabel: competitorSuggestionLabel(code),
            priority,
            priorityLabel: priorityDisplay.label,
            priorityColor: priorityDisplay.color,
            title: textValue(adj.title),
            detail: textValue(adj.detail),
            requiresManualConfirmation: adj.requires_manual_confirmation === true,
            evidenceRefs: refsList(adj.evidence_refs),
          };
        }),
        evidenceRefs: refsList(card.evidence_refs),
      };
    });
}

export function knowledgeAnswer(view: InterpretationView | null): { answer: string; usedCitations: string[] } | null {
  if (!view) return null;
  if (!view.answer && view.usedCitations.length === 0) return null;
  return { answer: view.answer || "知识库未检索到可用片段，无法给出有依据的回答。", usedCitations: view.usedCitations };
}

export interface ModelCallRow {
  roleCode: string;
  agentRole: string;
  purpose: string;
  purposeLabel: string;
  promptVersion: string;
  requestedMode: string;
  mode: string;
  modeLabel: string;
  model: string;
  attempts: number;
  latencyMs: number;
  totalTokens: number;
  degraded: boolean;
  statusLabel: string;
  statusColor: string;
  reason: string;
}

const PURPOSE_LABELS: Record<string, string> = {
  a01_coordination: "A01 协调与路由",
  a02_query_plan: "A02 证据检索规划",
  a03_domain_insight: "A03 补货/选品分析",
  a04_domain_insight: "A04 履约风险分析",
  a05_domain_insight: "A05 客户之声分析",
  a06_domain_insight: "A06 经营贡献分析",
  a07_synthesis: "A07 综合解读",
  a08_review: "A08 审校复核",
};

export function purposeLabel(purpose?: string | null): string {
  if (!purpose) return "—";
  return PURPOSE_LABELS[purpose] ?? purpose;
}

export function modelCallRows(budget: unknown): ModelCallRow[] {
  if (!isRecord(budget) || !Array.isArray(budget.model_calls)) return [];
  return budget.model_calls.filter(isRecord).map((call) => {
    const degraded = call.degraded === true;
    const mode = textValue(call.mode) || textValue(call.requested_mode) || "rule";
    const model = textValue(call.model) || (mode === "live" ? "—" : `${mode}-baseline`);
    const reason = textValue(call.degraded_reason) || textValue(call.error_code);
    return {
      roleCode: textValue(call.role_code),
      agentRole: textValue(call.agent_role),
      purpose: textValue(call.purpose),
      purposeLabel: purposeLabel(textValue(call.purpose)),
      promptVersion: textValue(call.prompt_version),
      requestedMode: textValue(call.requested_mode),
      mode,
      modeLabel: modeLabel(mode),
      model,
      attempts: Number(call.attempts ?? 0) || 0,
      latencyMs: Number(call.latency_ms ?? 0) || 0,
      totalTokens: Number(call.total_tokens ?? 0) || 0,
      degraded,
      statusLabel: degraded ? "已降级" : (mode === "live" ? "模型成功" : "规则基线"),
      statusColor: degraded ? "orange" : (mode === "live" ? "green" : "default"),
      reason,
    };
  });
}

export interface ModelUsageSummary {
  totalCalls: number;
  liveCalls: number;
  ruleCalls: number;
  scriptedCalls: number;
  degradedCalls: number;
  totalTokens: number;
  latencyMs: number;
  requestedMode: string;
  effectiveMode: string;
  effectiveModeLabel: string;
  hasCalls: boolean;
}

export function modelUsageSummary(budget: unknown): ModelUsageSummary {
  const source = isRecord(budget) ? budget : {};
  const usage = isRecord(source.model_usage) ? source.model_usage : {};
  const n = (v: unknown) => (Number.isFinite(Number(v)) ? Number(v) : 0);
  const requestedMode = textValue(source.requested_mode);
  const effectiveMode = textValue(source.effective_mode) || requestedMode;
  const totalCalls = n(usage.total_calls);
  return {
    totalCalls,
    liveCalls: n(usage.live_calls),
    ruleCalls: n(usage.rule_calls),
    scriptedCalls: n(usage.scripted_calls),
    degradedCalls: n(usage.degraded_calls),
    totalTokens: n(usage.total_tokens ?? source.tokens),
    latencyMs: n(usage.latency_ms),
    requestedMode,
    effectiveMode,
    effectiveModeLabel: modeLabel(effectiveMode),
    hasCalls: totalCalls > 0 || modelCallRows(budget).length > 0,
  };
}

export function effectiveModeText(requestedMode?: string | null, effectiveMode?: string | null): string {
  const effective = effectiveMode || requestedMode || "";
  if (requestedMode === "live" && effective && effective !== "live") {
    return `请求模型模式 · 实际降级为${modeLabel(effective)}`;
  }
  return modeLabel(effective);
}
