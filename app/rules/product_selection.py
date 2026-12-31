# -*- coding: utf-8 -*-
"""M22 deterministic product selection scoring rules (read-only, demo market snapshot).

All weights and score bands are fixed constants and independently unit tested.
Missing data never gets a fabricated score: null dimensions are dropped and
remaining weights are normalized; missing margin/price/cost forces INCOMPLETE.
"""
from __future__ import annotations

from typing import Any

from app.rules.common import half_up_int
from app.rules.operations import ratio_bps

POLICY_VERSION = "SELECTION-2027-01-v1"
DIMENSIONS = ("demand", "competition", "margin", "supply", "risk")
WEIGHTS = {"demand": 30, "competition": 25, "margin": 25, "supply": 10, "risk": 10}
RECOMMENDATIONS = ("PRIORITIZE", "TEST", "WATCH", "AVOID", "INCOMPLETE")

SELECTION_ASSUMPTIONS = [
    "本页市场数据来自仓库内合成演示快照（DEMO_PUBLIC_SNAPSHOT，is_demo=true），不是真实平台抓取，不包含真实竞品内部信息。",
    "评分为固定权重的确定性规则辅助排序：需求 30%、竞争 25%、利润 25%、供应 10%、售后 10%；"
    "不是销量、利润或竞争结果的保证。",
    "任一维度为 null 时，按剩余可用维度权重归一化计算总分，weights_used 只列实际参与维度；"
    "参考价/成本缺失导致毛利率无法计算时，总分必须为 null，推荐档位 INCOMPLETE。",
    "匹配 SKU 且有自有销量时参考价使用近窗口净均价，否则使用演示快照价格；"
    "匹配 SKU 成本使用 supply.skus.unit_cost_cents，未匹配候选使用快照 estimated_landed_cost_cents。",
    "供应商评分卡样本不足（INSUFFICIENT_SAMPLE / INSUFFICIENT_TIMING）或新候选无供应商历史时，"
    "供应维度为 null 并记录数据缺口，不填补分数。",
    "无自有销量/退货样本时，需求使用市场评论数代理，售后维度为 null；"
    "所有输出仅作选品评估参考，不构成自动改价、上架、下架、补货、审批或执行动作。",
]


def _fmt_bps(bps: int | None) -> str:
    if bps is None:
        return "缺失"
    sign = "-" if bps < 0 else ""
    value = abs(int(bps))
    return f"{sign}{value // 100}.{value % 100:02d}%"


def demand_score(units_sold: int, review_count: int) -> tuple[int, bool]:
    """Return (score, used_review_proxy). Own sales bands + review bonus; proxy bands otherwise."""
    units = max(0, int(units_sold))
    reviews = max(0, int(review_count))
    if units > 0:
        if units >= 30:
            base = 85
        elif units >= 15:
            base = 70
        elif units >= 5:
            base = 55
        else:
            base = 40
        if reviews >= 1000:
            bonus = 15
        elif reviews >= 300:
            bonus = 10
        elif reviews >= 100:
            bonus = 5
        elif reviews > 0:
            bonus = 2
        else:
            bonus = 0
        return min(100, base + bonus), False
    if reviews >= 1000:
        proxy = 75
    elif reviews >= 300:
        proxy = 60
    elif reviews >= 100:
        proxy = 45
    elif reviews >= 10:
        proxy = 30
    elif reviews > 0:
        proxy = 15
    else:
        proxy = 0
    return proxy, True


def competition_score(category_offer_count: int) -> int:
    count = max(0, int(category_offer_count))
    if count <= 2:
        return 90
    if count <= 4:
        return 75
    if count <= 7:
        return 55
    return 30


def margin_score(rate_bps: int | None) -> int | None:
    if rate_bps is None:
        return None
    rate = int(rate_bps)
    if rate < 0:
        return 10
    if rate >= 4500:
        return 90
    if rate >= 3000:
        return 75
    if rate >= 2000:
        return 60
    if rate >= 1000:
        return 45
    return 25


def supply_score(scorecard: dict[str, Any] | None) -> tuple[int | None, str | None]:
    """Return (score, gap_code). Never fabricates a score without SCORED scorecard."""
    if not scorecard:
        return None, "NO_SCORECARD"
    status = str(scorecard.get("status") or "")
    rate = scorecard.get("on_time_rate_bps")
    if status != "SCORED":
        return None, status or "INSUFFICIENT_SCORECARD"
    if rate is None:
        return None, "MISSING_ON_TIME_RATE"
    bps = int(rate)
    if bps >= 9500:
        return 90, None
    if bps >= 9000:
        return 75, None
    if bps >= 8000:
        return 60, None
    if bps >= 7000:
        return 45, None
    return 30, None


