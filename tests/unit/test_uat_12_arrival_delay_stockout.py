# -*- coding: utf-8 -*-
"""UAT-12: delayed arrival to D8 -> first stockout on D6, escalate for urgent investigation."""
from __future__ import annotations

from app.rules.supply import arrival_delay_stockout


def test_arrival_delayed_to_d8_first_shortage_on_d6():
    result = arrival_delay_stockout(
        available_qty=6,
        daily_demand=1,
        arrival_day=8,
        arrival_qty=10,
        horizon_days=14,
    )
    assert result.first_shortage_day == 6
    assert result.recommended_action == "URGENT_INVESTIGATION"
    assert result.avoidable_explanation is False
    # Timeline proves the stockout would have happened before the delayed arrival.
    assert result.stockout_day < result.arrival_day
    assert any("D6" in note for note in result.notes)


def test_on_time_arrival_has_no_stockout():
    result = arrival_delay_stockout(
        available_qty=6, daily_demand=1, arrival_day=3, arrival_qty=10, horizon_days=14,
    )
    assert result.first_shortage_day is None
    assert result.recommended_action == "NONE"
    assert result.avoidable_explanation is True