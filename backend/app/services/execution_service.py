from __future__ import annotations

import re
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.models import ExecutionResult
from app.services.metadata_store import MetadataStore


class ExecutionService:
    def __init__(self, metadata: MetadataStore, max_rows: int):
        self.metadata = metadata
        self.max_rows = max_rows

    def execute(self, sql: str) -> ExecutionResult:
        limited_sql = self._ensure_limit(sql)
        with self.metadata.engine.connect() as conn:
            result = conn.execute(text(limited_sql))
            rows = result.fetchmany(self.max_rows)
            columns = list(result.keys())
            data: list[dict[str, Any]] = [dict(row._mapping) for row in rows]
            return ExecutionResult(columns=columns, rows=data, row_count=len(data))

    def dry_run(self, sql: str) -> None:
        try:
            with self.metadata.engine.connect() as conn:
                conn.execute(text(f"EXPLAIN {sql}"))
        except SQLAlchemyError:
            # EXPLAIN syntax differs across dialects; fallback to plain execution test.
            with self.metadata.engine.connect() as conn:
                conn.execute(text(self._ensure_limit(sql)))

    @staticmethod
    def _ensure_limit(sql: str) -> str:
        normalized = sql.strip().rstrip(";")
        normalized = re.sub(r"\s+", " ", normalized)
        normalized = ExecutionService._dedupe_trailing_limit(normalized)
        if re.search(r"\blimit\s+\d+\b", normalized, re.IGNORECASE):
            return normalized
        return f"{normalized} LIMIT 100"

    @staticmethod
    def _dedupe_trailing_limit(sql: str) -> str:
        pattern = re.compile(
            r"(?is)^(.*?)(\s+limit\s+\d+(?:\s+offset\s+\d+)?)(?:\s+limit\s+\d+(?:\s+offset\s+\d+)?)+\s*$"
        )
        match = pattern.search(sql)
        if not match:
            return sql
        head = match.group(1).strip()
        limit_part = match.group(2).strip()
        return f"{head} {limit_part}".strip()
