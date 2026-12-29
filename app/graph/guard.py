# -*- coding: utf-8 -*-
"""Application-layer read-only Cypher guard for Neo4j Community (no database RBAC)."""
from __future__ import annotations

import re

from app.domain.errors import AppError, ErrorCode

_WRITE_KEYWORDS = (
    "CREATE", "MERGE", "SET", "DELETE", "DETACH", "REMOVE", "DROP", "FOREACH",
    "ALTER", "GRANT", "REVOKE", "DENY", "LOAD CSV", "USING PERIODIC COMMIT",
    "IMPORT", "START DATABASE", "STOP DATABASE",
)
_ALLOWED_FUNCTIONS = frozenset({
    "count", "collect", "size", "length", "coalesce", "tolower", "toupper", "trim",
    "ltrim", "rtrim", "nodes", "relationships", "range", "head", "last", "distinct",
})
_KEYWORD_PARENS = frozenset({
    "match", "where", "and", "or", "xor", "not", "in", "with", "return", "order", "by",
    "limit", "as", "optional", "using", "when", "case", "then", "else", "end", "distinct",
    "unwind", "skip", "contains", "starts", "ends", "on", "create", "merge", "set", "delete",
})


def _strip_comments_and_strings(cypher: str) -> tuple[str, list[str]]:
    """Return code with comments/literals removed and collected string literals."""
    out: list[str] = []
    literals: list[str] = []
    i = 0
    n = len(cypher)
    while i < n:
        ch = cypher[i]
        nxt = cypher[i + 1] if i + 1 < n else ""
        if ch == "/" and nxt == "/":
            j = cypher.find("\n", i)
            i = n if j == -1 else j
            continue
        if ch == "/" and nxt == "*":
            j = cypher.find("*/", i + 2)
            i = n if j == -1 else j + 2
            continue
        if ch in {"'", '"'}:
            quote = ch
            i += 1
            buf: list[str] = []
            while i < n:
                if cypher[i] == "\\" and i + 1 < n:
                    buf.append(cypher[i + 1]); i += 2; continue
                if cypher[i] == quote:
                    i += 1; break
                buf.append(cypher[i]); i += 1
            literals.append("".join(buf))
            out.append(" '' ")
            continue
        if ch == "`":
            j = cypher.find("`", i + 1)
            if j == -1:
                raise AppError(ErrorCode.CYPHER_INVALID, "unterminated backtick identifier")
            ident = cypher[i + 1:j]
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", ident):
                raise AppError(ErrorCode.CYPHER_INVALID, "backtick identifier failed whitelist")
            out.append(" " + ident + " ")
            i = j + 1
            continue
        out.append(ch)
        i += 1
    return "".join(out), literals


def assert_read_only_cypher(cypher: str) -> str:
    if not isinstance(cypher, str) or not cypher.strip():
        raise AppError(ErrorCode.CYPHER_INVALID, "cypher must be a non-empty string")
    if len(cypher) > 8000:
        raise AppError(ErrorCode.CYPHER_INVALID, "cypher too long")
    code, literals = _strip_comments_and_strings(cypher)
    for literal in literals:
        upper = literal.upper()
        if any(re.search(r"\b" + re.escape(k) + r"\b", upper) for k in ("CREATE", "MERGE", "DELETE", "CALL")):
            raise AppError(ErrorCode.CYPHER_WRITE_FORBIDDEN, "write or procedure literal is not allowed")
    upper = code.upper()
    if ";" in code:
        raise AppError(ErrorCode.CYPHER_WRITE_FORBIDDEN, "multi-statement cypher is not allowed")
    for keyword in _WRITE_KEYWORDS:
        if re.search(r"\b" + re.escape(keyword) + r"\b", upper):
            if keyword in {"LOAD CSV", "USING PERIODIC COMMIT", "IMPORT", "START DATABASE", "STOP DATABASE"}:
                raise AppError(ErrorCode.CYPHER_WRITE_FORBIDDEN, f"data/admin write keyword forbidden: {keyword}")
            raise AppError(ErrorCode.CYPHER_WRITE_FORBIDDEN, f"write keyword forbidden: {keyword}")
    if re.search(r"\bCALL\b", upper):
        raise AppError(ErrorCode.CYPHER_FUNCTION_NOT_ALLOWED, "procedure calls are not allowed")
    if re.search(r"\b(APOC|DBMS|DB|GDS|ALGO)\s*\.", code, flags=re.IGNORECASE):
        raise AppError(ErrorCode.CYPHER_FUNCTION_NOT_ALLOWED, "procedure/function namespace not allowed")
    # Function calls: only whitelisted pure read functions.
    for name in re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(", code):
        if name.lower() in _KEYWORD_PARENS:
            continue
        if name.lower() not in _ALLOWED_FUNCTIONS:
            raise AppError(ErrorCode.CYPHER_FUNCTION_NOT_ALLOWED, f"function not allowed: {name}")
    if not re.search(r"\b(MATCH|OPTIONAL\s+MATCH)\b", upper) and not re.search(r"\bRETURN\b", upper):
        raise AppError(ErrorCode.CYPHER_INVALID, "cypher must be a read query")
    return cypher