import { describe, expect, it } from "vitest";
import {
  effectiveModeText,
  extractInterpretation,
  competitorDecisionCards,
  knowledgeAnswer,
  modelCallRows,
  modelUsageSummary,
  purposeLabel,
  selectionDecisionCards,
} from "./interpretation";
import { degradedReasonLabel, interpretationModeDisplay, modeLabel } from "./presentation";

const selectionPayload = {
  interpretation: {
    schema_version: 1,
    scene: "PRODUCT_SELECTION",
    headline: "选品评估解读",
    summary: "共评估 2 个候选，建议优先考虑 1 个。",
    key_points: [{ text: "候选 OFR-1 需求分较高", evidence_refs: ["market_snapshot:MKT-01:as_of"] }],
    recommendations: [],
    decision_cards: [
      {
        card_type: "selection_candidate",
        offer_id: "OFR-1",
        matched_sku_id: "SKU-1001",
        recommendation: "PRIORITIZE",
        why: ["需求分 88，利润分 72"],
        risks: ["市场快照仅有 30 天窗口"],
        next_steps: ["小范围试单后再人工确认"],
        evidence_refs: ["market_snapshot:MKT-01:as_of"],
      },
    ],
    caveats: ["只读建议，不自动上架。"],
    model: { purpose: "a07_synthesis", mode: "live", model: "nvidia/test-model", revision: 1 },
  },
};

const competitorPayload = {
  interpretation: {
    schema_version: 1,
    scene: "COMPETITOR_DIFF",
    headline: "竞品差异解读",
    summary: "SKU-1001 定价高于竞品中位价。",
    key_points: [{ text: "存在 1 条待人工确认匹配", evidence_refs: ["market_snapshot:MKT-01:as_of"] }],
    decision_cards: [
      {
        card_type: "competitor_sku",
        sku_id: "SKU-1001",
        positioning: "PREMIUM",
        headline: "SKU-1001 定价偏高，需守住毛利",
        price_diff: "我方参考价高于竞品中位价 800 bps",
        review_diff: "竞品评论基线最高 4.6 分",
        selling_point_diff: "共同卖点 2 个，我方独有卖点 1 个",
        adjustments: [
          {
            suggestion_code: "CONFIRM_MATCH",
            priority: "HIGH",
            title: "先确认低置信度匹配",
            detail: "存在待人工确认的竞品报价，仅参考不纳入结论",
            requires_manual_confirmation: true,
            evidence_refs: ["market_snapshot:MKT-01:as_of"],
          },
        ],
        evidence_refs: ["market_snapshot:MKT-01:as_of"],
      },
    ],
    caveats: [],
    model: { purpose: "a07_synthesis", mode: "live", model: "nvidia/test-model", revision: 0 },
  },
};

