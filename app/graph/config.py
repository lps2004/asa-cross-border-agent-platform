# -*- coding: utf-8 -*-
"""Neo4j runtime configuration (credentials only from environment / local .env)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import urlsplit

from scripts._env import load_env


class GraphConfigError(RuntimeError):
    """Raised when graph configuration is missing or invalid."""


@dataclass(frozen=True)
class Neo4jConfig:
    uri: str
    database: str
    user: str
    password: str
    write_user: str
    write_password: str
    admin_user: str = "neo4j"
    admin_password: str = ""

    @classmethod
    def from_env(cls) -> "Neo4jConfig":
        load_env()
        uri = (os.environ.get("ASA_NEO4J_URI") or "bolt://127.0.0.1:17687").strip()
        parsed = urlsplit(uri)
        if parsed.scheme not in {"bolt", "bolt+s", "neo4j", "neo4j+s"} or not parsed.hostname:
            raise GraphConfigError("ASA_NEO4J_URI must be a valid bolt URI")
        cfg = cls(
            uri=uri,
            database=os.environ.get("ASA_NEO4J_DATABASE", "neo4j") or "neo4j",
            user=os.environ.get("ASA_NEO4J_USER", "").strip(),
            password=os.environ.get("ASA_NEO4J_PASSWORD", ""),
            write_user=os.environ.get("ASA_NEO4J_WRITE_USER", "").strip(),
            write_password=os.environ.get("ASA_NEO4J_WRITE_PASSWORD", ""),
            admin_user=os.environ.get("ASA_NEO4J_ADMIN_USER", "neo4j").strip(),
            admin_password=os.environ.get("ASA_NEO4J_ADMIN_PASSWORD", ""),
        )
        return cfg

    def validate_reader(self) -> None:
        if not self.user or not self.password:
            raise GraphConfigError("ASA_NEO4J_USER and ASA_NEO4J_PASSWORD are required for graph reads")

    def validate_writer(self) -> None:
        if not self.write_user or not self.write_password:
            raise GraphConfigError("ASA_NEO4J_WRITE_USER and ASA_NEO4J_WRITE_PASSWORD are required for projections")

    def validate_admin(self) -> None:
        if not self.admin_user or not self.admin_password:
            raise GraphConfigError("ASA_NEO4J_ADMIN_PASSWORD is required for Neo4j account bootstrap")

    def redacted(self) -> dict[str, str]:
        return {
            "uri": self.uri,
            "database": self.database,
            "user": self.user,
            "write_user": self.write_user,
            "admin_user": self.admin_user,
        }


def redact_text(text: str, secrets: list[str]) -> str:
    out = str(text)
    for secret in secrets:
        if secret and len(secret) >= 4:
            out = out.replace(secret, "***")
    return out