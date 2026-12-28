# -*- coding: utf-8 -*-
"""ID format validators for v0.3 fixture/control identifiers."""
from __future__ import annotations

import re

_TENANT_RE = re.compile(r"^TNT-\d{6}$")
_ENV_RE = re.compile(r"^ENV-\d{6}$")
_USER_RE = re.compile(r"^(U-\d{4}|A-\d{2})$")


def is_valid_tenant_id(value: str) -> bool:
    return isinstance(value, str) and bool(_TENANT_RE.match(value))


def is_valid_env_id(value: str) -> bool:
    return isinstance(value, str) and bool(_ENV_RE.match(value))


def is_valid_user_id(value: str) -> bool:
    return isinstance(value, str) and bool(_USER_RE.match(value))