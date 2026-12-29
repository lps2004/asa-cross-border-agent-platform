# -*- coding: utf-8 -*-
"""M6 Agentic RAG: gap-driven at-most-2-round retrieval with scoped cache and stop reasons."""
from __future__ import annotations

import copy
import json
import re
from typing import Any

from app.domain.errors import AppError, ErrorCode
from app.governance.cache import ScopedCache
from app.governance.scope import ScopeContext

_STOPWORDS = r"(请问|是什么|有哪些|怎么样|怎么|如何|吗|呢|请|一下|[？?，。,；;：:])"
_SYNONYMS = {
    "投诉": ("客诉", "差评", "complaint"),
    "补货": ("安全库存", "库存", "补货计划"),
    "履约": ("发货", "出库", "延迟发货", "承诺时效"),
    "贡献": ("毛利", "利润", "费用"),
    "退货": ("退款", "售后", "退货政策"),
    "预算": ("审批", "上限", "额度"),
}


def _as_of_key(as_of: Any) -> str:
    return as_of.isoformat() if hasattr(as_of, "isoformat") else str(as_of)


def _expand(query: str, extra: str = "") -> str:
    base = re.sub(_STOPWORDS, " ", query or "").strip() or (query or "")
    words = [base]
    for key, syns in _SYNONYMS.items():
        if key in base or any(s in base for s in syns):
            words.append(" ".join((key, *syns[:2])))
    if extra.strip():
        words.append(extra.strip())
    return " ".join(dict.fromkeys(w for w in words if w))


