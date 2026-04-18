from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.services.metadata_store import MetadataStore
from app.services.schema_retriever import SchemaRetriever


class SemanticLayer:
    def __init__(self, metadata_store: MetadataStore, semantic_path: str | None = None):
        self.metadata_store = metadata_store
        default_path = Path(__file__).resolve().parent.parent / "semantic" / "metadata.json"
        self.semantic_path = Path(semantic_path) if semantic_path else default_path
        self._semantic = self._load_semantic()
        self._models = {item.get("name"): item for item in self._semantic.get("models", [])}
        self._relationships = self._semantic.get("relationships", [])
        self._table_descriptions = self._build_table_descriptions()
        self._schema_retriever = SchemaRetriever(self.metadata_store, self._semantic, self.semantic_path)

    def _load_semantic(self) -> dict:
        if not self.semantic_path.exists():
            return {}
        return json.loads(self.semantic_path.read_text(encoding="utf-8-sig"))

    @property
    def business_terms(self) -> dict[str, list[str]]:
        return self._semantic.get("business_terms", {})

    @property
    def all_table_descriptions(self) -> dict[str, str]:
        return dict(self._table_descriptions)

    def select_tables(self, question: str, top_k: int = 5) -> list[str]:
        selected = self._schema_retriever.retrieve_tables(question, top_k=top_k)
        if not selected:
            selected = self.metadata_store.list_tables()[:top_k]
        return selected[:top_k]

    def schema_context(self, selected_tables: list[str]) -> str:
        lines: list[str] = []
        lines.append("Semantic Layer Context")
        lines.append("- Keep joins on declared relationships only.")
        lines.append(f"- Catalog loaded with descriptions for {len(self._table_descriptions)} tables.")

        for table in selected_tables:
            model = self._models.get(table, {})
            lines.append("")
            lines.append(f"Table: {table}")
            lines.append(f"Description: {self._table_descriptions.get(table, self._auto_table_description(table))}")
            for column in self.metadata_store.get_table_schema(table):
                name = column["name"]
                typ = column["type"]
                desc = ""
                aliases: list[str] = []
                for item in model.get("columns", []):
                    if item.get("name") == name:
                        desc = item.get("description", "")
                        aliases = item.get("aliases", [])
                        break
                alias_text = f" aliases={aliases}" if aliases else ""
                desc_text = f" desc={desc}" if desc else ""
                lines.append(f"- {name} ({typ}){desc_text}{alias_text}")

        if self._relationships:
            lines.append("")
            lines.append("Relationships:")
            for relation in self._relationships:
                models_pair = relation.get("models", [])
                if len(models_pair) != 2:
                    continue
                if not all(m in selected_tables for m in models_pair):
                    continue
                lines.append(
                    f"- {relation.get('name', 'relation')}: {relation.get('condition', '')} "
                    f"[{relation.get('joinType', 'UNKNOWN')}]"
                )

        return "\n".join(lines)

    def catalog_context(self, max_columns: int = 4) -> str:
        lines: list[str] = ["Semantic Catalog", "- Full table inventory with descriptions."]
        for table in self.metadata_store.list_tables():
            desc = self._table_descriptions.get(table, self._auto_table_description(table))
            cols = self.metadata_store.get_columns(table)[:max_columns]
            col_preview = ", ".join(cols) if cols else "no columns"
            lines.append(f"- {table}: {desc} | cols: {col_preview}")
        return "\n".join(lines)

    def _build_table_descriptions(self) -> dict[str, str]:
        descriptions: dict[str, str] = {}
        for table in self.metadata_store.list_tables():
            model = self._models.get(table, {})
            model_desc = str(model.get("description") or "").strip()
            descriptions[table] = model_desc if model_desc else self._auto_table_description(table)
        return descriptions

    def _auto_table_description(self, table: str) -> str:
        columns = self.metadata_store.get_columns(table)
        lower = table.lower()

        if lower.startswith("fact_"):
            grain = self._guess_grain(columns)
            return f"Fact table for {table[5:]} with {grain} grain."
        if lower.startswith("dim_"):
            key = self._guess_key(columns)
            suffix = f" Primary key likely `{key}`." if key else ""
            return f"Dimension table for {table[4:]} entities.{suffix}"
        if lower.startswith("bridge_"):
            return f"Bridge table mapping many-to-many links for {table[7:]}."
        if lower.startswith("metric_"):
            return "Metric registry table defining KPI expressions and defaults."
        if lower == "table_join_relations":
            return "Declared table relationship metadata for controlled joins."
        if lower == "sql_execution_logs":
            return "Internal SQL execution logs used for diagnostics and learning."
        if lower == "join_pattern_stats":
            return "Internal learned join pattern weights from successful SQL history."
        return "Warehouse table used in analytical workflows."

    @staticmethod
    def _guess_key(columns: list[str]) -> str | None:
        id_like = [c for c in columns if c.endswith("_id")]
        if id_like:
            return id_like[0]
        return columns[0] if columns else None

    @staticmethod
    def _guess_grain(columns: list[str]) -> str:
        if any(c.endswith("_id") for c in columns):
            return "event-level"
        if any("date" in c.lower() or "time" in c.lower() for c in columns):
            return "time-series"
        return "record-level"
