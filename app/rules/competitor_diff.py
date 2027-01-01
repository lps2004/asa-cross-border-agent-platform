# -*- coding: utf-8 -*-
"""M23 deterministic competitor diff & adjustment suggestions (read-only, demo snapshots).

Uses only the synthetic demo market snapshot + synthetic own selling-point profiles.
Low-confidence SKU matches never enter confirmed price/review/selling-point conclusions;
they are surfaced for manual confirmation. Every suggestion is advice-only.
"""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from app.domain.errors import AppError, ErrorCode
from app.rules.common import half_up_int
from app.rules.operations import ratio_bps

POLICY_VERSION = "COMPETITOR-2027-01-v1"
MATCH_CONFIDENCE_THRESHOLD = 0.75
PRICE_GAP_REVIEW_BPS = 500
PRICE_POSITION_BAND_BPS = 300
MARGIN_SAFETY_FLOOR_BPS = 2000

POSITIONINGS = ("PREMIUM", "PARITY", "VALUE", "UNKNOWN")
SUGGESTION_CODES = (
    "CONFIRM_MATCH",
    "PRICE_REVIEW",
    "PRICE_ADVANTAGE",
    "MARGIN_GUARD",
    "PROMO_CHECK",
    "REVIEW_BENCHMARK",
    "SELLING_POINT_TEST",
    "SELLING_POINT_AMPLIFY",
)
_CODE_ORDER = {code: idx for idx, code in enumerate(SUGGESTION_CODES)}
_PRIORITY_ORDER = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}

COMPETITOR_ASSUMPTIONS = [
    "本页市场数据来自仓库内合成演示快照（DEMO_PUBLIC_SNAPSHOT，is_demo=true），自有卖点来自合成演示档案（DEMO_OWN_PRODUCT_PROFILE）；"
    "属于非真实抓取，不包含真实竞品内部信息，也不构成全网最低价或真实市场价格。",
    "仅当竞品 offer 的 matched_sku_id 属于当前仓库活跃 SKU 且 match_confidence >= 0.75 时，才计入价格/评论/卖点差异；"
    "置信度统一按两位小数四舍五入后与阈值比较，展示精度与判定口径一致；低于阈值的 offer 进入待人工确认队列，不参与任何结论。",
    "我方参考价沿用经营概览近窗口净货款均价（OWN_WINDOW_NET_AVG）；毛利率为商品成本估算（未含平台费/广告/物流），不等同贡献毛利。",
    "竞品评分/评论仅展示演示快照原值；我方缺少同口径评分与评论数据时只记录数据缺口，不判断我方口碑优劣。",
    "卖点对比按字符串精确匹配，不做语义近义推断；匹配结果需人工确认后再用于业务表达。",
    "所有调整建议均为只读辅助建议，必须人工确认，不自动改价、上架、下架、补货、审批或执行。",
]


def _fail(message: str) -> None:
    raise AppError(ErrorCode.DATA_INCOMPLETE, f"invalid competitor diff input: {message}")


def _money(cents: int | None) -> str:
    if cents is None:
        return "缺失"
    value = int(cents)
    sign = "-" if value < 0 else ""
    value = abs(value)
    return f"{sign}${value // 100}.{value % 100:02d}"


def _pct(bps: int | None) -> str:
    if bps is None:
        return "缺失"
    sign = "-" if bps < 0 else ""
    value = abs(int(bps))
    return f"{sign}{value // 100}.{value % 100:02d}%"


def _unique(values: list[str]) -> list[str]:
    result: list[str] = []
    for value in values:
        if value and value not in result:
            result.append(value)
    return result


def _unique_gaps(gaps: list[str]) -> list[str]:
    """De-duplicate data gaps by gap code, keeping the first (cause) message."""
    result: list[str] = []
    seen_codes: set[str] = set()
    for gap in gaps:
        code = str(gap).split(":", 1)[0].strip()
        if gap and code not in seen_codes:
            seen_codes.add(code)
            result.append(gap)
    return result


