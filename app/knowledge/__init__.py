# -*- coding: utf-8 -*-
"""Minimal tenant/version-aware knowledge retrieval for M2."""
from __future__ import annotations

import json
import math
import os
import re
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Iterable

from app.domain.errors import AppError, ErrorCode
from app.infrastructure.db import business_connect
from app.infrastructure.util import parse_iso_to_db, format_db_iso, sha256_hex
from app.rules.common import to_local_naive_datetime

_TOKEN_RE = re.compile(r"[a-z0-9_]+|[\u4e00-\u9fff]+")
_ASCII_WORD_RE = re.compile(r"[a-z0-9_]+")


def tokenize(text: str) -> list[str]:
    """ASCII words + CJK bigrams (plus single chars for one-char runs)."""
    tokens: list[str] = []
    for raw in _TOKEN_RE.findall((text or "").lower()):
        if _ASCII_WORD_RE.fullmatch(raw):
            tokens.append(raw)
        else:
            if len(raw) == 1:
                tokens.append(raw)
            else:
                tokens.extend(raw[i:i + 2] for i in range(len(raw) - 1))
    return tokens


def chunk_text(text: str, max_chars: int = 240) -> list[str]:
    raw = (text or "").replace("\r\n", "\n").strip()
    if not raw:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "document text is empty")
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n|\n", raw) if p.strip()]
    chunks: list[str] = []
    current = ""
    for para in paragraphs:
        if len(para) > max_chars:
            if current:
                chunks.append(current)
                current = ""
            for start in range(0, len(para), max_chars):
                chunks.append(para[start:start + max_chars].strip())
            continue
        candidate = f"{current}\n{para}".strip() if current else para
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                chunks.append(current)
            current = para
    if current:
        chunks.append(current)
    return [c for c in chunks if c]


