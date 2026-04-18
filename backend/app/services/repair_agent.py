from __future__ import annotations

import difflib
import re
from typing import Literal

from app.config import settings
from app.services.metadata_store import MetadataStore

ErrorCategory = Literal[
    "schema_missing",
    "syntax_error",
    "empty_result",
    "performance_timeout",
    "business_ambiguity",
    "unknown",
]


class RepairAgent:
    def __init__(self, metadata: MetadataStore):
        self.metadata = metadata
        self._llm = None
        if settings.llm_enabled():
            try:
                from langchain_openai import ChatOpenAI

                self._llm = ChatOpenAI(
                    model=settings.llm_model_id,
                    temperature=0,
                    api_key=settings.llm_api_key,
                    base_url=settings.llm_base_url,
                    timeout=settings.llm_timeout_seconds,
                )
            except Exception:
                self._llm = None

    def repair(self, question: str, sql: str, error: str, schema_context: str) -> tuple[str, str] | None:
        category = self._classify_error(question=question, sql=sql, error=error)
        fixed = self._repair_with_category(question=question, sql=sql, error=error, category=category)
        if fixed:
            repaired_sql, action = fixed
            return repaired_sql, f"{category}:{action}"

        llm_fixed = self._repair_with_llm(question, sql, error, schema_context)
        if llm_fixed:
            return llm_fixed, f"{category}:llm_feedback_repair"
        return None

    def _classify_error(self, question: str, sql: str, error: str) -> ErrorCategory:
        text = f"{error} {question} {sql}".lower()

        if "empty_result:" in text or "returned 0 rows" in text:
            return "empty_result"

        if any(token in text for token in ["no such column", "unknown column", "no such table", "doesn't exist"]):
            return "schema_missing"

        if any(token in text for token in ["timeout", "timed out", "time out", "canceling statement", "too many rows"]):
            return "performance_timeout"

        if any(token in text for token in ["missing group by", "fewer than required", "ambiguous"]):
            return "business_ambiguity"

        if any(
            token in text
            for token in [
                "syntax error",
                "near ",
                "parse error",
                "full join",
                "limit 100 limit",
                "only select statements are allowed",
            ]
        ):
            return "syntax_error"

        return "unknown"

    def _repair_with_category(
        self,
        question: str,
        sql: str,
        error: str,
        category: ErrorCategory,
    ) -> tuple[str, str] | None:
        if category == "schema_missing":
            fixed = self._repair_missing_column(sql, error)
            if fixed:
                return fixed
            return self._repair_missing_table(sql, error)

        if category == "syntax_error":
            return self._repair_syntax(sql)

        if category == "empty_result":
            return self._repair_empty_result(sql)

        if category == "performance_timeout":
            return self._repair_performance_timeout(sql)

        if category == "business_ambiguity":
            return self._repair_business_ambiguity(question, sql)

        return None

    def _repair_with_llm(self, question: str, sql: str, error: str, schema_context: str) -> str | None:
        if not self._llm:
            return None
        prompt = (
            "You are a SQL repair engine.\n"
            "Fix the SQL using schema context and execution error.\n"
            "Return ONLY corrected SQL. No markdown.\n"
            "Rules:\n"
            "- Keep SQL read-only (SELECT/WITH).\n"
            "- Keep business intent unchanged.\n"
            "- Use existing tables and columns only.\n"
            "- Do not use FULL JOIN when backend is sqlite.\n"
            "- Keep exactly one LIMIT clause.\n\n"
            f"Question:\n{question}\n\n"
            f"Schema Context:\n{schema_context}\n\n"
            f"Broken SQL:\n{sql}\n\n"
            f"Execution Error:\n{error}\n"
        )
        try:
            response = self._llm.invoke(prompt)
            content = str(response.content).strip().strip("`")
            if content.lower().startswith(("select", "with")):
                return self._normalize_sql(content)
            return None
        except Exception:
            return None

    def _repair_missing_column(self, sql: str, error: str) -> tuple[str, str] | None:
        match = re.search(
            r"(?:no such column|unknown column)\s*:?\s*['`]?([a-zA-Z0-9_\.]+)['`]?",
            error,
            re.IGNORECASE,
        )
        if not match:
            return None
        missing = match.group(1)
        token = missing.split(".")[-1]

        all_columns: list[str] = []
        for table in self.metadata.list_tables():
            all_columns.extend(self.metadata.get_columns(table))

        candidates = difflib.get_close_matches(token, all_columns, n=3, cutoff=0.6)
        if not candidates:
            return None

        replacement = candidates[0]
        fixed_sql = re.sub(rf"\b{re.escape(token)}\b", replacement, sql)
        return self._normalize_sql(fixed_sql), f"schema_retrieval_column_replace:{token}->{replacement}"

    def _repair_missing_table(self, sql: str, error: str) -> tuple[str, str] | None:
        match = re.search(
            r"(?:no such table|table)\s*:?\s*['`]?([a-zA-Z0-9_]+)['`]?",
            error,
            re.IGNORECASE,
        )
        if not match:
            return None
        missing = match.group(1)
        candidates = difflib.get_close_matches(missing, self.metadata.list_tables(), n=3, cutoff=0.6)
        if not candidates:
            return None
        replacement = candidates[0]
        fixed_sql = re.sub(rf"\b{re.escape(missing)}\b", replacement, sql)
        return self._normalize_sql(fixed_sql), f"schema_retrieval_table_replace:{missing}->{replacement}"

    def _repair_syntax(self, sql: str) -> tuple[str, str] | None:
        normalized = self._normalize_sql(sql)
        action_parts: list[str] = []

        if normalized != sql.strip().rstrip(";"):
            action_parts.append("ast_clause_cleanup")

        sqlite_backend = self.metadata.engine.url.get_backend_name().lower() == "sqlite"
        if sqlite_backend and re.search(r"\bfull\s+join\b", normalized, re.IGNORECASE):
            rewritten = self._rewrite_full_join_for_sqlite(normalized)
            if rewritten:
                normalized = rewritten
                action_parts.append("sqlite_full_join_rewrite")

        if not action_parts:
            return None
        return normalized, "|".join(action_parts)

    def _repair_empty_result(self, sql: str) -> tuple[str, str] | None:
        lowered = sql.lower()
        where_match = re.search(
            r"\bwhere\b(.*?)(\bgroup\s+by\b|\border\s+by\b|\blimit\b|$)",
            lowered,
            re.IGNORECASE | re.DOTALL,
        )
        if not where_match:
            return None

        start, end = where_match.span(1)
        original_predicates = sql[start:end].strip()
        predicates = self._split_predicates(original_predicates)
        if not predicates:
            return None

        removable_idx = self._last_relaxable_predicate_index(predicates)
        if removable_idx is None:
            relaxed_part = "1=1"
            removed = original_predicates
        else:
            removed = predicates[removable_idx]
            relaxed_predicates = [p for i, p in enumerate(predicates) if i != removable_idx]
            relaxed_part = " AND ".join(relaxed_predicates) if relaxed_predicates else "1=1"

        repaired_sql = sql[:start] + " " + relaxed_part + " " + sql[end:]
        repaired_sql = self._normalize_sql(repaired_sql)
        return repaired_sql, f"empty_result_relax_filter_need_confirm:removed={removed.strip()[:80]}"

    def _repair_performance_timeout(self, sql: str) -> tuple[str, str] | None:
        normalized = self._normalize_sql(sql)
        rewritten = self._enforce_limit(normalized, force_limit=100)
        if rewritten != normalized:
            return rewritten, "timeout_add_or_downsize_limit"

        wrapped = f"SELECT * FROM ({normalized}) repair_sub LIMIT 100"
        return wrapped, "timeout_split_subquery_limit_guard"

    def _repair_business_ambiguity(self, question: str, sql: str) -> tuple[str, str] | None:
        lowered = sql.lower()
        if "group by" in lowered:
            return None

        q_lower = (question or "").lower()
        trend_or_breakdown = any(
            token in q_lower
            for token in [
                "trend",
                "time series",
                "breakdown",
                "by ",
                "按",
                "趋势",
                "走势",
                "变化",
                "同比",
                "环比",
                "月份",
                "月度",
                "按月",
                "按天",
                "按周",
            ]
        )

        select_match = re.search(r"\bselect\b(.*?)\bfrom\b", sql, re.IGNORECASE | re.DOTALL)
        if not select_match:
            return None

        select_clause = select_match.group(1)
        exprs = [expr.strip() for expr in self._split_select_expressions(select_clause) if expr.strip()]
        non_agg = [expr for expr in exprs if not re.search(r"\b(count|sum|avg|min|max)\s*\(", expr, re.IGNORECASE)]
        if not non_agg:
            # For trend/compare questions, some models output aggregate-only SELECT.
            # We auto inject a month bucket on a detected time column, then GROUP BY it.
            injected = self._inject_time_bucket_for_trend(sql) if trend_or_breakdown else None
            if injected:
                return injected, "business_ambiguity_candidates_generated:auto_time_bucket_group_by"
            return None

        group_by_clause = ", ".join(self._strip_alias(expr) for expr in non_agg[:3])
        repaired_sql = self._inject_group_by(sql, group_by_clause)
        repaired_sql = self._normalize_sql(repaired_sql)
        return repaired_sql, "business_ambiguity_candidates_generated:auto_group_by_applied"

    @staticmethod
    def _normalize_sql(sql: str) -> str:
        normalized = sql.strip().rstrip(";")
        normalized = re.sub(r"\s+", " ", normalized)
        normalized = RepairAgent._dedupe_trailing_limit(normalized)
        return normalized

    @staticmethod
    def _dedupe_trailing_limit(sql: str) -> str:
        match = re.search(r"(?is)^(.*?)(\s+limit\s+\d+(?:\s+offset\s+\d+)?)(?:\s+limit\s+\d+(?:\s+offset\s+\d+)?)+\s*$", sql)
        if not match:
            return sql
        head = match.group(1).strip()
        limit_part = match.group(2).strip()
        return f"{head} {limit_part}".strip()

    @staticmethod
    def _split_predicates(where_expr: str) -> list[str]:
        parts: list[str] = []
        buf: list[str] = []
        depth = 0
        tokens = re.split(r"(\bAND\b)", where_expr, flags=re.IGNORECASE)
        for token in tokens:
            if not token:
                continue
            upper = token.upper()
            if upper == "AND" and depth == 0:
                part = "".join(buf).strip()
                if part:
                    parts.append(part)
                buf = []
                continue
            depth += token.count("(") - token.count(")")
            buf.append(token)
        tail = "".join(buf).strip()
        if tail:
            parts.append(tail)
        return parts

    @staticmethod
    def _last_relaxable_predicate_index(predicates: list[str]) -> int | None:
        for idx in range(len(predicates) - 1, -1, -1):
            pred = predicates[idx].lower()
            if any(token in pred for token in ["time", "date", "dt", "month", "week", "day", "year"]):
                continue
            return idx
        return None

    @staticmethod
    def _split_select_expressions(select_clause: str) -> list[str]:
        exprs: list[str] = []
        current: list[str] = []
        depth = 0
        for ch in select_clause:
            if ch == "," and depth == 0:
                part = "".join(current).strip()
                if part:
                    exprs.append(part)
                current = []
                continue
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth = max(0, depth - 1)
            current.append(ch)
        tail = "".join(current).strip()
        if tail:
            exprs.append(tail)
        return exprs

    @staticmethod
    def _strip_alias(expr: str) -> str:
        parts = re.split(r"\bas\b", expr, flags=re.IGNORECASE)
        if len(parts) >= 2:
            return parts[0].strip()
        return expr.strip()

    @staticmethod
    def _inject_group_by(sql: str, group_by_clause: str) -> str:
        if re.search(r"\bgroup\s+by\b", sql, re.IGNORECASE):
            return sql
        order_match = re.search(r"\border\s+by\b", sql, re.IGNORECASE)
        limit_match = re.search(r"\blimit\b", sql, re.IGNORECASE)

        insert_pos = None
        if order_match:
            insert_pos = order_match.start()
        elif limit_match:
            insert_pos = limit_match.start()

        group_text = f" GROUP BY {group_by_clause} "
        if insert_pos is None:
            return sql + group_text
        return sql[:insert_pos] + group_text + sql[insert_pos:]

    @staticmethod
    def _enforce_limit(sql: str, force_limit: int) -> str:
        limit_pattern = re.compile(r"\blimit\s+(\d+)(?:\s+offset\s+\d+)?", re.IGNORECASE)
        match = limit_pattern.search(sql)
        if not match:
            return f"{sql} LIMIT {force_limit}"

        current = int(match.group(1))
        if current <= force_limit:
            return sql
        return limit_pattern.sub(f"LIMIT {force_limit}", sql, count=1)

    def _inject_time_bucket_for_trend(self, sql: str) -> str | None:
        from_match = re.search(
            r"\bfrom\s+([a-zA-Z_][\w\"]*)(?:\s+([a-zA-Z_][\w\"]*))?",
            sql,
            re.IGNORECASE,
        )
        if not from_match:
            return None
        base_table = from_match.group(1).strip("\"")
        alias = (from_match.group(2) or "").strip()
        base_alias = alias or base_table

        time_column = self._pick_time_column(base_table)
        if not time_column:
            return None

        select_match = re.search(r"\bselect\b(.*?)\bfrom\b", sql, re.IGNORECASE | re.DOTALL)
        if not select_match:
            return None

        time_expr = f"strftime('%Y-%m', {base_alias}.{time_column})"
        select_clause = select_match.group(1).strip()
        if time_expr.lower() in select_clause.lower():
            return None

        injected_select = f"{time_expr} AS month_bucket, {select_clause}"
        rebuilt = sql[: select_match.start(1)] + f" {injected_select} " + sql[select_match.end(1) :]
        rebuilt = self._inject_group_by(rebuilt, "1")
        return self._normalize_sql(rebuilt)

    def _pick_time_column(self, table_name: str) -> str:
        for column in self.metadata.get_columns(table_name):
            lowered = column.lower()
            if "time" in lowered or "date" in lowered or lowered in {"dt", "day", "month", "week", "ts", "timestamp"}:
                return column
        return ""

    @staticmethod
    def _rewrite_full_join_for_sqlite(sql: str) -> str | None:
        lowered = sql.lower()
        select_idx = lowered.rfind(" select ")
        if select_idx < 0 and lowered.strip().startswith("select"):
            select_idx = lowered.find("select")

        prefix = ""
        body = sql
        if select_idx > 0:
            prefix = sql[:select_idx].strip()
            body = sql[select_idx:].strip()

        pattern = re.compile(
            r"(?is)^\s*select\s+(?P<select>.+?)\s+from\s+(?P<left>[\w\"\.]+(?:\s+\w+)?)\s+full\s+join\s+"
            r"(?P<right>[\w\"\.]+(?:\s+\w+)?)\s+on\s+(?P<on>.+?)(?P<tail>\s+order\s+by.+|\s+limit.+|$)"
        )
        match = pattern.search(body)
        if not match:
            return None

        select_part = match.group("select").strip()
        left_part = match.group("left").strip()
        right_part = match.group("right").strip()
        on_part = match.group("on").strip()
        tail = match.group("tail").strip()

        join_key_match = re.search(
            r"([a-zA-Z_][\w\.\"`]+)\s*=\s*([a-zA-Z_][\w\.\"`]+)",
            on_part,
            re.IGNORECASE,
        )
        left_probe = join_key_match.group(1) if join_key_match else ""
        null_guard = f" WHERE {left_probe} IS NULL" if left_probe else ""

        left_sql = f"SELECT {select_part} FROM {left_part} LEFT JOIN {right_part} ON {on_part}"
        right_sql = f"SELECT {select_part} FROM {right_part} LEFT JOIN {left_part} ON {on_part}{null_guard}"

        rebuilt = f"{left_sql} UNION ALL {right_sql}"
        if tail:
            rebuilt = f"{rebuilt} {tail}"
        if prefix:
            rebuilt = f"{prefix} {rebuilt}"
        return RepairAgent._normalize_sql(rebuilt)
