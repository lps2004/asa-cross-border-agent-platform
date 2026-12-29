# -*- coding: utf-8 -*-
"""M6 versioned skill registry."""
from app.skills.registry import (
    BUILTIN_SKILLS,
    authorize_skill,
    list_skills,
    load_skill,
    register_skill,
    sync_builtin_skills,
)

__all__ = [
    "BUILTIN_SKILLS", "authorize_skill", "list_skills", "load_skill", "register_skill",
    "sync_builtin_skills",
]