describe("M24 interpretation presentation helpers", () => {
  it("labels live mode as NVIDIA model mode and degraded states clearly", () => {
    expect(modeLabel("live")).toBe("模型模式（NVIDIA）");
    expect(interpretationModeDisplay("COMPLETED", selectionPayload.interpretation).label).toBe("模型模式解读");
    expect(interpretationModeDisplay("COMPLETED", null).label).toBe("规则模式解读");
    expect(interpretationModeDisplay("DEGRADED", selectionPayload.interpretation).label).toBe("模型解读已降级");
    expect(degradedReasonLabel("MODEL_TIMEOUT")).toContain("超时");
    expect(degradedReasonLabel("INTERPRETATION_UNGROUNDED")).toContain("证据");
  });

  it("extracts selection decision cards with Chinese recommendation labels", () => {
    const view = extractInterpretation(selectionPayload);
    expect(view).not.toBeNull();
    const cards = selectionDecisionCards(view);
    expect(cards).toHaveLength(1);
    expect(cards[0].offerId).toBe("OFR-1");
    expect(cards[0].matchedSkuId).toBe("SKU-1001");
    expect(cards[0].recommendationLabel).toBe("优先考虑");
    expect(cards[0].why).toEqual(["需求分 88，利润分 72"]);
    expect(cards[0].risks).toHaveLength(1);
    expect(cards[0].nextSteps).toHaveLength(1);
  });

  it("extracts competitor differences and every adjustment with manual-confirmation mark", () => {
    const view = extractInterpretation(competitorPayload);
    const cards = competitorDecisionCards(view);
    expect(cards).toHaveLength(1);
    expect(cards[0].skuId).toBe("SKU-1001");
    expect(cards[0].positioningLabel).toBe("高于竞品中位价");
    expect(cards[0].priceDiff).toContain("800 bps");
    expect(cards[0].reviewDiff).toContain("4.6");
    expect(cards[0].sellingPointDiff).toContain("独有卖点");
    expect(cards[0].adjustments).toHaveLength(1);
    expect(cards[0].adjustments[0].suggestionLabel).toBe("确认匹配");
    expect(cards[0].adjustments[0].priorityLabel).toBe("高优先级");
    expect(cards[0].adjustments[0].requiresManualConfirmation).toBe(true);
  });

  it("extracts knowledge answers and used citations", () => {
    const view = extractInterpretation({
      interpretation: {
        scene: "KNOWLEDGE",
        headline: "退货政策",
        summary: "知识库命中 1 条",
        key_points: [],
        decision_cards: [],
        caveats: [],
        answer: "退货需在签收后 30 天内申请。",
        used_citations: ["knowledge:KB-001"],
        model: { purpose: "a07_synthesis", mode: "live", model: "nvidia/test-model", revision: 0 },
      },
    });
    expect(knowledgeAnswer(view)).toEqual({
      answer: "退货需在签收后 30 天内申请。",
      usedCitations: ["knowledge:KB-001"],
    });
  });

  it("shows model usage, call rows and effective-mode degradation in budget", () => {
    const budget = {
      requested_mode: "live",
      effective_mode: "rule",
      tokens: 180,
      model_usage: {
        total_calls: 2, live_calls: 1, rule_calls: 0, scripted_calls: 0,
        degraded_calls: 1, total_tokens: 180, latency_ms: 420,
      },
      model_calls: [
        {
          role_code: "A07", agent_role: "synthesis", purpose: "a07_synthesis", prompt_version: "m24-v1",
          requested_mode: "live", mode: "live", model: "nvidia/test-model", attempts: 1,
          latency_ms: 300, total_tokens: 180, degraded: false, degraded_reason: null,
        },
        {
          role_code: "A08", agent_role: "review", purpose: "a08_review", prompt_version: "m24-v1",
          requested_mode: "live", mode: "rule", model: "nvidia/test-model", attempts: 1,
          latency_ms: 120, total_tokens: 0, degraded: true, degraded_reason: "MODEL_TIMEOUT",
        },
      ],
    };
    const usage = modelUsageSummary(budget);
    expect(usage.liveCalls).toBe(1);
    expect(usage.degradedCalls).toBe(1);
    expect(usage.totalTokens).toBe(180);
    expect(usage.effectiveModeLabel).toBe("规则模式");
    expect(effectiveModeText("live", "rule")).toContain("实际降级为规则模式");
    const rows = modelCallRows(budget);
    expect(rows).toHaveLength(2);
    expect(rows[0].purposeLabel).toBe("A07 综合解读");
    expect(rows[1].statusLabel).toBe("已降级");
    expect(rows[1].reason).toBe("MODEL_TIMEOUT");
    expect(purposeLabel("a08_review")).toBe("A08 审校复核");
  });

  it("reports no model calls for rule budgets", () => {
    const usage = modelUsageSummary({ requested_mode: "rule", effective_mode: "rule", tokens: 0, used: { model_calls: 0 } });
    expect(usage.hasCalls).toBe(false);
    expect(modelCallRows({ requested_mode: "rule" })).toEqual([]);
  });
});