def risk_score(units_sold: int, return_rate_bps: int | None) -> int | None:
    if int(units_sold) <= 0 or return_rate_bps is None:
        return None
    bps = int(return_rate_bps)
    if bps <= 200:
        return 90
    if bps <= 500:
        return 75
    if bps <= 1000:
        return 55
    return 30


def select_recommendation(
    score_total: int | None,
    margin_rate_bps: int | None,
    margin_dim_score: int | None,
) -> str:
    if score_total is None or margin_rate_bps is None or margin_dim_score is None:
        return "INCOMPLETE"
    if margin_rate_bps < 2000:
        return "AVOID"
    if score_total >= 75 and margin_dim_score >= 60:
        return "PRIORITIZE"
    if score_total >= 60 and margin_dim_score >= 45:
        return "TEST"
    if score_total >= 45:
        return "WATCH"
    return "AVOID"


def _candidate_sort_key(c: dict[str, Any]) -> tuple[int, int, int, int, str]:
    total = c.get("score_total")
    margin = c.get("margin_rate_bps")
    return (
        0 if total is not None else 1,
        -(total if total is not None else 0),
        0 if margin is not None else 1,
        -(margin if margin is not None else 0),
        str(c.get("offer_id") or ""),
    )


def build_selection_payload(
    *,
    warehouse_id: str,
    window_days: int,
    overview: dict[str, Any],
    snapshot: dict[str, Any],
    scorecards: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    """Build deterministic selection API payload from overview, market snapshot and scorecards."""
    products = list(overview.get("products") or [])
    product_by_sku = {str(p["sku_id"]): p for p in products}
    snapshot_id = str(snapshot["snapshot_id"])
    currency = str(snapshot.get("currency") or "USD")
    scorecard_by_supplier = {
        str(c.get("supplier_id")): c for c in (scorecards or []) if c.get("supplier_id")
    }
    offers = [o for o in (snapshot.get("offers") or []) if str(o.get("warehouse_id")) == warehouse_id]
    category_counts: dict[str, int] = {}
    for offer in offers:
        category = str(offer.get("category") or "")
        category_counts[category] = category_counts.get(category, 0) + 1

    candidates: list[dict[str, Any]] = []
    for offer in offers:
        matched_sku = offer.get("matched_sku_id")
        matched_product = product_by_sku.get(str(matched_sku)) if matched_sku else None
        is_matched = matched_product is not None
        matched_sku_text = str(matched_sku) if matched_sku is not None else None
        offer_id = str(offer["offer_id"])
        reviews = max(0, int(offer.get("review_count") or 0))
        category = str(offer.get("category") or "")
        gaps: list[str] = []

        own_units = int(matched_product.get("units_sold") or 0) if matched_product else 0
        own_revenue = int(matched_product.get("net_goods_revenue_cents") or 0) if matched_product else 0
        own_return_rate = matched_product.get("return_rate_bps") if matched_product else None
        own_returned = int(matched_product.get("returned_units") or 0) if matched_product else 0

        if not is_matched:
            if matched_sku is None:
                gaps.append("SKU_NOT_IN_WAREHOUSE: 未匹配到当前仓库 SKU，仅使用市场侧字段降级评估")
            else:
                gaps.append(
                    f"SKU_NOT_IN_WAREHOUSE: 匹配 SKU {matched_sku_text} 不在当前仓库 SKU 中，"
                    "仅使用市场侧字段降级评估"
                )

        # Demand
        demand_dim, used_proxy = demand_score(own_units, reviews)
        if used_proxy:
            gaps.append("NO_OWN_SALES_REVIEW_PROXY: 无自有销量，使用市场评论数代理")
            demand_reason = f"需求：无自有销量，使用市场评论数 {reviews} 代理，得 {demand_dim} 分"
        else:
            demand_reason = (
                f"需求：近 {window_days} 天自有销量 {own_units} 件 + 市场评论数 {reviews}，"
                f"得 {demand_dim} 分"
            )

        # Competition
        cat_count = category_counts.get(category, 0)
        competition_dim = competition_score(cat_count)
        competition_reason = (
            f"竞争：同仓库同品类（{category}）演示 offer 数 {cat_count} 条，得 {competition_dim} 分"
        )

        # Margin
        if is_matched:
            cost = matched_product.get("unit_cost_cents")
            cost_basis = "SUPPLY_SKU_UNIT_COST"
            if cost is None:
                gaps.append(f"MISSING_SKU_UNIT_COST: 匹配 SKU {matched_sku_text} 缺少单位成本")
        else:
            cost = offer.get("estimated_landed_cost_cents")
            cost_basis = "MARKET_ESTIMATED_LANDED_COST"
        if own_units > 0 and own_revenue > 0:
            ref_price = half_up_int(own_revenue, own_units)
            price_basis = "OWN_WINDOW_NET_AVG"
        else:
            ref_price = offer.get("price_cents")
            price_basis = "MARKET_SNAPSHOT"
        if ref_price is None or int(ref_price) <= 0:
            gaps.append("MISSING_REFERENCE_PRICE: 缺少有效参考价")
            ref_price = None
        else:
            ref_price = int(ref_price)
        if cost is None or int(cost) < 0:
            if is_matched and not any(g.startswith("MISSING_SKU_UNIT_COST") for g in gaps):
                gaps.append(f"MISSING_SKU_UNIT_COST: 匹配 SKU {matched_sku_text} 缺少单位成本")
            if not is_matched:
                gaps.append("MISSING_ESTIMATED_LANDED_COST: 缺少市场估算到岸成本")
            cost_value: int | None = None
        else:
            cost_value = int(cost)
        if ref_price is not None and cost_value is not None:
            margin_rate_bps: int | None = ratio_bps(ref_price - cost_value, ref_price)
        else:
            margin_rate_bps = None
        margin_dim = margin_score(margin_rate_bps)
        if margin_rate_bps is None:
            margin_reason = "利润：缺少参考价或成本，无法计算估算毛利率"
        else:
            margin_reason = (
                f"利润：参考价 {ref_price} 分（{price_basis}）/ 成本 {cost_value} 分（{cost_basis}），"
                f"估算毛利率 {_fmt_bps(margin_rate_bps)}，得 {margin_dim} 分"
            )

        # Supply
        supplier_id: str | None = None
        scorecard_status: str | None = None
        scorecard_rate: int | None = None
        supplier_name: str | None = None
        if is_matched:
            supplier_id = matched_product.get("supplier_id")
            if supplier_id:
                supplier_id = str(supplier_id)
                scorecard = scorecard_by_supplier.get(supplier_id)
                scorecard_status = str(scorecard.get("status")) if scorecard else "NO_SCORECARD"
                scorecard_rate = scorecard.get("on_time_rate_bps") if scorecard else None
                supplier_name = scorecard.get("supplier_name") if scorecard else None
                supply_dim, supply_gap = supply_score(scorecard)
                if supply_dim is None:
                    if supply_gap == "NO_SCORECARD":
                        gaps.append(
                            f"SUPPLY_SCORECARD_UNAVAILABLE: 供应商 {supplier_id} 无评分卡历史，不填补分数"
                        )
                    else:
                        gaps.append(
                            f"SUPPLY_SCORECARD_INSUFFICIENT: 供应商 {supplier_id} 评分卡状态 "
                            f"{supply_gap}，不填补分数"
                        )
                    supply_reason = f"供应：供应商 {supplier_id} 评分卡 {supply_gap}，不评分"
                else:
                    supply_reason = (
                        f"供应：供应商 {supplier_id} 评分卡准时率 {scorecard_rate} bps，得 {supply_dim} 分"
                    )
            else:
                supply_dim, supply_gap = None, "NO_SUPPLIER"
                gaps.append("SUPPLY_SCORECARD_UNAVAILABLE: 匹配 SKU 缺少供应商信息，不填补分数")
                supply_reason = "供应：匹配 SKU 缺少供应商信息，不评分"
        else:
            supply_dim, supply_gap = None, "NO_MATCHED_SKU"
            scorecard_status = "NO_MATCHED_SKU"
            gaps.append("SUPPLY_SCORECARD_UNAVAILABLE: 新候选无供应商评分卡历史，不填补分数")
            supply_reason = "供应：新候选无供应商评分卡历史，不评分"

        # Aftersales risk
        if is_matched and own_units > 0:
            risk_dim = risk_score(own_units, own_return_rate)
        else:
            risk_dim = None
        if risk_dim is None:
            gaps.append("NO_AFTERSALES_SAMPLE: 无自有销量/退货样本，不评分")
            risk_reason = "售后：无自有销量/退货样本，不评分"
        else:
            risk_reason = (
                f"售后：近 {window_days} 天退货率 {_fmt_bps(own_return_rate)}，得 {risk_dim} 分"
            )

        breakdown = {
            "demand": demand_dim,
            "competition": competition_dim,
            "margin": margin_dim,
            "supply": supply_dim,
            "risk": risk_dim,
        }
        missing_dimensions = [d for d in DIMENSIONS if breakdown[d] is None]
        weights_used = {d: WEIGHTS[d] for d in DIMENSIONS if breakdown[d] is not None}
        if margin_dim is None or margin_rate_bps is None:
            score_total: int | None = None
        else:
            total_weight = sum(weights_used.values())
            weighted_sum = sum(int(breakdown[d]) * WEIGHTS[d] for d in weights_used)
            score_total = half_up_int(weighted_sum, total_weight)
        recommendation = select_recommendation(score_total, margin_rate_bps, margin_dim)

        candidate_citations = [
            f"market_snapshot:{snapshot_id}:as_of",
            f"market:{snapshot_id}:{offer_id}",
        ]
        if is_matched:
            candidate_citations.extend(matched_product.get("citations") or [])
            if supplier_id:
                candidate_citations.append(f"supplier:{supplier_id}:scorecard")
        candidate_citations = list(dict.fromkeys(candidate_citations))

        candidates.append({
            "offer_id": offer_id,
            "warehouse_id": warehouse_id,
            "platform_label": str(offer.get("platform_label") or ""),
            "competitor_name": str(offer.get("competitor_name") or ""),
            "title": str(offer.get("title") or ""),
            "category": category,
            "matched_sku_id": matched_sku_text,
            "price_cents": int(offer.get("price_cents") or 0),
            "currency": currency,
            "rating": offer.get("rating"),
            "review_count": reviews,
            "promo_flag": bool(offer.get("promo_flag")),
            "recommendation": recommendation,
            "score_total": score_total,
            "score_breakdown": breakdown,
            "weights_used": weights_used,
            "missing_dimensions": missing_dimensions,
            "margin_rate_bps": margin_rate_bps,
            "data_gaps": gaps,
            "reasons": [
                demand_reason, competition_reason, margin_reason, supply_reason, risk_reason,
            ],
            "citations": candidate_citations,
            "basis": {
                "price_basis": price_basis,
                "reference_price_cents": ref_price,
                "cost_basis": cost_basis,
                "cost_cents": cost_value,
                "is_matched": is_matched,
                "own_sales_units": own_units,
                "own_net_revenue_cents": own_revenue,
                "own_returned_units": own_returned,
                "return_rate_bps": own_return_rate,
                "category_offer_count": cat_count,
                "supplier_id": supplier_id,
                "supplier_name": supplier_name,
                "supplier_scorecard_status": scorecard_status,
                "supplier_on_time_rate_bps": scorecard_rate,
                "source_ref": str(offer.get("source_ref") or ""),
                "collected_at": str(offer.get("collected_at") or ""),
                "data_origin": str(offer.get("data_origin") or ""),
            },
            "source_ref": str(offer.get("source_ref") or ""),
            "collected_at": str(offer.get("collected_at") or ""),
            "data_origin": str(offer.get("data_origin") or ""),
        })

    candidates.sort(key=_candidate_sort_key)
    counts = {r: 0 for r in RECOMMENDATIONS}
    for cand in candidates:
        counts[cand["recommendation"]] = counts.get(cand["recommendation"], 0) + 1
    low_data_count = sum(
        1 for c in candidates if c["score_total"] is None or bool(c["missing_dimensions"])
    )

    data_freshness = dict(overview.get("data_freshness") or {})
    data_freshness.update({
        "market_as_of": snapshot.get("as_of"),
        "market_collected_at": snapshot.get("collected_at"),
        "market_snapshot_id": snapshot_id,
    })

    citations: list[str] = list(overview.get("citations") or [])
    citations.append(f"market_snapshot:{snapshot_id}:as_of")
    for cand in candidates:
        citations.extend(cand["citations"])
    citations = list(dict.fromkeys(citations))

    snapshot_view = {
        "snapshot_id": snapshot_id,
        "as_of": snapshot.get("as_of"),
        "collected_at": snapshot.get("collected_at"),
        "source_type": snapshot.get("source_type"),
        "is_demo": bool(snapshot.get("is_demo")),
        "source_note": str(snapshot.get("source_note") or ""),
        "currency": currency,
    }
    return {
        "warehouse_id": warehouse_id,
        "window_days": window_days,
        "policy_version": POLICY_VERSION,
        "weights": dict(WEIGHTS),
        "snapshot": snapshot_view,
        "summary": {
            "candidate_count": len(candidates),
            "recommendation_counts": counts,
            "low_data_count": low_data_count,
        },
        "candidates": candidates,
        "data_freshness": data_freshness,
        "assumptions": list(SELECTION_ASSUMPTIONS),
        "citations": citations,
    }