def _normalize_confidence(value: float) -> float:
    """Round once to 2 decimals with half-up so display and threshold agree."""
    return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _validate_snapshot(snapshot: Any) -> dict[str, Any]:
    if not isinstance(snapshot, dict):
        _fail("snapshot must be an object")
    if snapshot.get("schema_version") != "1.0":
        _fail("snapshot.schema_version must be 1.0")
    if snapshot.get("source_type") != "DEMO_PUBLIC_SNAPSHOT":
        _fail("snapshot.source_type must be DEMO_PUBLIC_SNAPSHOT")
    if snapshot.get("is_demo") is not True:
        _fail("snapshot.is_demo must be true")
    if not isinstance(snapshot.get("snapshot_id"), str) or not snapshot["snapshot_id"].strip():
        _fail("snapshot.snapshot_id is required")
    if not isinstance(snapshot.get("as_of"), str) or not snapshot["as_of"].strip():
        _fail("snapshot.as_of is required")
    if snapshot.get("currency") != "USD":
        _fail("snapshot.currency must be USD")
    if not isinstance(snapshot.get("offers"), list) or not snapshot["offers"]:
        _fail("snapshot.offers must be a non-empty list")
    return snapshot


def _validate_offer_ext(offer: Any) -> None:
    if not isinstance(offer, dict):
        _fail("offer must be an object")
    oid = offer.get("offer_id")
    if not isinstance(oid, str) or not oid.strip():
        _fail("offer.offer_id is required")
    for field in ("title", "competitor_name", "platform_label", "source_ref"):
        if not isinstance(offer.get(field), str) or not offer[field].strip():
            _fail(f"offer {oid} {field} is required")
    if not str(offer.get("source_ref") or "").startswith("demo://"):
        _fail(f"offer {oid} source_ref must be a demo:// reference")
    if offer.get("data_origin") != "DEMO_SYNTHETIC":
        _fail(f"offer {oid} data_origin must be DEMO_SYNTHETIC")
    if isinstance(offer.get("price_cents"), bool) or not isinstance(offer.get("price_cents"), int) or offer["price_cents"] <= 0:
        _fail(f"offer {oid} price_cents must be a positive integer")
    rating = offer.get("rating")
    if isinstance(rating, bool) or not isinstance(rating, (int, float)) or not 0 <= float(rating) <= 5:
        _fail(f"offer {oid} rating must be between 0 and 5")
    reviews = offer.get("review_count")
    if isinstance(reviews, bool) or not isinstance(reviews, int) or reviews < 0:
        _fail(f"offer {oid} review_count must be >= 0")
    if not isinstance(offer.get("promo_flag"), bool):
        _fail(f"offer {oid} promo_flag must be a boolean")
    points = offer.get("selling_points")
    if not isinstance(points, list) or not points:
        _fail(f"offer {oid} selling_points must be a non-empty list")
    if len(points) > 8:
        _fail(f"offer {oid} selling_points exceeds 8 items")
    seen: set[str] = set()
    for point in points:
        if not isinstance(point, str) or not point.strip():
            _fail(f"offer {oid} selling_point must be a non-empty string")
        text = point.strip()
        if len(text) > 40:
            _fail(f"offer {oid} selling_point is too long")
        if "http://" in text or "https://" in text:
            _fail(f"offer {oid} selling_point must not contain external URL")
        if text in seen:
            _fail(f"offer {oid} has duplicate selling_point: {text}")
        seen.add(text)
    confidence = offer.get("match_confidence")
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not 0 <= float(confidence) <= 1:
        _fail(f"offer {oid} match_confidence must be a number between 0 and 1")


def _offer_citation(snapshot_id: str, offer_id: str) -> str:
    return f"market:{snapshot_id}:{offer_id}"


