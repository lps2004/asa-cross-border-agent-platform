# -*- coding: utf-8 -*-
"""Replenishment workbench rules (SP-2027-01-v2) — pure deterministic code.

v2 is versioned and exposed only through the read-only replenishment workbench.
The legacy SP-2026-12-v1 plan_replenishment path stays frozen for existing
analysis, golden tests and evaluations.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Iterable, Mapping

from app.domain.errors import AppError, ErrorCode
from app.infrastructure.util import canonical_json, sha256_hex
from app.rules.common import (
    as_decimal,
    ceil_decimal,
    ceil_div_int,
    half_up_decimal,
    to_local_date,
)
from app.rules.supply import REPLENISHABLE_CLASSES, SupplyPolicy

V2_POLICY_VERSION = "SP-2027-01-v2"


@dataclass(frozen=True)
class ReplenishmentPolicyV2:
    version: str = V2_POLICY_VERSION
    horizon_days: int = 14
    lookback_days: int = 28
    week_weights: tuple[Decimal, Decimal, Decimal] = (Decimal("0.5"), Decimal("0.3"), Decimal("0.2"))
    promo_uplift_bps: int = 2500
    promo_history_min_days: int = 3
    promo_max_uplift_bps: int = 20000
    service_level_bps: int = 9500
    z_score: Decimal = Decimal("1.65")
    sea_days: int = 30
    air_days: int = 7
    sea_lead_sigma_days: Decimal = Decimal("10")
    air_lead_sigma_days: Decimal = Decimal("5")
    stockout_risk_days: int = 7
    slow_moving_days: int = 60
    plan_budget_cents: int = 300000

    @classmethod
    def from_supply_policy(cls, base: SupplyPolicy) -> "ReplenishmentPolicyV2":
        """Inherit shared knobs from the active policy, pin v2-only defaults."""
        return cls(
            horizon_days=base.horizon_days,
            lookback_days=base.lookback_days,
            week_weights=base.week_weights,
            promo_uplift_bps=base.promo_uplift_bps,
            sea_days=base.sea_days,
            air_days=base.air_days,
            stockout_risk_days=base.stockout_risk_days,
            slow_moving_days=base.slow_moving_days,
            plan_budget_cents=base.plan_budget_cents,
        )

    @property
    def projection_days(self) -> int:
        return max(self.horizon_days, max(self.air_days, self.sea_days) + 7)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "horizon_days": self.horizon_days,
            "lookback_days": self.lookback_days,
            "week_weights": [float(w) for w in self.week_weights],
            "promo_uplift_bps": self.promo_uplift_bps,
            "promo_history_min_days": self.promo_history_min_days,
            "promo_max_uplift_bps": self.promo_max_uplift_bps,
            "service_level_bps": self.service_level_bps,
            "z_score": float(self.z_score),
            "sea_days": self.sea_days,
            "air_days": self.air_days,
            "sea_lead_sigma_days": float(self.sea_lead_sigma_days),
            "air_lead_sigma_days": float(self.air_lead_sigma_days),
            "stockout_risk_days": self.stockout_risk_days,
            "slow_moving_days": self.slow_moving_days,
            "plan_budget_cents": self.plan_budget_cents,
            "projection_days": self.projection_days,
        }


@dataclass(frozen=True)
class SkuInputV2:
    sku_id: str
    warehouse_id: str
    supplier_id: str
    unit_cost_cents: int
    moq: int
    pack_size: int
    on_hand_qty: int
    in_transit_qty: int
    reserved_qty: int
    sales_by_date: Mapping[date, int | None]
    promo_flag_dates: Iterable[date] = frozenset()
    calendar_promo_dates: Iterable[date] = frozenset()
    title: str = ""


@dataclass(frozen=True)
class ForecastV2:
    d1: Decimal
    d2: Decimal
    d3: Decimal
    raw_base_daily: Decimal
    base_daily: Decimal
    demand_sigma: Decimal
    valid_days: int
    excluded_promo_days: int
    excluded_stockout_days: int
    cleaning_fallback: bool
    promo_days: int
    promo_uplift_bps: int
    promo_uplift_source: str
    promo_extra_qty: Decimal
    horizon_days: int
    forecast_qty: int
    forecast_14d: int
    promo_dates: tuple[date, ...]


@dataclass(frozen=True)
class SkuEvaluationV2:
    sku_id: str
    title: str
    warehouse_id: str
    supplier_id: str
    unit_cost_cents: int
    moq: int
    pack_size: int
    on_hand_qty: int
    in_transit_qty: int
    reserved_qty: int
    effective_supply: int
    d1: Decimal
    d2: Decimal
    d3: Decimal
    raw_base_daily: Decimal
    base_daily: Decimal
    demand_sigma: Decimal
    valid_days: int
    excluded_promo_days: int
    excluded_stockout_days: int
    cleaning_fallback: bool
    promo_days: int
    promo_dates: tuple[date, ...]
    promo_uplift_bps: int
    promo_uplift_source: str
    promo_extra_qty: Decimal
    forecast_14d: int
    safety_stock: int
    target_qty: int
    gap_qty: int
    coverage_days: Decimal | None
    classification: str
    reason: str
    rounded_gap: int
    moq_qty: int
    suggested_qty: int
    transport: str | None
    lead_time_days: int
    lead_time_sigma_days: Decimal
    arrival_date: date | None
    stockout_date: date | None
    stockout_after_plan_date: date | None
    latest_order_date: date | None
    order_urgent: bool
    est_cost_cents: int
    projection: tuple[dict[str, Any], ...]

    def coverage_text(self) -> str:
        return "INF" if self.coverage_days is None else f"{self.coverage_days:.1f}"

    def _decimal(self, value: Decimal | None) -> float | None:
        return None if value is None else float(value)

    def to_dict(self) -> dict[str, Any]:
        return {
            "sku_id": self.sku_id,
            "title": self.title,
            "warehouse_id": self.warehouse_id,
            "supplier_id": self.supplier_id,
            "unit_cost_cents": self.unit_cost_cents,
            "moq": self.moq,
            "pack_size": self.pack_size,
            "on_hand_qty": self.on_hand_qty,
            "in_transit_qty": self.in_transit_qty,
            "reserved_qty": self.reserved_qty,
            "effective_supply": self.effective_supply,
            "d1": float(self.d1),
            "d2": float(self.d2),
            "d3": float(self.d3),
            "raw_base_daily": float(self.raw_base_daily),
            "base_daily": float(self.base_daily),
            "demand_sigma": float(self.demand_sigma),
            "valid_days": self.valid_days,
            "excluded_promo_days": self.excluded_promo_days,
            "excluded_stockout_days": self.excluded_stockout_days,
            "cleaning_fallback": self.cleaning_fallback,
            "promo_days": self.promo_days,
            "promo_dates": [d.isoformat() for d in self.promo_dates],
            "promo_uplift_bps": self.promo_uplift_bps,
            "promo_uplift_pct": float(Decimal(self.promo_uplift_bps) / Decimal(100)),
            "promo_uplift_source": self.promo_uplift_source,
            "promo_extra_qty": float(self.promo_extra_qty),
            "forecast_14d": self.forecast_14d,
            "safety_stock": self.safety_stock,
            "target_qty": self.target_qty,
            "gap_qty": self.gap_qty,
            "coverage_days": self._decimal(self.coverage_days),
            "classification": self.classification,
            "reason": self.reason,
            "rounded_gap": self.rounded_gap,
            "moq_qty": self.moq_qty,
            "suggested_qty": self.suggested_qty,
            "transport": self.transport,
            "lead_time_days": self.lead_time_days,
            "lead_time_sigma_days": float(self.lead_time_sigma_days),
            "arrival_date": self.arrival_date.isoformat() if self.arrival_date else None,
            "stockout_date": self.stockout_date.isoformat() if self.stockout_date else None,
            "stockout_after_plan_date": (
                self.stockout_after_plan_date.isoformat() if self.stockout_after_plan_date else None
            ),
            "latest_order_date": self.latest_order_date.isoformat() if self.latest_order_date else None,
            "order_urgent": self.order_urgent,
            "est_cost_cents": self.est_cost_cents,
            "projection": [dict(p) for p in self.projection],
        }


def _mean(values: list[Decimal]) -> Decimal:
    return sum(values, Decimal(0)) / Decimal(len(values))


def _validate_history(sales_by_date: Mapping[date, int | None], d0: date, lookback: int) -> dict[date, int]:
    values: dict[date, int] = {}
    for offset in range(lookback, 0, -1):
        day = d0 - timedelta(days=offset)
        if day not in sales_by_date or sales_by_date[day] is None:
            raise AppError(ErrorCode.DATA_INCOMPLETE, f"missing sales history for {day.isoformat()}")
        qty = int(sales_by_date[day])  # type: ignore[arg-type]
        if qty < 0:
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"negative sales qty for {day.isoformat()}")
        values[day] = qty
    return values


def forecast_demand_v2(
    sales_by_date: Mapping[date, int | None],
    promo_flag_dates: Iterable[date],
    calendar_promo_dates: Iterable[date],
    as_of: date | str,
    policy: ReplenishmentPolicyV2,
    *,
    horizon_days: int | None = None,
) -> ForecastV2:
    """Cleaned WMA + historical promo uplift estimate + promo-calendar uplift."""
    d0 = to_local_date(as_of)
    horizon = policy.horizon_days if horizon_days is None else int(horizon_days)
    if horizon <= 0:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "horizon_days must be positive")
    if policy.lookback_days < 14:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "lookback_days must be at least 14")

    values = _validate_history(sales_by_date, d0, policy.lookback_days)
    promo_flags = {to_local_date(d) for d in promo_flag_dates}
    calendar_promos = {to_local_date(d) for d in calendar_promo_dates}

    # Historical promo days: promo_flag from sales_history OR past calendar row.
    hist_promo = {
        d for d in values
        if d in promo_flags or (d in calendar_promos and d < d0)
    }
    has_positive_non_promo = any(q > 0 for d, q in values.items() if d not in hist_promo)
    suspected_stockout = {
        d for d, q in values.items()
        if d not in hist_promo and has_positive_non_promo and q == 0
    }
    clean_days = [d for d in values if d not in hist_promo and d not in suspected_stockout]
    cleaning_fallback = False
    if not clean_days:
        fallback_days = [d for d in values if d not in suspected_stockout]
        if fallback_days:
            clean_days = fallback_days
            cleaning_fallback = True
        else:
            clean_days = list(values)

    def bucket_mean(start_offset: int, end_offset: int, days: Iterable[date]) -> Decimal:
        wanted = {d0 - timedelta(days=i) for i in range(start_offset, end_offset + 1)}
        picked = [Decimal(values[d]) for d in days if d in wanted]
        if picked:
            return _mean(picked)
        overall = [Decimal(values[d]) for d in clean_days]
        return _mean(overall) if overall else Decimal(0)

    d1_raw = bucket_mean(1, 7, clean_days)
    d2_raw = bucket_mean(8, 14, clean_days)
    d3_raw = bucket_mean(15, policy.lookback_days, clean_days)
    weighted = (
        policy.week_weights[0] * d1_raw
        + policy.week_weights[1] * d2_raw
        + policy.week_weights[2] * d3_raw
    )
    base_daily = half_up_decimal(weighted, "0.01")

    raw_window = [Decimal(values[d0 - timedelta(days=i)]) for i in range(1, policy.lookback_days + 1)]
    raw_base = half_up_decimal(
        policy.week_weights[0] * _mean(raw_window[:7])
        + policy.week_weights[1] * _mean(raw_window[7:14])
        + policy.week_weights[2] * _mean(raw_window[14:]),
        "0.01",
    )

    clean_values = [Decimal(values[d]) for d in clean_days]
    clean_avg = _mean(clean_values) if clean_values else Decimal(0)
    variance = (
        sum(((x - clean_avg) ** 2 for x in clean_values), Decimal(0)) / Decimal(len(clean_values))
        if clean_values else Decimal(0)
    )
    demand_sigma = half_up_decimal(variance.sqrt(), "0.01") if variance > 0 else Decimal("0.00")

    promo_hist_values = [Decimal(values[d]) for d in sorted(hist_promo)]
    if (
        len(promo_hist_values) >= policy.promo_history_min_days
        and clean_avg > 0
    ):
        promo_avg = _mean(promo_hist_values)
        ratio = promo_avg / clean_avg - Decimal(1)
        estimated = int(half_up_decimal(ratio * Decimal(10000), "1"))
        promo_uplift_bps = max(0, min(policy.promo_max_uplift_bps, estimated))
        promo_source = "historical"
    else:
        promo_uplift_bps = int(policy.promo_uplift_bps)
        promo_source = "policy_fallback"

    horizon_end = d0 + timedelta(days=horizon - 1)
    promo_dates = tuple(sorted(d for d in calendar_promos if d0 <= d <= horizon_end))
    promo_days = len(promo_dates)
    promo_extra = (
        Decimal(promo_days) * base_daily * Decimal(promo_uplift_bps) / Decimal(10000)
    )
    forecast_qty = ceil_decimal(base_daily * Decimal(horizon) + promo_extra)

    return ForecastV2(
        d1=half_up_decimal(d1_raw, "0.01"),
        d2=half_up_decimal(d2_raw, "0.01"),
        d3=half_up_decimal(d3_raw, "0.01"),
        raw_base_daily=raw_base,
        base_daily=base_daily,
        demand_sigma=demand_sigma,
        valid_days=len(clean_days),
        excluded_promo_days=len(hist_promo),
        excluded_stockout_days=len(suspected_stockout),
        cleaning_fallback=cleaning_fallback,
        promo_days=promo_days,
        promo_uplift_bps=promo_uplift_bps,
        promo_uplift_source=promo_source,
        promo_extra_qty=promo_extra,
        horizon_days=horizon,
        forecast_qty=forecast_qty,
        forecast_14d=forecast_qty,
        promo_dates=promo_dates,
    )


def _classify(
    *,
    base_daily: Decimal,
    coverage: Decimal | None,
    promo_days: int,
    gap_qty: int,
    policy: ReplenishmentPolicyV2,
) -> tuple[str, str]:
    if base_daily == 0:
        return "SLOW_MOVING", "base_daily=0"
    assert coverage is not None
    if coverage > Decimal(policy.slow_moving_days):
        return "SLOW_MOVING", f"coverage>{policy.slow_moving_days}"
    if coverage < Decimal(policy.stockout_risk_days):
        return "STOCKOUT_RISK", f"coverage<{policy.stockout_risk_days}"
    if promo_days > 0 and gap_qty > 0:
        return "PROMO_STOCK", "promo_days>0 and gap>0"
    if gap_qty <= 0:
        return "HEALTHY", "gap<=0"
    return "REGULAR", "no promo and gap>0"


def _build_projection(
    *,
    d0: date,
    policy: ReplenishmentPolicyV2,
    effective_supply: int,
    base_daily: Decimal,
    promo_uplift_bps: int,
    future_promo_dates: set[date],
    suggested_qty: int,
    arrival_date: date | None,
) -> tuple[tuple[dict[str, Any], ...], date | None, date | None]:
    baseline = Decimal(effective_supply)
    planned = Decimal(effective_supply)
    promo_per_day = base_daily * Decimal(promo_uplift_bps) / Decimal(10000)
    stockout_date: date | None = None
    stockout_after_plan: date | None = None
    points: list[dict[str, Any]] = []
    for offset in range(policy.projection_days):
        day = d0 + timedelta(days=offset)
        promo = day in future_promo_dates
        demand = base_daily + (promo_per_day if promo else Decimal(0))
        baseline -= demand
        arrival_qty = 0
        if arrival_date is not None and day == arrival_date and suggested_qty > 0:
            planned += Decimal(suggested_qty)
            arrival_qty = suggested_qty
        planned -= demand
        if stockout_date is None and baseline < 0:
            stockout_date = day
        if stockout_after_plan is None and planned < 0:
            stockout_after_plan = day
        points.append({
            "date": day.isoformat(),
            "demand_qty": float(half_up_decimal(demand, "0.01")),
            "baseline_qty": float(half_up_decimal(baseline, "0.01")),
            "planned_qty": float(half_up_decimal(planned, "0.01")),
            "promo": promo,
            "arrival_qty": arrival_qty,
        })
    return tuple(points), stockout_date, stockout_after_plan


def evaluate_sku_v2(sku: SkuInputV2, policy: ReplenishmentPolicyV2, as_of: date | str) -> SkuEvaluationV2:
    d0 = to_local_date(as_of)
    pack = int(sku.pack_size)
    moq = int(sku.moq)
    if pack <= 0 or moq <= 0:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "moq and pack_size must be positive")

    forecast = forecast_demand_v2(
        sku.sales_by_date, sku.promo_flag_dates, sku.calendar_promo_dates, d0, policy,
    )
    effective_supply = max(0, int(sku.on_hand_qty) - int(sku.reserved_qty)) + int(sku.in_transit_qty)
    base_daily = forecast.base_daily
    coverage: Decimal | None
    if base_daily == 0:
        coverage = None
        transport_candidate: str | None = None
        lead_time_days = 0
        lead_sigma = Decimal("0.00")
        safety_stock = 0
    else:
        coverage = half_up_decimal(Decimal(effective_supply) / base_daily, "0.1")
        transport_candidate = "air" if coverage < Decimal(policy.sea_days) else "sea"
        lead_time_days = policy.air_days if transport_candidate == "air" else policy.sea_days
        lead_sigma = policy.air_lead_sigma_days if transport_candidate == "air" else policy.sea_lead_sigma_days
        safety_raw = policy.z_score * (
            Decimal(lead_time_days) * forecast.demand_sigma * forecast.demand_sigma
            + base_daily * base_daily * lead_sigma * lead_sigma
        ).sqrt()
        safety_stock = ceil_decimal(safety_raw)

    target_qty = forecast.forecast_14d + safety_stock
    gap_qty = target_qty - effective_supply
    classification, reason = _classify(
        base_daily=base_daily,
        coverage=coverage,
        promo_days=forecast.promo_days,
        gap_qty=gap_qty,
        policy=policy,
    )
    moq_qty = ceil_div_int(moq, pack) * pack
    rounded_gap = ceil_div_int(max(0, gap_qty), pack) * pack
    suggested_qty = 0
    transport: str | None = None
    arrival_date: date | None = None
    est_cost_cents = 0
    if classification in REPLENISHABLE_CLASSES and gap_qty > 0:
        suggested_qty = max(rounded_gap, moq_qty)
        transport = transport_candidate
        arrival_date = d0 + timedelta(days=lead_time_days)
        est_cost_cents = suggested_qty * int(sku.unit_cost_cents)

    future_promos = {
        to_local_date(d) for d in sku.calendar_promo_dates
        if to_local_date(d) >= d0
    }
    projection, stockout_date, stockout_after_plan = _build_projection(
        d0=d0,
        policy=policy,
        effective_supply=effective_supply,
        base_daily=base_daily,
        promo_uplift_bps=forecast.promo_uplift_bps,
        future_promo_dates=future_promos,
        suggested_qty=suggested_qty,
        arrival_date=arrival_date,
    )
    latest_order_date: date | None = None
    order_urgent = False
    if suggested_qty > 0 and stockout_date is not None:
        latest_order_date = stockout_date - timedelta(days=lead_time_days)
        order_urgent = latest_order_date <= d0
    if suggested_qty == 0:
        stockout_after_plan = stockout_date

    return SkuEvaluationV2(
        sku_id=sku.sku_id,
        title=sku.title,
        warehouse_id=sku.warehouse_id,
        supplier_id=sku.supplier_id,
        unit_cost_cents=int(sku.unit_cost_cents),
        moq=moq,
        pack_size=pack,
        on_hand_qty=int(sku.on_hand_qty),
        in_transit_qty=int(sku.in_transit_qty),
        reserved_qty=int(sku.reserved_qty),
        effective_supply=effective_supply,
        d1=forecast.d1,
        d2=forecast.d2,
        d3=forecast.d3,
        raw_base_daily=forecast.raw_base_daily,
        base_daily=base_daily,
        demand_sigma=forecast.demand_sigma,
        valid_days=forecast.valid_days,
        excluded_promo_days=forecast.excluded_promo_days,
        excluded_stockout_days=forecast.excluded_stockout_days,
        cleaning_fallback=forecast.cleaning_fallback,
        promo_days=forecast.promo_days,
        promo_dates=forecast.promo_dates,
        promo_uplift_bps=forecast.promo_uplift_bps,
        promo_uplift_source=forecast.promo_uplift_source,
        promo_extra_qty=forecast.promo_extra_qty,
        forecast_14d=forecast.forecast_14d,
        safety_stock=safety_stock,
        target_qty=target_qty,
        gap_qty=gap_qty,
        coverage_days=coverage,
        classification=classification,
        reason=reason,
        rounded_gap=rounded_gap,
        moq_qty=moq_qty,
        suggested_qty=suggested_qty,
        transport=transport,
        lead_time_days=lead_time_days,
        lead_time_sigma_days=lead_sigma,
        arrival_date=arrival_date,
        stockout_date=stockout_date,
        stockout_after_plan_date=stockout_after_plan,
        latest_order_date=latest_order_date,
        order_urgent=order_urgent,
        est_cost_cents=est_cost_cents,
        projection=projection,
    )


def build_workbench_v2(
    evaluations: Iterable[SkuEvaluationV2],
    policy: ReplenishmentPolicyV2,
    as_of: date | str,
    *,
    warehouse_id: str | None = None,
) -> dict[str, Any]:
    d0 = to_local_date(as_of)
    lines = tuple(sorted(evaluations, key=lambda e: e.sku_id))
    suggestions = tuple(e for e in lines if e.suggested_qty > 0)
    total_cost = sum(e.est_cost_cents for e in suggestions)
    budget_ok = total_cost <= policy.plan_budget_cents
    budget_exceeded = not budget_ok
    if budget_exceeded:
        error_code: str | None = ErrorCode.PLAN_EXCEEDS_BUDGET.value
    elif not suggestions:
        error_code = ErrorCode.NO_REPLENISH_NEEDED.value
    else:
        error_code = None

    action_stockouts = [e.stockout_date for e in suggestions if e.stockout_date is not None]
    earliest_stockout = min(action_stockouts) if action_stockouts else None
    summary = {
        "sku_total": len(lines),
        "suggestion_count": len(suggestions),
        "stockout_risk_count": sum(1 for e in lines if e.classification == "STOCKOUT_RISK"),
        "promo_stock_count": sum(1 for e in lines if e.classification == "PROMO_STOCK"),
        "urgent_order_count": sum(1 for e in suggestions if e.order_urgent),
        "earliest_stockout_date": earliest_stockout.isoformat() if earliest_stockout else None,
        "promo_days_total": sum(e.promo_days for e in lines),
        "total_cost_cents": total_cost,
        "budget_cents": policy.plan_budget_cents,
        "budget_ok": budget_ok,
        "budget_exceeded": budget_exceeded,
        "budget_utilization_pct": float(
            half_up_decimal(Decimal(total_cost) * Decimal(100) / Decimal(policy.plan_budget_cents), "0.1")
        ) if policy.plan_budget_cents > 0 else 0.0,
        "by_classification": {
            cls: sum(1 for e in lines if e.classification == cls)
            for cls in ("STOCKOUT_RISK", "PROMO_STOCK", "REGULAR", "HEALTHY", "SLOW_MOVING")
        },
    }
    calc_payload = {
        "policy_version": policy.version,
        "as_of": d0.isoformat(),
        "warehouse_id": warehouse_id,
        "lines": [
            {
                "sku_id": e.sku_id,
                "classification": e.classification,
                "base_daily": float(e.base_daily),
                "forecast_14d": e.forecast_14d,
                "safety_stock": e.safety_stock,
                "gap_qty": e.gap_qty,
                "suggested_qty": e.suggested_qty,
                "transport": e.transport,
                "arrival_date": e.arrival_date.isoformat() if e.arrival_date else None,
                "latest_order_date": e.latest_order_date.isoformat() if e.latest_order_date else None,
                "est_cost_cents": e.est_cost_cents,
            }
            for e in lines
        ],
        "total_cost_cents": total_cost,
    }
    plan_calc_id = "CALC-" + sha256_hex(canonical_json(calc_payload))[:19]
    return {
        "plan_calc_id": plan_calc_id,
        "policy_version": policy.version,
        "as_of": d0.isoformat(),
        "warehouse_id": warehouse_id,
        "policy": policy.to_dict(),
        "summary": summary,
        "lines": [line.to_dict() for line in lines],
        "suggestions": [line.to_dict() for line in suggestions],
        "total_cost_cents": total_cost,
        "budget_cents": policy.plan_budget_cents,
        "budget_ok": budget_ok,
        "budget_exceeded": budget_exceeded,
        "no_replenish_needed": not suggestions,
        "error_code": error_code,
    }