class KnowledgeService:
    def __init__(self, database: str | None = None):
        self.database = database

    def _connect(self, *, autocommit: bool = False):
        return business_connect("intel", self.database, autocommit=autocommit, dict_cursor=True)

    @staticmethod
    def _chunk_id(doc_id: str, version: int, seq: int) -> str:
        cid = f"{doc_id}:v{version}#c{seq}"
        if len(cid) > 24:
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"chunk_id exceeds 24 chars: {cid}")
        return cid

    def ingest_document(
        self,
        *,
        doc_id: str,
        tenant_id: str,
        env_id: str,
        title: str,
        version: int,
        valid_from: datetime | str,
        valid_until: datetime | str | None,
        scope: dict[str, Any],
        text: str,
        status: str = "ACTIVE",
    ) -> dict[str, Any]:
        for label, value in (("doc_id", doc_id), ("tenant_id", tenant_id), ("env_id", env_id), ("title", title)):
            if not isinstance(value, str) or not value.strip():
                raise AppError(ErrorCode.INVALID_ARGUMENT, f"{label} is required")
        if len(doc_id) > 24:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "doc_id must be <= 24 chars")
        if int(version) < 1:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "version must be >= 1")
        if status not in {"ACTIVE", "ARCHIVED"}:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "status must be ACTIVE or ARCHIVED")
        if not isinstance(scope, dict):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "scope must be a JSON object")
        vf = to_local_naive_datetime(valid_from)
        vu = to_local_naive_datetime(valid_until) if valid_until is not None else None
        if vu is not None and vu <= vf:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "valid_until must be after valid_from")
        text_clean = text.strip()
        content_hash = sha256_hex(text_clean)
        chunks = chunk_text(text_clean)
        scope_text = json.dumps(scope, ensure_ascii=False, sort_keys=True)
        now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
        conn = self._connect(autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT tenant_id, env_id, status FROM knowledge_docs WHERE doc_id=%s",
                    (doc_id,),
                )
                doc = cur.fetchone()
                if doc:
                    if doc["tenant_id"] != tenant_id or doc["env_id"] != env_id:
                        raise AppError(ErrorCode.INVALID_ARGUMENT, "doc_id already belongs to another tenant/env")
                    if doc["status"] != status:
                        cur.execute("UPDATE knowledge_docs SET status=%s WHERE doc_id=%s", (status, doc_id))
                else:
                    cur.execute(
                        "INSERT INTO knowledge_docs (doc_id, tenant_id, env_id, title, status, created_at) "
                        "VALUES (%s,%s,%s,%s,%s,%s)",
                        (doc_id, tenant_id, env_id, title, status, now),
                    )
                cur.execute(
                    "SELECT content_hash FROM knowledge_versions WHERE doc_id=%s AND version=%s",
                    (doc_id, int(version)),
                )
                existing = cur.fetchone()
                if existing:
                    if existing["content_hash"] != content_hash:
                        raise AppError(
                            ErrorCode.KNOWLEDGE_VERSION_CONFLICT,
                            "knowledge version is immutable; ingest a new version instead",
                        )
                    cur.execute(
                        "SELECT chunk_id, seq, text, token_count FROM knowledge_chunks "
                        "WHERE doc_id=%s AND version=%s ORDER BY seq",
                        (doc_id, int(version)),
                    )
                    rows = list(cur.fetchall())
                    conn.commit()
                    return {
                        "doc_id": doc_id, "version": int(version), "content_hash": content_hash,
                        "created": False, "scope": scope, "status": status,
                        "chunks": [
                            {
                                "chunk_id": r["chunk_id"], "seq": int(r["seq"]), "text": r["text"],
                                "token_count": int(r["token_count"]), "citation": r["chunk_id"],
                            }
                            for r in rows
                        ],
                    }
                cur.execute(
                    "INSERT INTO knowledge_versions "
                    "(doc_id, version, valid_from, valid_until, scope_json, content_hash, created_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s)",
                    (doc_id, int(version), vf, vu, scope_text, content_hash, now),
                )
                created_chunks = []
                for seq, chunk in enumerate(chunks, start=1):
                    cid = self._chunk_id(doc_id, int(version), seq)
                    tokens = tokenize(chunk)
                    token_count = max(1, len(tokens))
                    cur.execute(
                        "INSERT INTO knowledge_chunks "
                        "(chunk_id, doc_id, version, seq, text, token_count, scope_json, embedding_json, "
                        "index_status, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,NULL,'INDEXED',%s)",
                        (cid, doc_id, int(version), seq, chunk, token_count, scope_text, now),
                    )
                    created_chunks.append({
                        "chunk_id": cid, "seq": seq, "text": chunk,
                        "token_count": token_count, "citation": cid,
                    })
            conn.commit()
            return {
                "doc_id": doc_id, "version": int(version), "content_hash": content_hash,
                "created": True, "scope": scope, "status": status, "chunks": created_chunks,
            }
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def archive_document(self, doc_id: str, tenant_id: str, env_id: str) -> bool:
        conn = self._connect(autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE knowledge_docs SET status='ARCHIVED' "
                    "WHERE doc_id=%s AND tenant_id=%s AND env_id=%s",
                    (doc_id, tenant_id, env_id),
                )
                changed = cur.rowcount > 0
            conn.commit()
            return changed
        finally:
            conn.close()

    @staticmethod
    def _scope_allows(
        scope: dict[str, Any],
        *,
        role_code: str | None,
        user_id: str | None,
        scope_warehouses: Iterable[str] | None,
        tenant_id: str | None = None,
        env_id: str | None = None,
        scope_shops: Iterable[str] | None = None,
        scope_customers: Iterable[str] | None = None,
    ) -> bool:
        if scope.get("tenant_id") not in (None, "") and tenant_id is not None and scope["tenant_id"] != tenant_id:
            return False
        if scope.get("env_id") not in (None, "") and env_id is not None and scope["env_id"] != env_id:
            return False
        roles = scope.get("roles")
        if isinstance(roles, list) and roles:
            if role_code not in roles:
                return False
        users = scope.get("users")
        if isinstance(users, list) and users:
            if user_id not in users:
                return False
        for dimension, caller_values, caller_scope in (
            ("warehouses", scope_warehouses, "warehouses"),
            ("shops", scope_shops, "shops"),
            ("customers", scope_customers, "customers"),
        ):
            allowed = scope.get(caller_scope)
            if isinstance(allowed, list) and allowed:
                caller = set(caller_values or [])
                if not caller.intersection(set(str(w) for w in allowed)):
                    return False
        return True

    @staticmethod
    def _bm25_hits(query: str, candidates: list[dict[str, Any]], top_k: int) -> list[dict[str, Any]]:
        q_tokens = tokenize(query)
        if not q_tokens:
            return []
        doc_tokens = {c["chunk_id"]: tokenize(c["text"]) for c in candidates}
        n_docs = len(candidates)
        avgdl = sum(len(t) for t in doc_tokens.values()) / max(1, n_docs)
        df: Counter[str] = Counter()
        for toks in doc_tokens.values():
            for tok in set(toks):
                df[tok] += 1
        k1, b = 1.5, 0.75
        q_lower = query.lower()
        scored: list[tuple[float, dict[str, Any]]] = []
        for cand in candidates:
            toks = doc_tokens[cand["chunk_id"]]
            tf = Counter(toks)
            dl = len(toks) or 1
            score = 0.0
            for qt in set(q_tokens):
                f = tf.get(qt, 0)
                if f <= 0:
                    continue
                idf = math.log(1.0 + (n_docs - df[qt] + 0.5) / (df[qt] + 0.5))
                score += idf * (f * (k1 + 1)) / (f + k1 * (1 - b + b * dl / avgdl))
            if q_lower and q_lower in cand["text"].lower():
                score += 1.0
            if score > 0:
                scored.append((score, cand))
        scored.sort(key=lambda item: (-item[0], item[1]["chunk_id"]))
        return [{**cand, "score": round(score, 6)} for score, cand in scored[:top_k]]

    def search(
        self,
        query: str,
        *,
        tenant_id: str,
        env_id: str,
        as_of: datetime | str,
        role_code: str | None = None,
        user_id: str | None = None,
        scope_warehouses: Iterable[str] | None = None,
        scope_shops: Iterable[str] | None = None,
        scope_customers: Iterable[str] | None = None,
        top_k: int = 5,
        retrieval_mode: str | None = None,
    ) -> list[dict[str, Any]]:
        if not isinstance(query, str) or not query.strip():
            raise AppError(ErrorCode.INVALID_ARGUMENT, "query is required")
        if not (1 <= int(top_k) <= 20):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "top_k must be 1..20")
        mode = (retrieval_mode or os.environ.get("ASA_RETRIEVAL_MODE", "bm25")).lower()
        if mode not in {"bm25", "fulltext"}:
            raise AppError(ErrorCode.RETRIEVAL_MODE_UNSUPPORTED, f"unsupported retrieval_mode: {mode}")
        as_of_dt = to_local_naive_datetime(as_of)
        base_sql = (
            "SELECT c.chunk_id, c.doc_id, c.version, c.seq, c.text, c.token_count, c.scope_json, "
            "d.title "
            "FROM knowledge_chunks c "
            "JOIN knowledge_docs d ON d.doc_id=c.doc_id "
            "JOIN knowledge_versions v ON v.doc_id=c.doc_id AND c.version=v.version "
            "WHERE d.tenant_id=%s AND d.env_id=%s AND d.status='ACTIVE' AND c.index_status='INDEXED' "
            "AND v.valid_from <= %s AND (v.valid_until IS NULL OR v.valid_until > %s)"
        )
        conn = self._connect(autocommit=True)
        try:
            with conn.cursor() as cur:
                if mode == "fulltext":
                    sql = (
                        "SELECT c.chunk_id, c.doc_id, c.version, c.seq, c.text, c.token_count, c.scope_json, "
                        "d.title, MATCH(c.text) AGAINST (%s IN NATURAL LANGUAGE MODE) AS score "
                        "FROM knowledge_chunks c "
                        "JOIN knowledge_docs d ON d.doc_id=c.doc_id "
                        "JOIN knowledge_versions v ON v.doc_id=c.doc_id AND c.version=v.version "
                        "WHERE d.tenant_id=%s AND d.env_id=%s AND d.status='ACTIVE' AND c.index_status='INDEXED' "
                        "AND v.valid_from <= %s AND (v.valid_until IS NULL OR v.valid_until > %s) "
                        "AND MATCH(c.text) AGAINST (%s IN NATURAL LANGUAGE MODE) "
                        "ORDER BY score DESC, c.chunk_id ASC"
                    )
                    cur.execute(sql, (query, tenant_id, env_id, as_of_dt, as_of_dt, query))
                    rows = list(cur.fetchall())
                else:
                    cur.execute(base_sql, (tenant_id, env_id, as_of_dt, as_of_dt))
                    rows = list(cur.fetchall())
        finally:
            conn.close()
        candidates: list[dict[str, Any]] = []
        for r in rows:
            scope = r["scope_json"]
            if isinstance(scope, str):
                scope = json.loads(scope)
            if not self._scope_allows(
                scope or {}, role_code=role_code, user_id=user_id,
                scope_warehouses=scope_warehouses, tenant_id=tenant_id, env_id=env_id,
                scope_shops=scope_shops, scope_customers=scope_customers,
            ):
                continue
            candidates.append({
                "chunk_id": r["chunk_id"],
                "doc_id": r["doc_id"],
                "version": int(r["version"]),
                "seq": int(r["seq"]),
                "title": r["title"],
                "text": r["text"],
                "token_count": int(r["token_count"]),
                "citation": r["chunk_id"],
                "_score": float(r.get("score") or 0.0),
            })
        if mode == "fulltext":
            hits = [
                {k: v for k, v in c.items() if k != "_score"} | {"score": round(c["_score"], 6)}
                for c in candidates if c["_score"] > 0
            ]
            hits.sort(key=lambda h: (-h["score"], h["chunk_id"]))
            return hits[:top_k]
        return self._bm25_hits(query, candidates, top_k)

    def agentic_retrieve(
        self,
        query: str,
        *,
        tenant_id: str,
        env_id: str,
        as_of: datetime | str,
        role_code: str | None = None,
        user_id: str | None = None,
        scope_warehouses: Iterable[str] | None = None,
        scope_shops: Iterable[str] | None = None,
        scope_customers: Iterable[str] | None = None,
        top_k: int = 5,
        max_rounds: int = 2,
        retrieval_mode: str | None = None,
    ) -> dict[str, Any]:
        rounds_limit = int(max_rounds)
        if rounds_limit < 1 or rounds_limit > 2:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "max_rounds must be 1 or 2")
        kwargs = dict(
            tenant_id=tenant_id, env_id=env_id, as_of=as_of, role_code=role_code,
            user_id=user_id, scope_warehouses=scope_warehouses, scope_shops=scope_shops,
            scope_customers=scope_customers, top_k=top_k, retrieval_mode=retrieval_mode,
        )
        hits = self.search(query, **kwargs)
        if hits:
            return {"hits": hits, "rounds": 1, "sufficient": True, "gaps": []}
        if rounds_limit < 2:
            return {"hits": [], "rounds": 1, "sufficient": False, "gaps": ["NO_EVIDENCE"]}
        rewritten = re.sub(r"(请问|是什么|有哪些|怎么样|怎么|如何|吗|呢|[？?，。,])", " ", query).strip()
        hits2 = self.search(rewritten or query, **kwargs)
        if hits2:
            return {"hits": hits2, "rounds": 2, "sufficient": True, "gaps": []}
        return {"hits": [], "rounds": 2, "sufficient": False, "gaps": ["NO_EVIDENCE"]}