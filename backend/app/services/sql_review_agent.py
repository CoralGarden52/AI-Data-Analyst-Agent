from __future__ import annotations

import re

from app.models import IntentSpec


class SQLReviewAgent:
    """Warehouse-agnostic semantic review for generated SQL."""

    def review(self, question: str, intent: IntentSpec, sql: str) -> tuple[bool, str]:
        normalized = (sql or "").strip().lower()
        if not normalized:
            return False, "SQL review failed: empty SQL."

        has_aggregate = bool(re.search(r"\b(count|sum|avg|min|max)\s*\(", normalized))
        has_group_by = " group by " in f" {normalized} "
        group_by_count = self._group_by_expr_count(normalized)

        required_non_time_dims = len([dim for dim in intent.dimensions if dim != "date"])
        requires_time_trend = ("date" in intent.dimensions) or self._contains_trend_words(question)
        has_time_expr = self._has_time_bucket_expression(normalized)

        failures: list[str] = []
        if has_aggregate and required_non_time_dims > 0:
            if not has_group_by:
                failures.append("missing GROUP BY for required dimensions")
            elif group_by_count < required_non_time_dims:
                failures.append("GROUP BY dimensions are fewer than required")

        if requires_time_trend:
            if not has_time_expr:
                failures.append("missing time bucket expression for trend query")
            if has_aggregate and (not has_group_by or group_by_count < 1):
                failures.append("missing GROUP BY for trend query")

        if failures:
            return False, "SQL review failed: " + "; ".join(failures) + "."
        return True, ""

    @staticmethod
    def _group_by_expr_count(sql_lower: str) -> int:
        match = re.search(
            r"\bgroup\s+by\b(.*?)(?:\border\s+by\b|\blimit\b|\bhaving\b|$)",
            sql_lower,
            re.IGNORECASE | re.DOTALL,
        )
        if not match:
            return 0
        section = match.group(1).strip()
        if not section:
            return 0
        return len([part for part in section.split(",") if part.strip()])

    @staticmethod
    def _has_time_bucket_expression(sql_lower: str) -> bool:
        return any(
            token in sql_lower
            for token in [
                "date(",
                "strftime(",
                "date_trunc(",
                "extract(",
                "to_char(",
                "cast(",
                " as dt",
                " as date",
                " as day",
            ]
        )

    @staticmethod
    def _contains_trend_words(question: str) -> bool:
        text = (question or "").lower()
        return any(
            token in text
            for token in ["trend", "time series", "按天", "按周", "按月", "趋势", "走势", "变化", "最近"]
        )
