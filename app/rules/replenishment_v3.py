# -*- coding: utf-8 -*-
"""Replenishment workbench rules (SP-2027-02-v3) — pure deterministic code.

v3 replaces the v2 assumption "all in-transit stock is available at projection
start" with batch-level ETA scheduling:

- Only `available_now = max(0, on_hand - reserved)` is sellable today.
- Every in-transit batch arrives on its ETA date and is added before that day's
  demand is consumed; batches arriving after the first stockout date cannot
  prevent that stockout.
- Batches with ETA inside the 14-day plan horizon may cover the plan-end target,
  but a separate bridge gap covers the period between the new order's arrival
  date and the plan horizon.
- Overdue / unbatched / batch-total-mismatch / beyond-projection in-transit is
  conservatively excluded from usable supply and surfaced as warnings.

SP-2027-01-v2 (replenishment_v2.py) and SP-2026-12-v1 (supply.py) stay frozen.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Iterable

from app.domain.errors import AppError, ErrorCode
from app.infrastructure.util import canonical_json, sha256_hex
from app.rules.common import (
    ceil_decimal,
    ceil_div_int,
    half_up_decimal,
    to_local_date,
)
from app.rules.replenishment_v2 import (
    ForecastV2,
    ReplenishmentPolicyV2,
    SkuEvaluationV2,
    SkuInputV2,
    forecast_demand_v2,
)
from app.rules.supply import REPLENISHABLE_CLASSES

V3_POLICY_VERSION = "SP-2027-02-v3"

BATCH_ON_TIME = "ON_TIME"
BATCH_LATE = "LATE"
BATCH_OVERDUE = "OVERDUE"
BATCH_AFTER_HORIZON = "AFTER_HORIZON"
BATCH_BEYOND_PROJECTION = "BEYOND_PROJECTION"
BATCH_MISMATCH = "MISMATCH"


@dataclass(frozen=True)
class ReplenishmentPolicyV3(ReplenishmentPolicyV2):
    """Same shared knobs as v2, with the v3 policy version."""

    version: str = V3_POLICY_VERSION


@dataclass(frozen=True)
class InboundBatch:
    batch_id: str
    qty: int
    eta_date: date
    transport_mode: str | None = None
    source_ref: str | None = None


@dataclass(frozen=True)
class SkuInputV3(SkuInputV2):
    inbound_batches: tuple[InboundBatch, ...] = ()


@dataclass(frozen=True)
class SkuEvaluationV3(SkuEvaluationV2):
    available_now: int = 0
    counted_in_transit_qty: int = 0
    on_time_in_transit_qty: int = 0
    late_in_transit_qty: int = 0
    after_horizon_in_transit_qty: int = 0
    overdue_in_transit_qty: int = 0
    unallocated_in_transit_qty: int = 0
    beyond_projection_in_transit_qty: int = 0
    in_transit_batch_total_qty: int = 0
    in_transit_mismatch: bool = False
    bridge_gap_qty: float = 0.0
    required_qty_raw: float = 0.0
    arrival_after_stockout: bool = False
    pre_arrival_stockout_days: int = 0
    in_transit_batches: tuple[dict[str, Any], ...] = ()
    supply_warnings: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        data = super().to_dict()
        data.update({
            "available_now": self.available_now,
            "counted_in_transit_qty": self.counted_in_transit_qty,
            "on_time_in_transit_qty": self.on_time_in_transit_qty,
            "late_in_transit_qty": self.late_in_transit_qty,
            "after_horizon_in_transit_qty": self.after_horizon_in_transit_qty,
            "overdue_in_transit_qty": self.overdue_in_transit_qty,
            "unallocated_in_transit_qty": self.unallocated_in_transit_qty,
            "beyond_projection_in_transit_qty": self.beyond_projection_in_transit_qty,
            "in_transit_batch_total_qty": self.in_transit_batch_total_qty,
            "in_transit_mismatch": self.in_transit_mismatch,
            "bridge_gap_qty": self.bridge_gap_qty,
            "required_qty_raw": self.required_qty_raw,
            "arrival_after_stockout": self.arrival_after_stockout,
            "pre_arrival_stockout_days": self.pre_arrival_stockout_days,
            "in_transit_batches": [dict(b) for b in self.in_transit_batches],
            "supply_warnings": [dict(w) for w in self.supply_warnings],
        })
        return data


def _validate_batches(batches: Iterable[InboundBatch]) -> list[InboundBatch]:
    out: list[InboundBatch] = []
    seen: set[str] = set()
    for raw in batches:
        batch_id = str(raw.batch_id or "").strip()
        if not batch_id:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "inbound batch_id is required")
        if batch_id in seen:
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"duplicate inbound batch_id {batch_id}")
        seen.add(batch_id)
        qty = int(raw.qty)
        if qty <= 0:
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"inbound batch {batch_id} qty must be positive")
        eta = to_local_date(raw.eta_date)
        out.append(InboundBatch(
            batch_id=batch_id,
            qty=qty,
            eta_date=eta,
            transport_mode=raw.transport_mode,
            source_ref=raw.source_ref,
        ))
    out.sort(key=lambda b: (b.eta_date, b.batch_id))
    return out


def _future_promo_dates(sku: SkuInputV3, d0: date) -> set[date]:
    return {to_local_date(d) for d in sku.calendar_promo_dates if to_local_date(d) >= d0}


def _simulate_baseline(
    *,
    d0: date,
    available_now: int,
    batches: list[InboundBatch],
    future_promo_dates: set[date],
    base_daily: Decimal,
    promo_uplift_bps: int,
    projection_days: int,
) -> tuple[date | None, list[dict[str, Any]], list[Decimal], list[bool]]:
    """Simulate the no-new-order baseline with ETA batch arrivals before demand."""
    promo_per_day = base_daily * Decimal(promo_uplift_bps) / Decimal(10000)
    arrivals_by_day: dict[date, int] = {}
    for b in batches:
        arrivals_by_day[b.eta_date] = arrivals_by_day.get(b.eta_date, 0) + int(b.qty)
    inventory = Decimal(available_now)
    stockout_date: date | None = None
    points: list[dict[str, Any]] = []
    demands: list[Decimal] = []
    promos: list[bool] = []
    for offset in range(projection_days):
        day = d0 + timedelta(days=offset)
        promo = day in future_promo_dates
        demand = base_daily + (promo_per_day if promo else Decimal(0))
        inbound_qty = arrivals_by_day.get(day, 0)
        inventory += Decimal(inbound_qty)
        inventory -= demand
        if stockout_date is None and inventory < 0:
            stockout_date = day
        points.append({
            "date": day.isoformat(),
            "demand_qty": float(half_up_decimal(demand, "0.01")),
            "baseline_qty": float(half_up_decimal(inventory, "0.01")),
            "planned_qty": float(half_up_decimal(inventory, "0.01")),
            "promo": promo,
            "arrival_qty": 0,
            "inbound_arrival_qty": inbound_qty,
        })
        demands.append(demand)
        promos.append(promo)
    return stockout_date, points, demands, promos


def _coverage_days_base(
    *,
    d0: date,
    available_now: int,
    batches: list[InboundBatch],
    base_daily: Decimal,
    max_days: int = 365,
) -> Decimal | None:
    """Coverage under base daily demand only, with ETA batch arrivals.

    With zero batches this reproduces v2's effective_supply / base_daily
    (rounded half-up to 0.1) without relying on a misleading static supply.
    """
    if base_daily <= 0:
        return None
    arrivals_by_day: dict[date, int] = {}
    for b in batches:
        if (b.eta_date - d0).days < max_days:
            arrivals_by_day[b.eta_date] = arrivals_by_day.get(b.eta_date, 0) + int(b.qty)
    before = Decimal(available_now)
    for offset in range(max_days):
        day = d0 + timedelta(days=offset)
        before += Decimal(arrivals_by_day.get(day, 0))
        after = before - base_daily
        if after < 0:
            coverage = Decimal(offset) + max(Decimal(0), before) / base_daily
            return half_up_decimal(coverage, "0.1")
        before = after
    return Decimal(max_days)


def _classify_v3(
    *,
    base_daily: Decimal,
    coverage: Decimal | None,
    promo_days: int,
    required_raw: Decimal,
    policy: ReplenishmentPolicyV3,
) -> tuple[str, str]:
    if base_daily == 0:
        return "SLOW_MOVING", "base_daily=0"
    assert coverage is not None
    if coverage > Decimal(policy.slow_moving_days):
        return "SLOW_MOVING", f"coverage>{policy.slow_moving_days}"
    if coverage < Decimal(policy.stockout_risk_days):
        return "STOCKOUT_RISK", f"coverage<{policy.stockout_risk_days}"
    if promo_days > 0 and required_raw > 0:
        return "PROMO_STOCK", "promo_days>0 and required>0"
    if required_raw <= 0:
        return "HEALTHY", "required<=0"
    return "REGULAR", "no promo and required>0"


def _batch_dict(b: InboundBatch, status: str, *, late_days: int = 0) -> dict[str, Any]:
    return {
        "batch_id": b.batch_id,
        "qty": int(b.qty),
        "eta_date": b.eta_date.isoformat(),
        "transport_mode": b.transport_mode,
        "source_ref": b.source_ref,
        "status": status,
        "late_days": late_days,
    }


def evaluate_sku_v3(sku: SkuInputV3, policy: ReplenishmentPolicyV3, as_of: date | str) -> SkuEvaluationV3:
    d0 = to_local_date(as_of)
    pack = int(sku.pack_size)
    moq = int(sku.moq)
    if pack <= 0 or moq <= 0:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "moq and pack_size must be positive")

    forecast: ForecastV2 = forecast_demand_v2(
        sku.sales_by_date, sku.promo_flag_dates, sku.calendar_promo_dates, d0, policy,
    )
    base_daily = forecast.base_daily
    available_now = max(0, int(sku.on_hand_qty) - int(sku.reserved_qty))
    in_transit_total = int(sku.in_transit_qty)
    if available_now < 0:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "reserved_qty must not exceed on_hand_qty")
    batches = _validate_batches(sku.inbound_batches)
    batch_total = sum(b.qty for b in batches)
    unallocated = max(0, in_transit_total - batch_total)
    mismatch = batch_total > in_transit_total

    projection_days = policy.projection_days
    projection_end = d0 + timedelta(days=projection_days - 1)
    horizon_end = d0 + timedelta(days=policy.horizon_days - 1)

    warnings: list[dict[str, Any]] = []
    batch_records: list[dict[str, Any]] = []
    valid_batches: list[InboundBatch] = []
    overdue_qty = 0
    beyond_projection_qty = 0

    if mismatch:
        warnings.append({
            "code": "IN_TRANSIT_MISMATCH",
            "message": (
                f"批次合计 {batch_total} 件大于在途合计数 {in_transit_total} 件，数据不一致；"
                "该 SKU 在途批次全部保守不计入，请核对 WMS/ASN 入库批次。"
            ),
            "qty": batch_total,
            "in_transit_qty": in_transit_total,
        })
        for b in batches:
            batch_records.append(_batch_dict(b, BATCH_MISMATCH))
    else:
        if unallocated > 0:
            warnings.append({
                "code": "UNBATCHED_IN_TRANSIT",
                "message": (
                    f"在途合计 {in_transit_total} 件，已分批 {batch_total} 件，差额 {unallocated} 件"
                    "没有批次 ETA，不纳入可用供给，请先补全入库批次。"
                ),
                "qty": unallocated,
                "in_transit_qty": in_transit_total,
                "batch_total_qty": batch_total,
            })
        for b in batches:
            if b.eta_date < d0:
                overdue_qty += b.qty
                batch_records.append(_batch_dict(b, BATCH_OVERDUE))
            elif b.eta_date > projection_end:
                beyond_projection_qty += b.qty
                batch_records.append(_batch_dict(b, BATCH_BEYOND_PROJECTION))
            else:
                valid_batches.append(b)

        if overdue_qty > 0:
            warnings.append({
                "code": "OVERDUE_IN_TRANSIT",
                "message": f"逾期未到在途 {overdue_qty} 件（ETA 早于数据时点 {d0.isoformat()}），不计入在库/及时供给，请催货或核对批次。",
                "qty": overdue_qty,
            })
        if beyond_projection_qty > 0:
            warnings.append({
                "code": "INBOUND_BEYOND_PROJECTION",
                "message": f"远期在途 {beyond_projection_qty} 件预计到货日超过 {projection_days} 天投影窗口，未纳入本次目标与投影。",
                "qty": beyond_projection_qty,
            })

    # 1) Baseline simulation with ETA batches -> stockout date & demand stream.
    baseline_batches = valid_batches if not mismatch else []
    stockout_date, _, demands, _promos = _simulate_baseline(
        d0=d0,
        available_now=available_now,
        batches=baseline_batches,
        future_promo_dates=_future_promo_dates(sku, d0),
        base_daily=base_daily,
        promo_uplift_bps=forecast.promo_uplift_bps,
        projection_days=projection_days,
    )

    # 2) Classify batches against stockout date and horizon; compute counted supply.
    on_time_qty = 0
    late_qty = 0
    after_horizon_qty = 0
    counted_qty = 0
    if not mismatch:
        for b in valid_batches:
            is_late = stockout_date is not None and b.eta_date > stockout_date
            if is_late:
                late_days = (b.eta_date - stockout_date).days
                late_qty += b.qty
                status = BATCH_LATE
            elif b.eta_date <= horizon_end:
                on_time_qty += b.qty
                status = BATCH_ON_TIME
            else:
                after_horizon_qty += b.qty
                status = BATCH_AFTER_HORIZON
            if b.eta_date <= horizon_end:
                counted_qty += b.qty
            batch_records.append(_batch_dict(b, status, late_days=late_days if is_late else 0))
            if is_late:
                warnings.append({
                    "code": "LATE_IN_TRANSIT",
                    "message": (
                        f"迟到在途 {b.batch_id}：{b.qty} 件预计 {b.eta_date.isoformat()} 到货，"
                        f"晚于预计断货日 {stockout_date.isoformat()} {late_days} 天；不能避免本次断货，"
                        "请催货/调拨或补足订单到货前过渡缺口。"
                    ),
                    "batch_id": b.batch_id,
                    "qty": b.qty,
                    "eta_date": b.eta_date.isoformat(),
                    "late_days": late_days,
                    "stockout_date": stockout_date.isoformat(),
                    "counted_in_horizon": b.eta_date <= horizon_end,
                })
        if after_horizon_qty > 0:
            warnings.append({
                "code": "INBOUND_AFTER_HORIZON",
                "message": (
                    f"计划期外在途 {after_horizon_qty} 件预计到货晚于 {policy.horizon_days} 天计划期"
                    f"（{horizon_end.isoformat()}），仅进入 {projection_days} 天投影，不抵扣本周期目标。"
                ),
                "qty": after_horizon_qty,
            })
    else:
        valid_batches = []

    counted_qty = counted_qty if not mismatch else 0
    effective_supply = available_now + counted_qty

    # 3) Transport choice, safety stock, target and dual gap.
    coverage: Decimal | None
    if base_daily == 0:
        coverage = None
        transport_candidate: str | None = None
        lead_time_days = 0
        lead_sigma = Decimal("0.00")
        safety_stock = 0
    else:
        coverage = _coverage_days_base(
            d0=d0,
            available_now=available_now,
            batches=valid_batches,
            base_daily=base_daily,
        )
        if stockout_date is None:
            transport_candidate = "sea"
        else:
            days_to_stockout = (stockout_date - d0).days
            transport_candidate = "sea" if days_to_stockout >= int(policy.sea_days) else "air"
        lead_time_days = policy.air_days if transport_candidate == "air" else policy.sea_days
        lead_sigma = policy.air_lead_sigma_days if transport_candidate == "air" else policy.sea_lead_sigma_days
        safety_raw = policy.z_score * (
            Decimal(lead_time_days) * forecast.demand_sigma * forecast.demand_sigma
            + base_daily * base_daily * lead_sigma * lead_sigma
        ).sqrt()
        safety_stock = ceil_decimal(safety_raw)

    target_qty = forecast.forecast_14d + safety_stock
    gap_qty = target_qty - effective_supply
    target_gap_raw = Decimal(max(0, gap_qty))

    # 4) Bridge gap: from new-order arrival through the plan horizon, after ETA
    #    batch arrivals; late batches count at their real ETA, never earlier.
    bridge_raw = Decimal(0)
    horizon_days = int(policy.horizon_days)
    if base_daily > 0 and lead_time_days <= horizon_days - 1:
        arrival_offset = int(lead_time_days)
        arrivals_by_offset: dict[int, int] = {}
        for b in valid_batches:
            off = (b.eta_date - d0).days
            if 0 <= off <= horizon_days - 1:
                arrivals_by_offset[off] = arrivals_by_offset.get(off, 0) + b.qty
        cum_demand = Decimal(0)
        for offset in range(horizon_days):
            cum_demand += demands[offset] if offset < len(demands) else base_daily
            if offset < arrival_offset:
                continue
            cum_arrivals = sum(qty for off, qty in arrivals_by_offset.items() if off <= offset)
            deficit = cum_demand - Decimal(available_now) - Decimal(cum_arrivals)
            if deficit > bridge_raw:
                bridge_raw = deficit

    required_raw = max(target_gap_raw, bridge_raw, Decimal(0))
    classification, reason = _classify_v3(
        base_daily=base_daily,
        coverage=coverage,
        promo_days=forecast.promo_days,
        required_raw=required_raw,
        policy=policy,
    )

    moq_qty = ceil_div_int(moq, pack) * pack
    rounded_gap = ceil_div_int(max(0, gap_qty), pack) * pack
    suggested_qty = 0
    transport: str | None = None
    arrival_date: date | None = None
    est_cost_cents = 0
    if classification in REPLENISHABLE_CLASSES and required_raw > 0:
        rounded_required = ceil_div_int(int(ceil_decimal(required_raw)), pack) * pack
        suggested_qty = max(rounded_required, moq_qty)
        transport = transport_candidate
        arrival_date = d0 + timedelta(days=lead_time_days)
        est_cost_cents = suggested_qty * int(sku.unit_cost_cents)

    # 5) Full projection: baseline (ETA batches) and planned (+ new order arrival).
    future_promos = _future_promo_dates(sku, d0)
    promo_per_day = base_daily * Decimal(forecast.promo_uplift_bps) / Decimal(10000)
    arrivals_by_day: dict[date, int] = {}
    for b in baseline_batches:
        arrivals_by_day[b.eta_date] = arrivals_by_day.get(b.eta_date, 0) + b.qty
    inventory = Decimal(available_now)
    planned = Decimal(available_now)
    sim_stockout: date | None = None
    stockout_after_plan: date | None = None
    points: list[dict[str, Any]] = []
    for offset in range(projection_days):
        day = d0 + timedelta(days=offset)
        promo = day in future_promos
        demand = base_daily + (promo_per_day if promo else Decimal(0))
        inbound_qty = arrivals_by_day.get(day, 0)
        inventory += Decimal(inbound_qty)
        inventory -= demand
        planned += Decimal(inbound_qty)
        arrival_qty = 0
        if arrival_date is not None and day == arrival_date and suggested_qty > 0:
            planned += Decimal(suggested_qty)
            arrival_qty = suggested_qty
        planned -= demand
        if sim_stockout is None and inventory < 0:
            sim_stockout = day
        if stockout_after_plan is None and planned < 0:
            stockout_after_plan = day
        points.append({
            "date": day.isoformat(),
            "demand_qty": float(half_up_decimal(demand, "0.01")),
            "baseline_qty": float(half_up_decimal(inventory, "0.01")),
            "planned_qty": float(half_up_decimal(planned, "0.01")),
            "promo": promo,
            "arrival_qty": arrival_qty,
            "inbound_arrival_qty": inbound_qty,
        })
    stockout_date = sim_stockout
    if suggested_qty == 0:
        stockout_after_plan = stockout_date

    latest_order_date: date | None = None
    order_urgent = False
    if suggested_qty > 0 and stockout_date is not None:
        latest_order_date = stockout_date - timedelta(days=lead_time_days)
        order_urgent = latest_order_date <= d0

    arrival_after_stockout = bool(
        suggested_qty > 0 and stockout_date is not None and arrival_date is not None and arrival_date > stockout_date
    )
    pre_arrival_stockout_days = (
        (arrival_date - stockout_date).days
        if arrival_after_stockout and arrival_date is not None and stockout_date is not None
        else 0
    )
    if arrival_after_stockout and arrival_date is not None and stockout_date is not None:
        transport_text = "空运" if transport == "air" else "海运"
        warnings.append({
            "code": "ARRIVAL_AFTER_STOCKOUT",
            "message": (
                f"最早{transport_text}预计 {arrival_date.isoformat()} 到货，晚于预计断货日 "
                f"{stockout_date.isoformat()} {pre_arrival_stockout_days} 天；需同步催在途/调拨/加急。"
            ),
            "arrival_date": arrival_date.isoformat(),
            "stockout_date": stockout_date.isoformat(),
            "days": pre_arrival_stockout_days,
        })

    # 6) Add batches that arrive inside projection but after stockout/horizon labels
    #    already added in step 2; records stay ordered by (eta_date, batch_id).
    batch_records.sort(key=lambda r: (r["eta_date"], r["batch_id"]))

    return SkuEvaluationV3(
        sku_id=sku.sku_id,
        title=sku.title,
        warehouse_id=sku.warehouse_id,
        supplier_id=sku.supplier_id,
        unit_cost_cents=int(sku.unit_cost_cents),
        moq=moq,
        pack_size=pack,
        on_hand_qty=int(sku.on_hand_qty),
        in_transit_qty=in_transit_total,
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
        projection=tuple(points),
        available_now=available_now,
        counted_in_transit_qty=counted_qty,
        on_time_in_transit_qty=on_time_qty,
        late_in_transit_qty=late_qty,
        after_horizon_in_transit_qty=after_horizon_qty,
        overdue_in_transit_qty=overdue_qty,
        unallocated_in_transit_qty=unallocated if not mismatch else 0,
        beyond_projection_in_transit_qty=beyond_projection_qty,
        in_transit_batch_total_qty=batch_total,
        in_transit_mismatch=mismatch,
        bridge_gap_qty=float(half_up_decimal(bridge_raw, "0.01")),
        required_qty_raw=float(half_up_decimal(required_raw, "0.01")),
        arrival_after_stockout=arrival_after_stockout,
        pre_arrival_stockout_days=pre_arrival_stockout_days,
        in_transit_batches=tuple(batch_records),
        supply_warnings=tuple(warnings),
    )


def build_workbench_v3(
    evaluations: Iterable[SkuEvaluationV3],
    policy: ReplenishmentPolicyV3,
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
        "in_transit_warning_sku_count": sum(
            1 for e in lines
            if any(w["code"] != "ARRIVAL_AFTER_STOCKOUT" for w in e.supply_warnings)
        ),
        "late_in_transit_sku_count": sum(1 for e in lines if e.late_in_transit_qty > 0),
        "late_in_transit_qty_total": sum(e.late_in_transit_qty for e in lines),
        "on_time_in_transit_qty_total": sum(e.on_time_in_transit_qty for e in lines),
        "overdue_in_transit_sku_count": sum(1 for e in lines if e.overdue_in_transit_qty > 0),
        "unallocated_in_transit_sku_count": sum(1 for e in lines if e.unallocated_in_transit_qty > 0),
        "arrival_after_stockout_count": sum(1 for e in suggestions if e.arrival_after_stockout),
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
                "available_now": e.available_now,
                "counted_in_transit_qty": e.counted_in_transit_qty,
                "on_time_in_transit_qty": e.on_time_in_transit_qty,
                "late_in_transit_qty": e.late_in_transit_qty,
                "overdue_in_transit_qty": e.overdue_in_transit_qty,
                "unallocated_in_transit_qty": e.unallocated_in_transit_qty,
                "in_transit_mismatch": e.in_transit_mismatch,
                "arrival_after_stockout": e.arrival_after_stockout,
                "in_transit_batches": [
                    {"batch_id": b["batch_id"], "qty": b["qty"], "eta_date": b["eta_date"], "status": b["status"]}
                    for b in e.in_transit_batches
                ],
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