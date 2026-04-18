from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from typing import Any

from app.config import settings
from app.services.metadata_store import MetadataStore


@dataclass
class _SQLRuntime:
    model_id: str
    sql_chain: Any
    sql_checker: Any


class LangChainSQLAgentService:
    """Stable-first SQL generation service.

    Strategy:
    1) Multi-model create_sql_query_chain (primary)
    2) SQL checker validation
    3) rule fallback SQL
    """

    def __init__(self, metadata_store: MetadataStore):
        try:
            from langchain.chains import create_sql_query_chain
            from langchain_community.tools.sql_database.tool import QuerySQLCheckerTool
            from langchain_community.utilities import SQLDatabase
            from langchain_openai import ChatOpenAI
        except ImportError as exc:
            raise RuntimeError("Missing LangChain dependencies. Run `pip install -r requirements.txt`.") from exc

        if not settings.llm_enabled():
            raise RuntimeError("LLM is required for SQL generation. Please configure OPENAI_API_KEY.")

        if settings.langsmith_tracing:
            os.environ.setdefault("LANGSMITH_TRACING", "true")
            os.environ.setdefault("LANGCHAIN_TRACING_V2", "true")
            if settings.langsmith_api_key:
                os.environ.setdefault("LANGSMITH_API_KEY", settings.langsmith_api_key)
                os.environ.setdefault("LANGCHAIN_API_KEY", settings.langsmith_api_key)
            if settings.langsmith_project:
                os.environ.setdefault("LANGSMITH_PROJECT", settings.langsmith_project)
                os.environ.setdefault("LANGCHAIN_PROJECT", settings.langsmith_project)
            if settings.langsmith_endpoint:
                os.environ.setdefault("LANGSMITH_ENDPOINT", settings.langsmith_endpoint)
                os.environ.setdefault("LANGCHAIN_ENDPOINT", settings.langsmith_endpoint)

        self.db = SQLDatabase.from_uri(metadata_store.database_url)
        self._runtimes: list[_SQLRuntime] = []

        for model_id in settings.sql_generation_model_ids_list():
            llm = ChatOpenAI(
                model=model_id,
                temperature=settings.llm_temperature,
                api_key=settings.llm_api_key,
                base_url=settings.llm_base_url,
                timeout=settings.llm_timeout_seconds,
            )
            self._runtimes.append(
                _SQLRuntime(
                    model_id=model_id,
                    sql_chain=create_sql_query_chain(llm, self.db),
                    sql_checker=QuerySQLCheckerTool(db=self.db, llm=llm),
                )
            )

        if not self._runtimes:
            raise RuntimeError("No SQL generation model available. Check LLM_MODEL_ID / SQL_GENERATION_MODEL_IDS.")

        self.metadata_store = metadata_store

    def propose_sql(self, question: str, semantic_context: str, selected_tables: list[str]) -> tuple[str, dict[str, Any]]:
        scoped_prompt = (
            f"Question: {question}\n"
            f"Allowed tables: {', '.join(selected_tables)}\n"
            "Rules:\n"
            "- Generate a single SELECT SQL query only.\n"
            "- Use only allowed tables.\n"
            "- Always include LIMIT 100 unless user asks smaller.\n"
            "- Prefer explicit columns over SELECT *.\n"
            "- Follow this semantic context:\n"
            f"{semantic_context}\n"
        )

        trace: dict[str, Any] = {
            "strategy": "sql_query_chain_multi_model",
            "scoped_prompt": scoped_prompt[:2000],
            "events": [
                f"已限定可用表: {', '.join(selected_tables)}",
                f"SQL models: {', '.join(runtime.model_id for runtime in self._runtimes)}",
            ],
        }

        for runtime in self._runtimes:
            trace["events"].append(f"Trying SQL model: {runtime.model_id}")
            try:
                chain_sql = self._invoke_sql_chain_with_retry(
                    scoped_prompt=scoped_prompt,
                    selected_tables=selected_tables,
                    runtime=runtime,
                    trace=trace,
                )
                generated = self._extract_sql(str(chain_sql))
                if generated:
                    checked_sql, checker_event = self.validate_sql(generated, runtime)
                    trace["draft_sql"] = generated
                    trace["final_sql"] = checked_sql
                    trace["model_used"] = runtime.model_id
                    trace["events"].append(f"SQL generation succeeded with model: {runtime.model_id}.")
                    trace["events"].append(checker_event)
                    return checked_sql, trace

                trace["events"].append(f"Model {runtime.model_id} returned no parseable SQL.")
            except Exception as exc:
                trace["events"].append(f"Model {runtime.model_id} failed: {exc}")

        fallback_sql = self._fallback_sql(question, selected_tables)
        trace["strategy"] = "rule_fallback"
        trace["final_sql"] = fallback_sql
        trace["events"].append("LLM SQL generation failed on all models. Use rule fallback SQL.")
        return fallback_sql, trace

    def _invoke_sql_chain_with_retry(
        self,
        scoped_prompt: str,
        selected_tables: list[str],
        runtime: _SQLRuntime,
        trace: dict[str, Any],
    ) -> Any:
        max_attempts = 3
        for attempt in range(1, max_attempts + 1):
            try:
                return runtime.sql_chain.invoke(
                    {
                        "question": scoped_prompt,
                        "table_info": self.db.get_table_info(selected_tables),
                    }
                )
            except Exception as exc:
                message = str(exc)
                retryable = self._is_retryable_error(message)
                if retryable and attempt < max_attempts:
                    sleep_s = 1.2 * attempt
                    trace["events"].append(
                        f"Model {runtime.model_id} retry {attempt}/{max_attempts}: {message[:220]}; sleep {sleep_s:.1f}s."
                    )
                    time.sleep(sleep_s)
                    continue
                raise

    def validate_sql(self, sql: str, runtime: _SQLRuntime) -> tuple[str, str]:
        cleaned = self._extract_sql(sql)
        if not cleaned:
            return "", f"SQL Checker skipped ({runtime.model_id}): no parseable SQL."
        try:
            checked = runtime.sql_checker.invoke({"query": cleaned})
            checked_sql = self._extract_sql(str(checked))
            return checked_sql or cleaned, f"SQL Checker passed ({runtime.model_id})."
        except Exception:
            return cleaned, f"SQL Checker failed ({runtime.model_id}); using raw SQL."

    def _fallback_sql(self, question: str, selected_tables: list[str]) -> str:
        if not selected_tables:
            return "SELECT 1 AS metric LIMIT 1"

        q = question.lower()
        metrics = self.metadata_store.get_metrics()
        base = self._pick_base_table(selected_tables, metrics)
        base_columns = set(self.metadata_store.get_columns(base))
        days = self._extract_recent_days(q)
        date_start = time.strftime("%Y-%m-%d", time.localtime(time.time() - (days - 1) * 86400))

        metric_alias, metric_expr = self._pick_metric_expr(q, base_columns, metrics)
        time_col = self._pick_time_column(base_columns, metrics, metric_alias)
        is_trend = any(token in q for token in ["trend", "趋势", "走势", "按天", "每日", "变化"])

        joins = self._build_generic_joins(base, selected_tables)
        group_cols = self._pick_group_columns(q, selected_tables, base)
        if is_trend and time_col:
            group_cols = [f"f.{time_col}", *group_cols]

        where_parts = [f"f.{time_col} >= '{date_start}'"] if time_col else []
        where_sql = " AND ".join(where_parts) if where_parts else "1=1"
        join_sql = "\n".join(joins)

        if group_cols:
            select_group = ", ".join([f"{expr} AS dim_{idx + 1}" for idx, expr in enumerate(group_cols)])
            group_by = ", ".join(group_cols)
            return (
                f"SELECT {select_group}, {metric_expr} AS {metric_alias} "
                f"FROM {base} f "
                f"{join_sql} "
                f"WHERE {where_sql} "
                f"GROUP BY {group_by} "
                f"ORDER BY {metric_alias} DESC LIMIT 100"
            )
        return f"SELECT {metric_expr} AS {metric_alias} FROM {base} f {join_sql} WHERE {where_sql} LIMIT 100"

    def _pick_base_table(self, selected_tables: list[str], metrics: dict[str, dict[str, str]]) -> str:
        for metric in metrics.values():
            default_table = metric.get("default_table")
            if default_table in selected_tables:
                return str(default_table)
        return selected_tables[0]

    @staticmethod
    def _pick_metric_expr(q: str, base_columns: set[str], metrics: dict[str, dict[str, str]]) -> tuple[str, str]:
        for metric_name, info in metrics.items():
            aliases = [metric_name.lower(), str(info.get("desc") or "").lower()]
            if any(alias and alias in q for alias in aliases):
                expr = str(info.get("expr") or "count(*)")
                return metric_name, expr

        if "order_id" in base_columns and any(token in q for token in ["order", "订单"]):
            return "order_cnt", "count(distinct f.order_id)"
        if "pay_amount" in base_columns and any(token in q for token in ["gmv", "amount", "revenue", "金额"]):
            return "gmv", "sum(f.pay_amount)"
        return "metric", "count(*)"

    @staticmethod
    def _pick_time_column(base_columns: set[str], metrics: dict[str, dict[str, str]], metric_name: str) -> str:
        metric_info = metrics.get(metric_name) or {}
        metric_time = str(metric_info.get("default_time_field") or "")
        if metric_time and metric_time in base_columns:
            return metric_time
        for column in base_columns:
            lower = column.lower()
            if "time" in lower or "date" in lower or lower in {"dt", "ts", "timestamp"}:
                return column
        return ""

    def _build_generic_joins(self, base_table: str, selected_tables: list[str]) -> list[str]:
        joins: list[str] = []
        alias_used = {"f"}
        for relation in self.metadata_store.get_join_relations():
            if relation.source_table != base_table:
                continue
            if relation.target_table not in selected_tables:
                continue
            alias = "".join(part[0] for part in relation.target_table.split("_") if part)[:3].lower() or relation.target_table[:1].lower()
            if alias in alias_used:
                alias = f"{alias}{len(alias_used)}"
            alias_used.add(alias)
            joins.append(
                f"{relation.join_type} JOIN {relation.target_table} {alias} ON f.{relation.join_key} = {alias}.{relation.join_key}"
            )
        return joins

    def _pick_group_columns(self, q: str, selected_tables: list[str], base_table: str) -> list[str]:
        cols: list[str] = []
        for table in selected_tables:
            alias = "f" if table == base_table else ("".join(part[0] for part in table.split("_") if part)[:3].lower() or "t")
            for col in self.metadata_store.get_columns(table):
                col_lower = col.lower()
                if col_lower in q or col_lower.replace("_", "") in q.replace("_", ""):
                    cols.append(f"{alias}.{col}")
        seen: set[str] = set()
        deduped: list[str] = []
        for col in cols:
            if col in seen:
                continue
            seen.add(col)
            deduped.append(col)
        return deduped[:3]

    @staticmethod
    def _extract_recent_days(q: str) -> int:
        match = re.search(r"(\d+)\s*(day|days|天)", q)
        if match:
            return max(1, min(365, int(match.group(1))))
        if "week" in q or "7天" in q:
            return 7
        if "month" in q or "30天" in q:
            return 30
        return 30

    @staticmethod
    def _is_retryable_error(message: str) -> bool:
        text = message.lower()
        retry_signals = ["429", "rate limit", "too many requests", "temporarily unavailable", "timeout"]
        return any(signal in text for signal in retry_signals)

    @staticmethod
    def _extract_sql(text: str) -> str:
        if not text:
            return ""

        def _normalize_candidate_sql(candidate: str) -> str:
            sql = candidate.strip().rstrip(";").strip()
            # Guard against serialized JSON tail remnants when provider returns raw text blobs.
            if sql.endswith('"}') or sql.endswith("'}"):
                sql = sql[:-2].rstrip()
            if sql.endswith('"') or sql.endswith("'"):
                sql = sql[:-1].rstrip()
            return sql

        # Some providers return JSON payloads like:
        # {"output":"SQLQuery: SELECT ..."}
        raw = text.strip()
        if raw.startswith("{") and raw.endswith("}"):
            try:
                import json

                payload = json.loads(raw)
                if isinstance(payload, dict):
                    for key in ("output", "text", "result", "content", "answer"):
                        value = payload.get(key)
                        if isinstance(value, str) and value.strip():
                            text = value
                            break
            except Exception:
                pass

        match = re.search(r"```sql\s*(.*?)\s*```", text, re.IGNORECASE | re.DOTALL)
        if match:
            return _normalize_candidate_sql(match.group(1))

        prefixed = re.search(r"SQL_QUERY\s*:\s*(.*)", text, re.IGNORECASE | re.DOTALL)
        if prefixed:
            return _normalize_candidate_sql(prefixed.group(1))

        # Common LangChain-style prefix.
        sqlquery_prefixed = re.search(r"\bSQLQuery\s*:\s*(.*)", text, re.IGNORECASE | re.DOTALL)
        if sqlquery_prefixed:
            return _normalize_candidate_sql(sqlquery_prefixed.group(1))

        cleaned = _normalize_candidate_sql(text.strip().strip("`"))
        lowered = cleaned.lower()
        if lowered.startswith("select") or lowered.startswith("with"):
            return cleaned
        return ""