def _offer_view(
    offer: dict[str, Any], snapshot_id: str, confidence: float | None = None,
) -> dict[str, Any]:
    if confidence is None:
        confidence = _normalize_confidence(offer["match_confidence"])
    oid = str(offer["offer_id"])
    return {
        "offer_id": oid,
        "title": str(offer["title"]),
        "competitor_name": str(offer["competitor_name"]),
        "platform_label": str(offer["platform_label"]),
        "price_cents": int(offer["price_cents"]),
        "currency": "USD",
        "rating": offer["rating"],
        "review_count": int(offer["review_count"]),
        "promo_flag": bool(offer["promo_flag"]),
        "selling_points": [str(p).strip() for p in offer["selling_points"]],
        "match_confidence": confidence,
        "source_ref": str(offer["source_ref"]),
        "collected_at": str(offer.get("collected_at") or ""),
        "data_origin": str(offer["data_origin"]),
        "citations": [
            f"market_snapshot:{snapshot_id}:as_of",
            _offer_citation(snapshot_id, oid),
        ],
    }


def _median_price(prices: list[int]) -> int:
    ordered = sorted(prices)
    n = len(ordered)
    if n % 2 == 1:
        return int(ordered[n // 2])
    return int(half_up_int(ordered[n // 2 - 1] + ordered[n // 2], 2))


def _average_rating_x100(confirmed: list[dict[str, Any]]) -> int:
    total = sum(Decimal(str(o["rating"])) for o in confirmed)
    avg = total / Decimal(len(confirmed))
    return int((avg * Decimal(100)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _suggestion(
    code: str,
    priority: str,
    title: str,
    detail: str,
    citations: list[str],
    *,
    related_offer_ids: list[str] | None = None,
) -> dict[str, Any]:
    if code not in SUGGESTION_CODES:
        _fail(f"unknown suggestion code: {code}")
    out: dict[str, Any] = {
        "code": code,
        "priority": priority,
        "title": title,
        "detail": detail[:400],
        "evidence_citations": _unique(citations),
        "requires_manual_confirmation": True,
    }
    if related_offer_ids:
        out["related_offer_ids"] = _unique(related_offer_ids)
    return out


def build_competitor_diff_payload(
    *,
    warehouse_id: str,
    window_days: int,
    overview: dict[str, Any],
    snapshot: dict[str, Any],
    own_profiles: dict[str, Any],
) -> dict[str, Any]:
    """Build deterministic competitor diff payload for one warehouse."""
    snapshot = _validate_snapshot(snapshot)
    if not isinstance(own_profiles, dict) or not isinstance(own_profiles.get("profiles"), dict):
        _fail("own_profiles.profiles must be an object")
    if own_profiles.get("source_type") != "DEMO_OWN_PRODUCT_PROFILE" or own_profiles.get("is_demo") is not True:
        _fail("own_profiles must be a demo profile fixture")

    snapshot_id = str(snapshot["snapshot_id"])
    market_as_of = str(snapshot["as_of"])
    own_id = str(own_profiles.get("snapshot_id") or "")
    own_as_of = str(own_profiles.get("as_of") or "")
    if not own_id or not own_as_of:
        _fail("own_profiles snapshot_id/as_of is required")
    profiles = own_profiles["profiles"]

    products = {
        str(p.get("sku_id")): p
        for p in (overview.get("products") or [])
        if isinstance(p, dict) and p.get("sku_id")
    }
    offers = [o for o in snapshot["offers"] if str(o.get("warehouse_id") or "") == warehouse_id]
    for offer in offers:
        _validate_offer_ext(offer)

    confirmed_by_sku: dict[str, list[dict[str, Any]]] = {}
    pending_by_sku: dict[str, list[dict[str, Any]]] = {}
    unmatched: list[dict[str, Any]] = []
    pending_queue: list[dict[str, Any]] = []

    for offer in sorted(offers, key=lambda o: str(o["offer_id"])):
        matched = offer.get("matched_sku_id")
        matched_sku = None if matched is None else str(matched)
        confidence = _normalize_confidence(offer["match_confidence"])
        oid = str(offer["offer_id"])
        if matched_sku is None or matched_sku not in products:
            view = _offer_view(offer, snapshot_id, confidence)
            view.update({
                "matched_sku_id": matched_sku,
                "match_status": "UNMATCHED",
                "reason": "NO_SKU_MATCH" if matched_sku is None else "SKU_NOT_IN_WAREHOUSE",
            })
            unmatched.append(view)
            continue
        view = _offer_view(offer, snapshot_id, confidence)
        if confidence < MATCH_CONFIDENCE_THRESHOLD:
            view.update({
                "matched_sku_id": matched_sku,
                "match_status": "NEEDS_CONFIRMATION",
                "confirmation_required": True,
            })
            pending_by_sku.setdefault(matched_sku, []).append(view)
            pending_queue.append({
                "offer_id": oid,
                "title": view["title"],
                "competitor_name": view["competitor_name"],
                "platform_label": view["platform_label"],
                "matched_sku_id": matched_sku,
                "match_confidence": view["match_confidence"],
                "threshold": MATCH_CONFIDENCE_THRESHOLD,
                "price_cents": view["price_cents"],
                "currency": "USD",
                "reason": f"匹配置信度 {view['match_confidence']:.2f} 低于阈值 {MATCH_CONFIDENCE_THRESHOLD:.2f}，已暂缓计入对比",
                "reason_code": "LOW_MATCH_CONFIDENCE",
                "confirmation_required": True,
                "citations": view["citations"],
            })
        else:
            view.update({
                "matched_sku_id": matched_sku,
                "match_status": "CONFIRMED",
                "confirmation_required": False,
            })
            confirmed_by_sku.setdefault(matched_sku, []).append(view)

    sku_ids = sorted(
        sku for sku in products if sku in confirmed_by_sku or sku in pending_by_sku
    )
    rows: list[dict[str, Any]] = []
    for sku_id in sku_ids:
        product = products[sku_id]
        confirmed = sorted(
            confirmed_by_sku.get(sku_id, []),
            key=lambda o: (int(o["price_cents"]), o["offer_id"]),
        )
        pending = sorted(pending_by_sku.get(sku_id, []), key=lambda o: o["offer_id"])
        own_citations: list[str] = []
        gaps: list[str] = []
        units = int(product.get("units_sold") or 0)
        revenue = int(product.get("net_goods_revenue_cents") or 0)
        cost = product.get("unit_cost_cents")
        own_price: int | None = None
        if units > 0 and revenue > 0:
            own_price = int(half_up_int(revenue, units))
            price_basis = "OWN_WINDOW_NET_AVG"
            own_citations.append(f"operations:{warehouse_id}:{sku_id}:sales")
        else:
            price_basis = "MISSING_OWN_SALES_PRICE"
            gaps.append("MISSING_OWN_SALES_PRICE: 近窗口无自有销量/净货款，无法计算我方参考价")
        own_margin_bps: int | None = None
        if cost is None:
            gaps.append("MISSING_SKU_UNIT_COST: 缺少商品单位成本，无法估算毛利率")
        elif own_price is not None and own_price > 0:
            own_margin_bps = ratio_bps(own_price - int(cost), own_price)

        profile = profiles.get(sku_id)
        own_points: list[str] = []
        profile_citation = ""
        if isinstance(profile, dict) and isinstance(profile.get("selling_points"), list):
            own_points = [str(p).strip() for p in profile["selling_points"]]
            profile_citation = f"own_profile:{own_id}:{sku_id}"
            own_citations.append(profile_citation)
        else:
            gaps.append(f"MISSING_OWN_SELLING_POINTS: 未提供 {sku_id} 的演示自有卖点档案")

        offer_citations = [c for o in confirmed + pending for c in o["citations"]]
        if not confirmed:
            gaps.append(
                f"NO_CONFIRMED_OFFER: {sku_id} 仅有低置信度待确认匹配，已暂缓价格/评论/卖点对比"
                if pending else f"NO_CONFIRMED_OFFER: {sku_id} 无已确认匹配的竞品 offer"
            )

        # ---- price comparison (confirmed offers only)
        prices = [int(o["price_cents"]) for o in confirmed]
        if not confirmed:
            price_cmp: dict[str, Any] = {
                "status": "NO_CONFIRMED_OFFER",
                "confirmed_offer_count": 0,
                "promo_offer_count": 0,
                "lowest_price_cents": None,
                "lowest_price_offer_id": None,
                "median_price_cents": None,
                "highest_price_cents": None,
                "own_vs_lowest_bps": None,
                "own_vs_median_bps": None,
                "positioning": "UNKNOWN",
            }
        else:
            lowest = min(prices)
            highest = max(prices)
            median = _median_price(prices)
            lowest_offer = next(o for o in confirmed if int(o["price_cents"]) == lowest)
            promo_offers = [o for o in confirmed if o["promo_flag"]]
            if own_price is None:
                status = "MISSING_OWN_PRICE"
                gap_low = None
                gap_med = None
                positioning = "UNKNOWN"
            else:
                status = "OK"
                gap_low = ratio_bps(own_price - lowest, lowest)
                gap_med = ratio_bps(own_price - median, median)
                if abs(gap_med) <= PRICE_POSITION_BAND_BPS:
                    positioning = "PARITY"
                elif gap_med > PRICE_POSITION_BAND_BPS:
                    positioning = "PREMIUM"
                else:
                    positioning = "VALUE"
            price_cmp = {
                "status": status,
                "confirmed_offer_count": len(confirmed),
                "promo_offer_count": len(promo_offers),
                "lowest_price_cents": lowest,
                "lowest_price_offer_id": lowest_offer["offer_id"],
                "median_price_cents": median,
                "highest_price_cents": highest,
                "own_vs_lowest_bps": gap_low,
                "own_vs_median_bps": gap_med,
                "positioning": positioning,
            }

        # ---- review comparison (confirmed offers only)
        if confirmed:
            max_rating_offer = max(confirmed, key=lambda o: (float(o["rating"]), int(o["review_count"]), o["offer_id"]))
            max_review_offer = max(confirmed, key=lambda o: (int(o["review_count"]), float(o["rating"]), o["offer_id"]))
            review_cmp: dict[str, Any] = {
                "status": "OK",
                "confirmed_offer_count": len(confirmed),
                "average_rating_x100": _average_rating_x100(confirmed),
                "max_rating": max_rating_offer["rating"],
                "max_rating_offer_id": max_rating_offer["offer_id"],
                "max_review_count": int(max_review_offer["review_count"]),
                "max_review_offer_id": max_review_offer["offer_id"],
                "total_review_count": sum(int(o["review_count"]) for o in confirmed),
                "own_rating_available": False,
            }
            gaps.append("RATING_BASELINE_MISSING: 我方缺少同口径评分与评论数据，不判断我方口碑优劣")
        else:
            review_cmp = {
                "status": "NO_CONFIRMED_OFFER",
                "confirmed_offer_count": 0,
                "average_rating_x100": None,
                "max_rating": None,
                "max_rating_offer_id": None,
                "max_review_count": None,
                "max_review_offer_id": None,
                "total_review_count": None,
                "own_rating_available": False,
            }

        # ---- selling-point comparison (confirmed offers only, exact string match)
        with_points = [o for o in confirmed if o.get("selling_points")]
        point_offer_count: dict[str, int] = {}
        for o in with_points:
            for point in o["selling_points"]:
                point_offer_count[point] = point_offer_count.get(point, 0) + 1
        competitor_points = [
            {
                "point": point,
                "offer_count": count,
                "share_bps": ratio_bps(count, len(with_points)) if with_points else 0,
            }
            for point, count in sorted(point_offer_count.items(), key=lambda kv: (-kv[1], kv[0]))
        ]
        competitor_set = set(point_offer_count.keys())
        own_set = set(own_points)
        common_points = sorted(own_set & competitor_set)
        unique_to_own = [p for p in own_points if p not in competitor_set]
        competitor_exclusive = [p for p in competitor_points if p["point"] not in own_set]
        if not confirmed:
            sp_status = "NO_CONFIRMED_OFFER"
        elif not own_points:
            sp_status = "MISSING_OWN_PROFILE"
        elif not with_points:
            sp_status = "NO_CONFIRMED_POINTS"
        else:
            sp_status = "OK"
        selling_cmp: dict[str, Any] = {
            "status": sp_status,
            "own_selling_points": own_points,
            "offers_with_points_count": len(with_points),
            "competitor_points": competitor_points,
            "common_points": common_points,
            "unique_to_own": unique_to_own,
            "competitor_exclusive_points": competitor_exclusive,
            "match_method": "EXACT_STRING_MATCH",
        }

        # ---- suggestions (all advice-only, manual confirmation required)
        market_citation = f"market_snapshot:{snapshot_id}:as_of"
        suggestions: list[dict[str, Any]] = []
        pending_ids = [o["offer_id"] for o in pending]
        if pending:
            priorities = "；".join(
                f"{o['offer_id']} 置信度 {o['match_confidence']:.2f}（{o['title']}，{_money(o['price_cents'])}）"
                for o in pending
            )
            suggestions.append(_suggestion(
                "CONFIRM_MATCH",
                "HIGH" if not confirmed else "MEDIUM",
                "低置信度匹配待人工确认",
                f"{priorities} 低于阈值 {MATCH_CONFIDENCE_THRESHOLD:.2f}，已暂缓计入价格/评论/卖点对比；"
                "请人工确认是否同款后，再由业务更新对比。",
                [market_citation] + [c for o in pending for c in o["citations"]],
                related_offer_ids=pending_ids,
            ))

        positioning = price_cmp["positioning"]
        gap_low = price_cmp.get("own_vs_lowest_bps")
        price_pressure = bool(price_cmp["status"] == "OK" and gap_low is not None and gap_low >= PRICE_GAP_REVIEW_BPS)
        if price_cmp["status"] == "OK" and own_price is not None and gap_low is not None:
            if gap_low >= PRICE_GAP_REVIEW_BPS:
                priority = "HIGH" if gap_low >= 1500 else "MEDIUM"
                margin_text = (
                    f"估算毛利率 {_pct(own_margin_bps)}" if own_margin_bps is not None else "估算毛利率缺失"
                )
                lowest_offer = next(o for o in confirmed if o["offer_id"] == price_cmp["lowest_price_offer_id"])
                suggestions.append(_suggestion(
                    "PRICE_REVIEW",
                    priority,
                    "我方价格高于竞品最低价，先评估响应方式",
                    f"我方近 {window_days} 天净均价 {_money(own_price)}，高于已确认同款竞品最低价 "
                    f"{_money(price_cmp['lowest_price_cents'])}（高 {_pct(gap_low)}）；当前{margin_text}。"
                    "建议优先评估优惠券、组合装或服务权益，不直接跟价。",
                    own_citations + lowest_offer["citations"] + [market_citation],
                    related_offer_ids=[lowest_offer["offer_id"]],
                ))
            elif gap_low <= -PRICE_GAP_REVIEW_BPS:
                lowest_offer = next(o for o in confirmed if o["offer_id"] == price_cmp["lowest_price_offer_id"])
                suggestions.append(_suggestion(
                    "PRICE_ADVANTAGE",
                    "LOW",
                    "我方价格低于竞品最低价，保持价格纪律",
                    f"我方近 {window_days} 天净均价 {_money(own_price)}，低于已确认同款竞品最低价 "
                    f"{_money(price_cmp['lowest_price_cents'])}（低 {_pct(abs(gap_low))}）。"
                    "建议把价格优势与卖点差异结合表达，不继续降价。",
                    own_citations + lowest_offer["citations"] + [market_citation],
                    related_offer_ids=[lowest_offer["offer_id"]],
                ))
        elif price_cmp["status"] == "MISSING_OWN_PRICE":
            gaps.append("MISSING_OWN_SALES_PRICE: 竞品价格带已计算，但缺少我方参考价，无法判断我方价格定位")

        if own_margin_bps is not None and own_margin_bps < MARGIN_SAFETY_FLOOR_BPS:
            suggestions.append(_suggestion(
                "MARGIN_GUARD",
                "HIGH" if price_pressure else "MEDIUM",
                "估算毛利率低于安全线",
                f"当前估算毛利率 {_pct(own_margin_bps)} 低于 {_pct(MARGIN_SAFETY_FLOOR_BPS)} 安全线；"
                "不建议通过直接降价应对竞争，优先评估采购成本、组合装或减少低效促销。",
                own_citations + [market_citation],
            ))

        promo_offers = [o for o in confirmed if o["promo_flag"]]
        if promo_offers:
            promo_min = min(int(o["price_cents"]) for o in promo_offers)
            suggestions.append(_suggestion(
                "PROMO_CHECK",
                "MEDIUM",
                "已确认竞品含促销 offer，核对活动口径",
                f"已确认竞品中有 {len(promo_offers)} 条促销 offer（促销最低价 {_money(promo_min)}）；"
                "建议人工核对活动周期与活动后价格，再决定是否用限时权益或组合优惠响应，不自动跟价。",
                [market_citation] + [c for o in promo_offers for c in o["citations"]],
                related_offer_ids=[o["offer_id"] for o in promo_offers],
            ))

        if confirmed:
            benchmark_offer = next(o for o in confirmed if o["offer_id"] == review_cmp["max_review_offer_id"])
            suggestions.append(_suggestion(
                "REVIEW_BENCHMARK",
                "LOW",
                "竞品口碑基线可参考，我方暂无同口径数据",
                f"已确认竞品最高评分 {review_cmp['max_rating']}、单条评论数最高 {review_cmp['max_review_count']}、"
                f"评论总数 {review_cmp['total_review_count']}；我方缺少同口径评分/评论数据，不判断我方口碑优劣，"
                "建议先补齐自有评价基线后再决定详情页与售后改进优先级。",
                [market_citation] + benchmark_offer["citations"],
                related_offer_ids=[benchmark_offer["offer_id"]],
            ))

        if sp_status == "OK":
            if competitor_exclusive:
                points_text = "、".join(p["point"] for p in competitor_exclusive[:3])
                suggestions.append(_suggestion(
                    "SELLING_POINT_TEST",
                    "MEDIUM" if price_pressure else "LOW",
                    "竞品侧重卖点未覆盖，先验证再小范围测试",
                    f"已确认竞品卖点中我方档案未覆盖：{points_text}；"
                    "建议先人工确认卖点真实性与合规性，再在小范围详情页或主图做 A/B 测试，不照搬或夸大宣称。",
                    [market_citation, profile_citation] + [c for o in confirmed for c in o["citations"]],
                ))
            if unique_to_own:
                own_text = "、".join(unique_to_own[:3])
                suggestions.append(_suggestion(
                    "SELLING_POINT_AMPLIFY",
                    "LOW",
                    "我方独有卖点可优先表达并验证",
                    f"我方自有卖点档案包含独有卖点：{own_text}；"
                    "建议人工确认后在详情页与客服话术中优先表达，并以转化数据验证效果。",
                    [market_citation, profile_citation] + [c for o in confirmed for c in o["citations"]],
                ))
        elif sp_status == "NO_CONFIRMED_POINTS":
            gaps.append(f"NO_CONFIRMED_SELLING_POINTS: {sku_id} 已确认竞品缺少卖点字段，无法对比卖点")

        suggestions.sort(key=lambda s: (_PRIORITY_ORDER.get(s["priority"], 9), _CODE_ORDER.get(s["code"], 99)))
        row_citations = _unique(
            [market_citation]
            + [c for o in confirmed + pending for c in o["citations"]]
            + own_citations
        )
        rows.append({
            "sku_id": sku_id,
            "product_title": str(product.get("title") or ""),
            "category": str(product.get("category") or ""),
            "own_reference_price_cents": own_price,
            "own_reference_price_basis": price_basis,
            "own_unit_cost_cents": cost,
            "own_margin_rate_bps": own_margin_bps,
            "confirmed_offer_count": len(confirmed),
            "pending_offer_count": len(pending),
            "confirmed_offers": confirmed,
            "pending_match_offers": pending,
            "positioning": positioning,
            "price_comparison": price_cmp,
            "review_comparison": review_cmp,
            "selling_point_comparison": selling_cmp,
            "suggestions": suggestions,
            "data_gaps": _unique_gaps(gaps),
            "citations": row_citations,
        })

    def _row_sort_key(row: dict[str, Any]) -> tuple[Any, ...]:
        rank = min((_PRIORITY_ORDER.get(s["priority"], 9) for s in row["suggestions"]), default=9)
        return (rank, -len(row["suggestions"]), row["sku_id"])

    rows.sort(key=_row_sort_key)
    pending_queue.sort(key=lambda q: q["offer_id"])
    unmatched.sort(key=lambda u: u["offer_id"])

    suggestion_counts: dict[str, int] = {code: 0 for code in SUGGESTION_CODES}
    priority_counts: dict[str, int] = {"HIGH": 0, "MEDIUM": 0, "LOW": 0}
    for row in rows:
        for s in row["suggestions"]:
            suggestion_counts[s["code"]] = suggestion_counts.get(s["code"], 0) + 1
            priority_counts[s["priority"]] = priority_counts.get(s["priority"], 0) + 1
    positioning_counts: dict[str, int] = {p: 0 for p in POSITIONINGS}
    for row in rows:
        positioning_counts[row["positioning"]] = positioning_counts.get(row["positioning"], 0) + 1

    all_citations: list[str] = [
        f"market_snapshot:{snapshot_id}:as_of",
        f"own_profile:{own_id}:as_of",
    ]
    for row in rows:
        all_citations.extend(row["citations"])
        for s in row["suggestions"]:
            all_citations.extend(s["evidence_citations"])
    for item in pending_queue:
        all_citations.extend(item["citations"])
    for item in unmatched:
        all_citations.extend(item["citations"])
    all_citations = _unique(all_citations)

    summary = {
        "sku_count": len(rows),
        "confirmed_offer_count": sum(r["confirmed_offer_count"] for r in rows),
        "pending_match_offer_count": len(pending_queue),
        "unmatched_offer_count": len(unmatched),
        "manual_confirmation_required_count": len(pending_queue),
        "positioning_counts": positioning_counts,
        "suggestion_counts": suggestion_counts,
        "priority_counts": priority_counts,
        "high_priority_suggestion_count": priority_counts["HIGH"],
        "suggestion_count": sum(suggestion_counts.values()),
        "data_gap_sku_count": sum(1 for r in rows if r["data_gaps"]),
    }

    return {
        "warehouse_id": warehouse_id,
        "window_days": int(window_days),
        "policy_version": POLICY_VERSION,
        "match_confidence_threshold": MATCH_CONFIDENCE_THRESHOLD,
        "snapshot": {
            "snapshot_id": snapshot_id,
            "as_of": market_as_of,
            "collected_at": str(snapshot.get("collected_at") or ""),
            "source_type": str(snapshot.get("source_type") or ""),
            "is_demo": True,
            "currency": "USD",
            "source_note": str(snapshot.get("source_note") or ""),
            "own_profile_snapshot_id": own_id,
            "own_profile_as_of": own_as_of,
            "own_profile_source_type": str(own_profiles.get("source_type") or ""),
            "own_profile_source_note": str(own_profiles.get("source_note") or ""),
        },
        "summary": summary,
        "rows": rows,
        "manual_confirmation_queue": pending_queue,
        "unmatched_offers": unmatched,
        "data_freshness": {
            "supply_snapshot_version": overview.get("snapshot_version"),
            "supply_snapshot_hash": overview.get("snapshot_hash"),
            "market_snapshot_id": snapshot_id,
            "market_as_of": market_as_of,
            "market_collected_at": snapshot.get("collected_at"),
            "own_profile_snapshot_id": own_id,
            "own_profile_as_of": own_as_of,
            "window_days": int(window_days),
        },
        "assumptions": list(COMPETITOR_ASSUMPTIONS),
        "manual_confirmation_required": True,
        "citations": all_citations,
    }