def _dedupe_hits(hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for hit in hits:
        key = str(hit.get("chunk_id") or hit.get("citation") or "")
        if key in seen:
            continue
        seen.add(key)
        out.append(hit)
    return out


class AgenticRAG:
    def __init__(self, knowledge: Any, cache: ScopedCache | None = None):
        self.knowledge = knowledge
        self.cache = cache

    def retrieve(
        self,
        query: str,
        *,
        tenant_id: str,
        env_id: str,
        as_of: Any,
        role_code: str | None = None,
        user_id: str | None = None,
        scope_warehouses: Any = None,
        scope_shops: Any = None,
        scope_customers: Any = None,
        top_k: int = 5,
        max_rounds: int = 2,
        retrieval_mode: str | None = None,
        subquestions: list[str] | None = None,
        min_hits: int = 1,
        budget: Any = None,
        scope: ScopeContext | None = None,
    ) -> dict[str, Any]:
        rounds_limit = int(max_rounds)
        if rounds_limit < 1 or rounds_limit > 2:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "max_rounds must be 1 or 2")
        if not isinstance(query, str) or not query.strip():
            raise AppError(ErrorCode.INVALID_ARGUMENT, "query is required")
        subs = [str(s).strip() for s in (subquestions or []) if str(s).strip()]
        cache_key = "agentic|" + json.dumps(
            {"as_of": _as_of_key(as_of), "q": query, "subs": subs, "top_k": int(top_k),
             "max_rounds": rounds_limit, "mode": retrieval_mode, "min_hits": int(min_hits)},
            ensure_ascii=False, sort_keys=True,
        )
        if self.cache is not None and scope is not None:
            cached = self.cache.get(scope, cache_key)
            if cached is not None:
                out = copy.deepcopy(cached)
                out["cache_hit"] = True
                return out
        search_kwargs = dict(
            tenant_id=tenant_id, env_id=env_id, as_of=as_of, role_code=role_code,
            user_id=user_id, scope_warehouses=scope_warehouses, scope_shops=scope_shops,
            scope_customers=scope_customers, top_k=top_k, retrieval_mode=retrieval_mode,
        )
        rounds_detail: list[dict[str, Any]] = []
        round1_hits = _dedupe_hits(list(self.knowledge.search(query, **search_kwargs)))
        unanswered: list[str] = []
        sub_hits: list[dict[str, Any]] = []
        for sub in subs:
            sh = _dedupe_hits(list(self.knowledge.search(sub, **search_kwargs)))
            if sh:
                sub_hits.extend(sh)
            else:
                unanswered.append(sub)
        hits = _dedupe_hits(round1_hits + sub_hits)
        rounds_detail.append({
            "round": 1, "query": query, "subquestions": subs,
            "strategy": "PRIMARY_SEARCH" if not subs else "PRIMARY_PLUS_SUBQUESTIONS",
            "hit_count": len(hits), "new_hits": len(hits),
        })
        gaps: list[str] = []
        if not hits:
            gaps.append("NO_EVIDENCE")
        elif len(hits) < int(min_hits):
            gaps.append("INSUFFICIENT_COVERAGE")
        for sub in unanswered:
            gaps.append(f"UNANSWERED_SUBQUESTION:{sub}")
        if not gaps:
            result = {
                "hits": hits, "rounds": 1, "sufficient": True, "gaps": [],
                "stop_reason": "SUFFICIENT", "rounds_detail": rounds_detail,
                "cache_hit": False,
            }
            self._maybe_cache(scope, cache_key, result)
            return result
        if rounds_limit < 2:
            result = {
                "hits": hits, "rounds": 1, "sufficient": False, "gaps": gaps,
                "stop_reason": "MAX_ROUNDS", "rounds_detail": rounds_detail,
                "cache_hit": False,
            }
            self._maybe_cache(scope, cache_key, result)
            return result
        if budget is not None:
            try:
                snap = budget.snapshot()
                if int(snap.get("tool_calls", 0)) >= int(snap.get("max_tool_calls", 0)):
                    result = {
                        "hits": hits, "rounds": 1, "sufficient": False, "gaps": gaps,
                        "stop_reason": "BUDGET_EXHAUSTED", "rounds_detail": rounds_detail,
                        "cache_hit": False,
                    }
                    return result  # never cache budget-truncated results
            except Exception:  # noqa: BLE001
                pass
        if not hits:
            strategy = "KEYWORD_EXPANSION"
        elif unanswered:
            strategy = "SUBQUESTION_REWRITE"
        else:
            strategy = "COVERAGE_BROADEN"
        rewritten = _expand(query, " ".join(unanswered))
        round2_hits = list(self.knowledge.search(rewritten or query, **search_kwargs))
        known = {str(h.get("chunk_id") or h.get("citation") or "") for h in hits}
        new_hits = [h for h in _dedupe_hits(round2_hits)
                    if str(h.get("chunk_id") or h.get("citation") or "") not in known]
        merged = _dedupe_hits(hits + new_hits)[: max(int(top_k), 1) * 2]
        rounds_detail.append({
            "round": 2, "query": rewritten or query, "strategy": strategy,
            "hit_count": len(round2_hits), "new_hits": len(new_hits),
        })
        remaining: list[str] = []
        if not merged:
            remaining.append("NO_EVIDENCE")
        elif len(merged) < int(min_hits):
            remaining.append("INSUFFICIENT_COVERAGE")
        if unanswered and not new_hits:
            for sub in unanswered:
                remaining.append(f"UNANSWERED_SUBQUESTION:{sub}")
        if not remaining:
            stop_reason, sufficient = "SUFFICIENT", True
        elif not new_hits:
            stop_reason, sufficient = "NO_NEW_EVIDENCE", False
        else:
            stop_reason, sufficient = "MAX_ROUNDS", False
        result = {
            "hits": merged, "rounds": 2, "sufficient": sufficient, "gaps": remaining,
            "stop_reason": stop_reason, "rounds_detail": rounds_detail, "cache_hit": False,
        }
        self._maybe_cache(scope, cache_key, result)
        return result

    def _maybe_cache(self, scope: ScopeContext | None, key: str, result: dict[str, Any]) -> None:
        if self.cache is not None and scope is not None:
            self.cache.set(scope, key, copy.deepcopy(result))