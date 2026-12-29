# -*- coding: utf-8 -*-
"""M5 test cleanup helpers (asa_intel_test only; audit_log append-only left intact)."""
from __future__ import annotations

from tests.m2_support import clean_intel_m2


def clean_intel_m5(db: str) -> None:
    clean_intel_m2(db)