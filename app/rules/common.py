# -*- coding: utf-8 -*-
"""Deterministic arithmetic and datetime helpers shared by M2 rules."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP
from zoneinfo import ZoneInfo

LOCAL_TZ = ZoneInfo("Asia/Shanghai")


def as_decimal(value: int | str | Decimal) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def half_up_int(numerator: int, denominator: int) -> int:
    """half_up(a/b) = (2a + b) // (2b), for non-negative integers."""
    if numerator < 0 or denominator <= 0:
        raise ValueError("half_up_int expects non-negative numerator and positive denominator")
    return (2 * numerator + denominator) // (2 * denominator)


def half_up_decimal(value: Decimal | int | str, quantum: str = "0.01") -> Decimal:
    return as_decimal(value).quantize(Decimal(quantum), rounding=ROUND_HALF_UP)


def ceil_decimal(value: Decimal | int | str) -> int:
    return int(as_decimal(value).to_integral_value(rounding=ROUND_CEILING))


def ceil_div_int(numerator: int, denominator: int) -> int:
    if denominator <= 0:
        raise ValueError("denominator must be positive")
    if numerator <= 0:
        return 0
    return -(-numerator // denominator)


def to_local_naive_datetime(value: datetime | date | str) -> datetime:
    """Normalize DB (naive Asia/Shanghai) datetimes or ISO strings to naive local wall time."""
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, date):
        dt = datetime(value.year, value.month, value.day)
    else:
        s = str(value).strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
    if dt.tzinfo is not None:
        dt = dt.astimezone(LOCAL_TZ).replace(tzinfo=None)
    return dt


def to_local_date(value: datetime | date | str) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    return to_local_naive_datetime(value).date()