from __future__ import annotations

from collections import deque

from app.models import IntentSpec, JoinPlan, JoinStep
from app.services.metadata_store import MetadataStore


class SchemaAgent:
    def __init__(self, metadata: MetadataStore):
        self.metadata = metadata

    def retrieve_tables(self, intent: IntentSpec) -> list[str]:
        metrics = self.metadata.get_metrics()
        all_tables = self.metadata.list_tables()
        tables: set[str] = set()

        for metric in intent.metrics:
            info = metrics.get(metric)
            if info and info.get("default_table"):
                tables.add(str(info["default_table"]))

        # Try to map semantic dimensions to physical tables by lexical match.
        for dim in intent.dimensions:
            dim_lower = dim.lower()
            for table in all_tables:
                if dim_lower in table.lower():
                    tables.add(table)
                    continue
                for col in self.metadata.get_columns(table):
                    if dim_lower in col.lower():
                        tables.add(table)
                        break

        if not tables and all_tables:
            tables.add(all_tables[0])

        return sorted(tables)

    def infer_join_plan(self, tables: list[str]) -> JoinPlan:
        base = tables[0]

        graph = self.metadata.build_join_graph()
        joins: list[JoinStep] = []

        for target in tables:
            if target == base:
                continue
            path = self._find_shortest_path(graph, base, target)
            if not path:
                continue
            for edge in path:
                step = JoinStep(
                    table=edge.target_table,
                    on=f"f.{edge.join_key} = {self._alias(edge.target_table)}.{edge.join_key}",
                    join_type=edge.join_type,
                )
                if all(existing.table != step.table for existing in joins):
                    joins.append(step)

        return JoinPlan(base_table=base, joins=joins, grain_check="auto")

    def dimension_sql_columns(self, dimensions: list[str]) -> list[str]:
        candidates: list[str] = []
        table_list = self.metadata.list_tables()
        for dim in dimensions:
            dim_lower = dim.lower()
            for table in table_list:
                for col in self.metadata.get_columns(table):
                    if dim_lower in col.lower():
                        candidates.append(f"{table}.{col}")
                        break
                if candidates and candidates[-1].startswith(f"{table}."):
                    break
        return candidates

    def _find_shortest_path(self, graph, start: str, target: str):
        queue = deque([(start, [])])
        visited = {start}
        while queue:
            node, path = queue.popleft()
            if node == target:
                return path
            for edge in graph.get(node, []):
                if edge.target_table not in visited:
                    visited.add(edge.target_table)
                    queue.append((edge.target_table, path + [edge]))
        return None

    @staticmethod
    def _alias(table_name: str) -> str:
        segments = [part for part in table_name.split("_") if part]
        if not segments:
            return table_name
        return "".join(segment[0] for segment in segments[:3]).lower()
