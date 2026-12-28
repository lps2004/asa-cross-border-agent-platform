# -*- coding: utf-8 -*-
"""Replenishment domain rules (SP-2026-12-v1) — pure deterministic code.

All numbers use Decimal / integer cents; LLMs never calculate or redefine formulas.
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

REPLENISHABLE_CLASSES = frozenset({"STOCKOUT_RISK", "PROMO_STOCK", "REGULAR"})


@dataclass(frozen=True)
class SupplyPolicy:
    version: str = "SP-2026-12-v1"
    horizon_days: int = 14
    lookback_days: int = 28
    week_weights: tuple[Decimal, Decimal, Decimal] = (Decimal("0.5"), Decimal("0.3"), Decimal("0.2"))
    promo_uplift_bps: int = 2500
    safety_days: int = 5
    sea_days: int = 30
    air_days: int = 7
    stockout_risk_days: int = 7
    slow_moving_days: int = 60
    plan_budget_cents: int = 300000
    approval_ttl_minutes: int = 1440
    apply_window_minutes: int = 15

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> "SupplyPolicy":
        weights = payload.get("week_weights", [0.5, 0.3, 0.2])
        if len(weights) != 3:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "week_weights must contain 3 values")
        return cls(
            version=str(payload.get("version", cls.version)),
            horizon_days=int(payload.get("horizon_days", 14)),
            lookback_days=int(payload.get("lookback_days", 28)),
            week_weights=tuple(as_decimal(w) for w in weights),  # type: ignore[arg-type]
            promo_uplift_bps=int(payload.get("promo_uplift_bps", 2500)),
            safety_days=int(payload.get("safety_days", 5)),
            sea_days=int(payload.get("sea_days", 30)),
            air_days=int(payload.get("air_days", 7)),
            stockout_risk_days=int(payload.get("stockout_risk_days", 7)),
            slow_moving_days=int(payload.get("slow_moving_days", 60)),
            plan_budget_cents=int(payload.get("plan_budget_cents", 300000)),
            approval_ttl_minutes=int(payload.get("approval_ttl_minutes", 1440)),
            apply_window_minutes=int(payload.get("apply_window_minutes", 15)),
        )

    def to_payload(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "horizon_days": self.horizon_days,
            "lookback_days": self.lookback_days,
            "week_weights": [float(w) for w in self.week_weights],
            "promo_uplift_bps": self.promo_uplift_bps,
            "safety_days": self.safety_days,
            "sea_days": self.sea_days,
            "air_days": self.air_days,
            "stockout_risk_days": self.stockout_risk_days,
            "slow_moving_days": self.slow_moving_days,
            "plan_budget_cents": self.plan_budget_cents,
            "approval_ttl_minutes": self.approval_ttl_minutes,
            "apply_window_minutes": self.apply_window_minutes,
        }


@dataclass(frozen=True)
class SkuInput:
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
    promo_dates: Iterable[date] = frozenset()


@dataclass(frozen=True)
class ForecastResult:
    d1: Decimal
    d2: Decimal
    d3: Decimal
    base_daily: Decimal
    promo_days: int
    horizon_days: int
    forecast_qty: int
    forecast_14d: int
    safety_stock: int


@dataclass(frozen=True)
class SkuEvaluation:
    sku_id: str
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
    base_daily: Decimal
    promo_days: int
    forecast_14d: int
    safety_stock: int
    target_qty: int
    gap_qty: int
    coverage_days: Decimal
    classification: str
    reason: str
    rounded_gap: int
    moq_qty: int
    suggested_qty: int
    transport: str | None
    arrival_date: date | None
    est_cost_cents: int

    def coverage_text(self) -> str:
        return "INF" if self.coverage_days.is_infinite() else f"{self.coverage_days:.1f}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "sku_id": self.sku_id,
            "warehouse_id": self.warehouse_id,
            "supplier_id": self.supplier_id,
            "unit_cost_cents": self.unit_cost_cents,
            "moq": self.moq,
            "pack_size": self.pack_size,
            "on_hand_qty": self.on_hand_qty,
            "in_transit_qty": self.in_transit_qty,
            "reserved_qty": self.reserved_qty,
            "effective_supply": self.effective_supply,
            "d1": f"{self.d1:.2f}",
            "d2": f"{self.d2:.2f}",
            "d3": f"{self.d3:.2f}",
            "base_daily": f"{self.base_daily:.2f}",
            "promo_days": self.promo_days,
            "forecast_14d": self.forecast_14d,
            "safety_stock": self.safety_stock,
            "target_qty": self.target_qty,
            "gap_qty": self.gap_qty,
            "coverage_days": self.coverage_text(),
            "classification": self.classification,
            "reason": self.reason,
            "rounded_gap": self.rounded_gap,
            "moq_qty": self.moq_qty,
            "suggested_qty": self.suggested_qty,
            "transport": self.transport,
            "arrival_date": self.arrival_date.isoformat() if self.arrival_date else None,
            "est_cost_cents": self.est_cost_cents,
        }


@dataclass(frozen=True)
class ReplenishmentPlan:
    policy_version: str
    as_of: date
    warehouse_id: str | None
    lines: tuple[SkuEvaluation, ...]
    suggestions: tuple[SkuEvaluation, ...]
    total_cost_cents: int
    budget_cents: int
    budget_ok: bool
    no_replenish_needed: bool
    plan_calc_id: str
    budget_exceeded: bool
    error_code: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan_calc_id": self.plan_calc_id,
            "policy_version": self.policy_version,
            "as_of": self.as_of.isoformat(),
            "warehouse_id": self.warehouse_id,
            "lines": [line.to_dict() for line in self.lines],
            "suggestions": [line.to_dict() for line in self.suggestions],
            "total_cost_cents": self.total_cost_cents,
            "budget_cents": self.budget_cents,
            "budget_ok": self.budget_ok,
            "budget_exceeded": self.budget_exceeded,
            "no_replenish_needed": self.no_replenish_needed,
            "error_code": self.error_code,
        }


@dataclass(frozen=True)
class ArrivalDelayResult:
    arrival_day: int
    first_shortage_day: int | None
    recommended_action: str
    avoidable_explanation: bool
    notes: tuple[str, ...]
    narrative: str

    @property
    def stockout_day(self) -> int | None:
        return self.first_shortage_day

    def to_dict(self) -> dict[str, Any]:
        return {
            "arrival_day": self.arrival_day,
            "first_shortage_day": self.first_shortage_day,
            "recommended_action": self.recommended_action,
            "avoidable_explanation": self.avoidable_explanation,
            "notes": list(self.notes),
            "narrative": self.narrative,
        }


def forecast_demand(
    sales_by_date: Mapping[date, int | None],
    promo_dates: Iterable[date] | int,
    as_of: date | str,
    policy: SupplyPolicy,
    *,
    horizon_days: int | None = None,
) -> ForecastResult:
    """Compute base_daily / promo uplift / forecast per docs/02 §4.1."""
    d0 = to_local_date(as_of)
    horizon = policy.horizon_days if horizon_days is None else int(horizon_days)
    if horizon <= 0:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "horizon_days must be positive")
    lookback = policy.lookback_days
    values: dict[date, int] = {}
    for offset in range(lookback, 0, -1):
        day = d0 - timedelta(days=offset)
        if day not in sales_by_date or sales_by_date[day] is None:
            raise AppError(ErrorCode.DATA_INCOMPLETE, f"missing sales history for {day.isoformat()}")
        qty = int(sales_by_date[day])  # type: ignore[arg-type]
        if qty < 0:
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"negative sales qty for {day.isoformat()}")
        values[day] = qty

    def week_mean(start_offset: int, end_offset: int) -> Decimal:
        # offsets count days back from D0: 1..7 is d1, 8..14 is d2, 15..28 is d3.
        window = [Decimal(values[d0 - timedelta(days=i)]) for i in range(start_offset, end_offset + 1)]
        return sum(window, Decimal(0)) / Decimal(len(window))

    d1 = week_mean(1, 7)
    d2 = week_mean(8, 14)
    d3 = week_mean(15, lookback)
    weighted = policy.week_weights[0] * d1 + policy.week_weights[1] * d2 + policy.week_weights[2] * d3
    base_daily = half_up_decimal(weighted, "0.01")

    if isinstance(promo_dates, int):
        promo_days = max(0, int(promo_dates))
    else:
        promo_set = {to_local_date(d) for d in promo_dates}
        end = d0 + timedelta(days=horizon - 1)
        promo_days = sum(1 for d in promo_set if d0 <= d <= end)

    uplift = (
        as_decimal(base_daily) * Decimal(horizon)
        + Decimal(promo_days) * base_daily * Decimal(policy.promo_uplift_bps) / Decimal(10000)
    )
    forecast_qty = ceil_decimal(uplift)
    safety_stock = ceil_decimal(base_daily * Decimal(policy.safety_days))
    return ForecastResult(
        d1=d1, d2=d2, d3=d3, base_daily=base_daily, promo_days=promo_days,
        horizon_days=horizon, forecast_qty=forecast_qty, forecast_14d=forecast_qty,
        safety_stock=safety_stock,
    )


def classify_sku(
    *,
    effective_supply: int,
    base_daily: Decimal,
    coverage_days: Decimal,
    promo_days: int,
    gap_qty: int,
    policy: SupplyPolicy,
) -> tuple[str, str]:
    """Classification priority exactly as docs/02 §4.1."""
    if base_daily == 0 or coverage_days > Decimal(policy.slow_moving_days):
        return "SLOW_MOVING", "base_daily=0" if base_daily == 0 else f"coverage>{policy.slow_moving_days}"
    if coverage_days < Decimal(policy.stockout_risk_days):
        return "STOCKOUT_RISK", f"coverage<{policy.stockout_risk_days}"
    if promo_days > 0 and gap_qty > 0:
        return "PROMO_STOCK", "promo_days>0 and gap>0"
    if gap_qty <= 0:
        return "HEALTHY", "gap<=0"
    return "REGULAR", "no promo and gap>0"


def evaluate_sku(sku: SkuInput, policy: SupplyPolicy, as_of: date | str) -> SkuEvaluation:
    d0 = to_local_date(as_of)
    forecast = forecast_demand(sku.sales_by_date, sku.promo_dates, d0, policy)
    effective_supply = max(0, int(sku.on_hand_qty) - int(sku.reserved_qty)) + int(sku.in_transit_qty)
    target_qty = forecast.forecast_14d + forecast.safety_stock
    gap_qty = target_qty - effective_supply
    if forecast.base_daily == 0:
        coverage = Decimal("Infinity")
    else:
        coverage = half_up_decimal(Decimal(effective_supply) / forecast.base_daily, "0.1")
    classification, reason = classify_sku(
        effective_supply=effective_supply,
        base_daily=forecast.base_daily,
        coverage_days=coverage,
        promo_days=forecast.promo_days,
        gap_qty=gap_qty,
        policy=policy,
    )
    pack = int(sku.pack_size)
    if pack <= 0 or int(sku.moq) <= 0:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "moq and pack_size must be positive")
    moq_qty = ceil_div_int(int(sku.moq), pack) * pack
    rounded_gap = ceil_div_int(max(0, gap_qty), pack) * pack
    suggested_qty = 0
    transport: str | None = None
    arrival_date: date | None = None
    est_cost_cents = 0
    if classification in REPLENISHABLE_CLASSES and gap_qty > 0:
        suggested_qty = max(rounded_gap, moq_qty)
        transport = "air" if coverage < Decimal(policy.sea_days) else "sea"
        arrival_date = d0 + timedelta(days=policy.air_days if transport == "air" else policy.sea_days)
        est_cost_cents = suggested_qty * int(sku.unit_cost_cents)
    return SkuEvaluation(
        sku_id=sku.sku_id,
        warehouse_id=sku.warehouse_id,
        supplier_id=sku.supplier_id,
        unit_cost_cents=int(sku.unit_cost_cents),
        moq=int(sku.moq),
        pack_size=pack,
        on_hand_qty=int(sku.on_hand_qty),
        in_transit_qty=int(sku.in_transit_qty),
        reserved_qty=int(sku.reserved_qty),
        effective_supply=effective_supply,
        d1=forecast.d1,
        d2=forecast.d2,
        d3=forecast.d3,
        base_daily=forecast.base_daily,
        promo_days=forecast.promo_days,
        forecast_14d=forecast.forecast_14d,
        safety_stock=forecast.safety_stock,
        target_qty=target_qty,
        gap_qty=gap_qty,
        coverage_days=coverage,
        classification=classification,
        reason=reason,
        rounded_gap=rounded_gap,
        moq_qty=moq_qty,
        suggested_qty=suggested_qty,
        transport=transport,
        arrival_date=arrival_date,
        est_cost_cents=est_cost_cents,
    )


def build_plan(
    evaluations: Iterable[SkuEvaluation],
    policy: SupplyPolicy,
    as_of: date | str,
    *,
    warehouse_id: str | None = None,
) -> ReplenishmentPlan:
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
    calc_payload = {
        "policy_version": policy.version,
        "as_of": d0.isoformat(),
        "warehouse_id": warehouse_id,
        "lines": [
            {
                "sku_id": e.sku_id,
                "classification": e.classification,
                "gap_qty": e.gap_qty,
                "suggested_qty": e.suggested_qty,
                "transport": e.transport,
                "arrival_date": e.arrival_date.isoformat() if e.arrival_date else None,
                "est_cost_cents": e.est_cost_cents,
            }
            for e in lines
        ],
        "total_cost_cents": total_cost,
    }
    plan_calc_id = "CALC-" + sha256_hex(canonical_json(calc_payload))[:19]
    return ReplenishmentPlan(
        policy_version=policy.version,
        as_of=d0,
        warehouse_id=warehouse_id,
        lines=lines,
        suggestions=suggestions,
        total_cost_cents=total_cost,
        budget_cents=policy.plan_budget_cents,
        budget_ok=budget_ok,
        no_replenish_needed=not suggestions,
        plan_calc_id=plan_calc_id,
        budget_exceeded=budget_exceeded,
        error_code=error_code,
    )


def replenishment_quote(
    *,
    available_qty: int,
    demand_qty: int,
    safety_qty: int,
    inbound_qty: int,
    moq: int,
    pack_size: int,
) -> dict[str, int]:
    """Generic quote helper backing RG-01 / UAT-11."""
    if pack_size <= 0 or moq <= 0:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "moq and pack_size must be positive")
    gap = int(demand_qty) + int(safety_qty) - int(available_qty) - int(inbound_qty)
    rounded_gap = ceil_div_int(max(0, gap), pack_size) * pack_size
    moq_qty = ceil_div_int(moq, pack_size) * pack_size
    suggested = max(rounded_gap, moq_qty) if gap > 0 else 0
    return {
        "gap": gap,
        "rounded_gap": rounded_gap,
        "moq_qty": moq_qty,
        "suggested_qty": suggested,
    }


def cumulative_plan_balance(
    *,
    daily_demand: Decimal | str,
    days: int,
    safety_stock: int,
    available_qty: int,
    inbound_qty: int,
    suggested_qty: int,
) -> dict[str, int]:
    """RG-02: ceil cumulative demand, target = demand + safety, balance after plan."""
    demand = ceil_decimal(as_decimal(daily_demand) * Decimal(days))
    target = demand + int(safety_stock)
    balance_after_plan = int(available_qty) + int(inbound_qty) + int(suggested_qty) - demand
    return {
        "demand_7d": demand,
        "target_qty": target,
        "balance_after_plan": balance_after_plan,
        "balance_after_safety": balance_after_plan - int(safety_stock),
    }


def arrival_delay_stockout(
    *,
    available_qty: int,
    daily_demand: int,
    arrival_day: int,
    arrival_qty: int,
    horizon_days: int = 14,
) -> ArrivalDelayResult:
    """Simulate day-end stock and flag first shortage before a delayed arrival."""
    if horizon_days <= 0 or daily_demand < 0 or arrival_day < 0:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "invalid arrival-delay parameters")
    stock = int(available_qty)
    first: int | None = None
    for day in range(horizon_days):
        if day == arrival_day:
            stock += int(arrival_qty)
        stock -= int(daily_demand)
        if stock < 0:
            first = day
            break
    if first is None:
        return ArrivalDelayResult(
            arrival_day=arrival_day,
            first_shortage_day=None,
            recommended_action="NONE",
            avoidable_explanation=True,
            notes=("no shortage within horizon",),
            narrative="在给定观察期内没有发生缺货。",
        )
    notes = (
        f"D{first} 首次缺货",
        f"采购延至 D{arrival_day} 到货，早于到货已出现缺口",
        "不能把晚到采购解释为可避免断货",
    )
    return ArrivalDelayResult(
        arrival_day=arrival_day,
        first_shortage_day=first,
        recommended_action="URGENT_INVESTIGATION",
        avoidable_explanation=False,
        notes=notes,
        narrative=(
            f"按当前可用库存与日需求模拟，D{first} 首次缺货，"
            f"而补货 D{arrival_day} 才到；建议发起加急调查，不将晚到解释为可避免断货。"
        ),
    )