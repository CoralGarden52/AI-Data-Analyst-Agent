from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine


@dataclass
class JoinRelation:
    source_table: str
    target_table: str
    join_key: str
    join_type: str
    cardinality: str


TABLE_DESCRIPTIONS: dict[str, str] = {}
COLUMN_SYNONYMS: dict[str, list[str]] = {}
DIMENSION_TO_COLUMN: dict[str, str] = {}
INTERNAL_LEARNING_TABLES = {"sql_execution_logs", "join_pattern_stats"}


class MetadataStore:
    def __init__(self, database_url: str, dataset_id: str):
        self.database_url = database_url
        self.dataset_id = dataset_id
        self._engine = create_engine(database_url, future=True)
        self._ensure_learning_tables()

    @property
    def engine(self) -> Engine:
        return self._engine

    def _ensure_learning_tables(self) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                text(
                    """
                    create table if not exists sql_execution_logs (
                        id integer primary key autoincrement,
                        question text,
                        sql_text text not null,
                        success integer not null default 0,
                        error_text text,
                        dataset_id text,
                        executed_at text not null
                    )
                    """
                )
            )
            conn.execute(
                text(
                    """
                    create table if not exists join_pattern_stats (
                        table_a text not null,
                        table_b text not null,
                        join_key text not null,
                        use_count integer not null default 0,
                        success_count integer not null default 0,
                        last_seen_at text not null,
                        last_question text,
                        sample_sql text,
                        primary key (table_a, table_b, join_key)
                    )
                    """
                )
            )

    def list_tables(self, include_internal: bool = False) -> list[str]:
        inspector = inspect(self._engine)
        tables = sorted(inspector.get_table_names())
        if include_internal:
            return tables
        return [name for name in tables if name not in INTERNAL_LEARNING_TABLES]

    def get_columns(self, table_name: str) -> list[str]:
        inspector = inspect(self._engine)
        return [col["name"] for col in inspector.get_columns(table_name)]

    def get_table_schema(self, table_name: str) -> list[dict[str, str]]:
        inspector = inspect(self._engine)
        fields: list[dict[str, str]] = []
        for col in inspector.get_columns(table_name):
            fields.append(
                {
                    "name": str(col["name"]),
                    "type": str(col.get("type", "unknown")),
                    "nullable": str(col.get("nullable", True)).lower(),
                    "description": "",
                }
            )
        return fields

    def get_metrics(self) -> dict[str, dict[str, str]]:
        tables = set(self.list_tables(include_internal=True))
        if "metric_definitions" not in tables:
            return self._infer_default_metrics()

        with self._engine.connect() as conn:
            rows = conn.execute(
                text(
                    """
                    select metric_name, metric_desc, expr, default_table, default_time_field
                    from metric_definitions
                    """
                )
            ).mappings()
            metrics = {
                row["metric_name"]: {
                    "desc": row["metric_desc"],
                    "expr": row["expr"],
                    "default_table": row["default_table"],
                    "default_time_field": row["default_time_field"],
                }
                for row in rows
            }
        return metrics or self._infer_default_metrics()

    def _infer_default_metrics(self) -> dict[str, dict[str, str]]:
        tables = self.list_tables()
        if not tables:
            return {}

        base_table = tables[0]
        columns = self.get_columns(base_table)
        time_field = self._infer_time_field(columns)
        metrics: dict[str, dict[str, str]] = {
            "row_count": {
                "desc": "Row count",
                "expr": "count(*)",
                "default_table": base_table,
                "default_time_field": time_field,
            }
        }

        amount_col = self._infer_amount_like_column(columns)
        if amount_col:
            metrics[f"sum_{amount_col}"] = {
                "desc": f"Sum of {amount_col}",
                "expr": f"sum({amount_col})",
                "default_table": base_table,
                "default_time_field": time_field,
            }
        return metrics

    @staticmethod
    def _infer_time_field(columns: list[str]) -> str:
        for col in columns:
            lower = col.lower()
            if "time" in lower or "date" in lower or lower in {"dt", "ts", "timestamp"}:
                return col
        return ""

    @staticmethod
    def _infer_amount_like_column(columns: list[str]) -> str:
        tokens = ("amount", "amt", "revenue", "sales", "price", "cost", "total")
        for col in columns:
            lower = col.lower()
            if any(token in lower for token in tokens):
                return col
        return ""

    def get_join_relations(self) -> list[JoinRelation]:
        tables = set(self.list_tables(include_internal=True))
        if "table_join_relations" in tables:
            with self._engine.connect() as conn:
                rows = conn.execute(
                    text(
                        """
                        select source_table, target_table, join_key, join_type, cardinality
                        from table_join_relations
                        """
                    )
                ).mappings()
                return [
                    JoinRelation(
                        source_table=row["source_table"],
                        target_table=row["target_table"],
                        join_key=row["join_key"],
                        join_type=row["join_type"],
                        cardinality=row["cardinality"],
                    )
                    for row in rows
                ]

        inspector = inspect(self._engine)
        inferred: list[JoinRelation] = []
        for table in inspector.get_table_names():
            for fk in inspector.get_foreign_keys(table):
                referred_table = fk.get("referred_table")
                constrained_cols = fk.get("constrained_columns") or []
                if not referred_table or not constrained_cols:
                    continue
                inferred.append(
                    JoinRelation(
                        source_table=table,
                        target_table=referred_table,
                        join_key=constrained_cols[0],
                        join_type="left",
                        cardinality="many_to_one",
                    )
                )
        return inferred

    def build_join_graph(self) -> dict[str, list[JoinRelation]]:
        graph: dict[str, list[JoinRelation]] = defaultdict(list)
        for relation in self.get_join_relations():
            graph[relation.source_table].append(relation)
            graph[relation.target_table].append(
                JoinRelation(
                    source_table=relation.target_table,
                    target_table=relation.source_table,
                    join_key=relation.join_key,
                    join_type=relation.join_type,
                    cardinality=relation.cardinality,
                )
            )
        return graph

    def log_sql_execution(self, question: str, sql_text: str, success: bool, error_text: str = "") -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._engine.begin() as conn:
            conn.execute(
                text(
                    """
                    insert into sql_execution_logs(question, sql_text, success, error_text, dataset_id, executed_at)
                    values (:question, :sql_text, :success, :error_text, :dataset_id, :executed_at)
                    """
                ),
                {
                    "question": question,
                    "sql_text": sql_text,
                    "success": 1 if success else 0,
                    "error_text": error_text[:1000] if error_text else "",
                    "dataset_id": self.dataset_id,
                    "executed_at": now,
                },
            )

        if success:
            self._update_join_pattern_stats(question, sql_text, now)

    def _update_join_pattern_stats(self, question: str, sql_text: str, seen_at: str) -> None:
        pairs = self._extract_join_pairs(sql_text)
        if not pairs:
            return

        with self._engine.begin() as conn:
            for table_a, table_b, join_key in pairs:
                existing = conn.execute(
                    text(
                        """
                        select use_count, success_count
                        from join_pattern_stats
                        where table_a = :table_a and table_b = :table_b and join_key = :join_key
                        """
                    ),
                    {"table_a": table_a, "table_b": table_b, "join_key": join_key},
                ).fetchone()

                if existing:
                    conn.execute(
                        text(
                            """
                            update join_pattern_stats
                            set use_count = :use_count,
                                success_count = :success_count,
                                last_seen_at = :last_seen_at,
                                last_question = :last_question,
                                sample_sql = :sample_sql
                            where table_a = :table_a and table_b = :table_b and join_key = :join_key
                            """
                        ),
                        {
                            "table_a": table_a,
                            "table_b": table_b,
                            "join_key": join_key,
                            "use_count": int(existing[0]) + 1,
                            "success_count": int(existing[1]) + 1,
                            "last_seen_at": seen_at,
                            "last_question": question[:500],
                            "sample_sql": sql_text[:2000],
                        },
                    )
                else:
                    conn.execute(
                        text(
                            """
                            insert into join_pattern_stats(
                                table_a, table_b, join_key, use_count, success_count, last_seen_at, last_question, sample_sql
                            ) values (:table_a, :table_b, :join_key, :use_count, :success_count, :last_seen_at, :last_question, :sample_sql)
                            """
                        ),
                        {
                            "table_a": table_a,
                            "table_b": table_b,
                            "join_key": join_key,
                            "use_count": 1,
                            "success_count": 1,
                            "last_seen_at": seen_at,
                            "last_question": question[:500],
                            "sample_sql": sql_text[:2000],
                        },
                    )

    def get_join_pattern_weights(self) -> dict[tuple[str, str], float]:
        tables = set(self.list_tables(include_internal=True))
        if "join_pattern_stats" not in tables:
            return {}

        with self._engine.connect() as conn:
            rows = conn.execute(
                text(
                    """
                    select table_a, table_b, sum(use_count) as use_count, sum(success_count) as success_count, max(last_seen_at) as last_seen_at
                    from join_pattern_stats
                    group by table_a, table_b
                    """
                )
            ).mappings()
            now = datetime.now(timezone.utc)
            weights: dict[tuple[str, str], float] = {}

            for row in rows:
                table_a = str(row["table_a"])
                table_b = str(row["table_b"])
                use_count = float(row.get("use_count") or 0.0)
                success_count = float(row.get("success_count") or 0.0)
                success_rate = success_count / use_count if use_count > 0 else 0.0

                recency_score = 0.0
                raw_ts = row.get("last_seen_at")
                if raw_ts:
                    try:
                        dt = datetime.fromisoformat(str(raw_ts).replace("Z", "+00:00"))
                        if dt.tzinfo is None:
                            dt = dt.replace(tzinfo=timezone.utc)
                        days = max(0.0, (now - dt).total_seconds() / 86400.0)
                        recency_score = 1.0 / (1.0 + days / 14.0)
                    except Exception:
                        recency_score = 0.0

                freq_score = min(1.5, (use_count**0.5) / 3.0)
                weight = 0.5 * freq_score + 0.35 * success_rate + 0.25 * recency_score
                pair = tuple(sorted((table_a, table_b)))
                weights[pair] = max(weight, weights.get(pair, 0.0))

            return weights

    @staticmethod
    def _extract_join_pairs(sql_text: str) -> set[tuple[str, str, str]]:
        sql = sql_text.strip()
        if not sql:
            return set()

        alias_map: dict[str, str] = {}
        keyword_blacklist = {
            "on",
            "where",
            "group",
            "order",
            "limit",
            "left",
            "right",
            "inner",
            "outer",
            "full",
            "join",
            "having",
            "union",
        }

        table_pattern = re.compile(r"\b(from|join)\s+([a-zA-Z_][\w]*)\s*(?:as\s+)?([a-zA-Z_][\w]*)?", re.IGNORECASE)
        for match in table_pattern.finditer(sql):
            table_name = match.group(2)
            alias = (match.group(3) or "").lower()
            alias_map[table_name.lower()] = table_name
            if alias and alias not in keyword_blacklist:
                alias_map[alias] = table_name

        on_pattern = re.compile(
            r"\bon\s+([a-zA-Z_][\w]*)\.([a-zA-Z_][\w]*)\s*=\s*([a-zA-Z_][\w]*)\.([a-zA-Z_][\w]*)",
            re.IGNORECASE,
        )
        pairs: set[tuple[str, str, str]] = set()
        for m in on_pattern.finditer(sql):
            left_alias = m.group(1).lower()
            left_col = m.group(2)
            right_alias = m.group(3).lower()
            right_col = m.group(4)
            left_table = alias_map.get(left_alias)
            right_table = alias_map.get(right_alias)
            if not left_table or not right_table or left_table == right_table:
                continue
            table_a, table_b = sorted((left_table, right_table))
            join_key = left_col if left_col == right_col else f"{left_col}={right_col}"
            pairs.add((table_a, table_b, join_key))
        return pairs
