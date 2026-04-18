from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from app.services.dataset_registry import DatasetSpec, ensure_dataset_ready, get_dataset_specs
from app.services.llm_client import LLMClient
from app.services.metadata_store import MetadataStore


class SemanticCurationService:
    """Closed-loop semantic curation: draft -> human review -> publish."""

    SYSTEM_PROMPT = (
        "You are a semantic modeling assistant.\n"
        "Given table/column metadata, draft concise business descriptions and aliases.\n"
        "Return JSON only with this schema:\n"
        "{\n"
        '  "models": [\n'
        "    {\n"
        '      "name": "table_name",\n'
        '      "description": "table description",\n'
        '      "columns": [\n'
        "        {\n"
        '          "name": "column_name",\n'
        '          "description": "column description",\n'
        '          "aliases": ["alias1", "alias2"]\n'
        "        }\n"
        "      ]\n"
        "    }\n"
        "  ],\n"
        '  "business_terms": [\n'
        "    {\n"
        '      "term": "metric_or_dimension_term",\n'
        '      "aliases": ["alias1", "alias2"],\n'
        '      "default_table": "table_name",\n'
        '      "definition": "short definition"\n'
        "    }\n"
        "  ]\n"
        "}\n"
        "Rules:\n"
        "1) Keep descriptions short and practical.\n"
        "2) Aliases must be unique and non-empty.\n"
        "3) Keep original model/column names unchanged.\n"
        "4) Output Chinese descriptions/definitions and bilingual aliases when useful.\n"
    )

    def __init__(self) -> None:
        self._dataset_specs = get_dataset_specs()
        self._llm = self._init_llm()
        self._review_dir = Path(__file__).resolve().parent.parent / "semantic" / "review"
        self._review_dir.mkdir(parents=True, exist_ok=True)

    def generate_draft(
        self,
        dataset_id: str,
        tables: list[str] | None = None,
        max_tables: int = 50,
    ) -> dict[str, Any]:
        spec = self._get_spec(dataset_id)
        ensure_dataset_ready(dataset_id)
        metadata_store = MetadataStore(spec.database_url, dataset_id=dataset_id)
        semantic = self._load_json(Path(spec.semantic_path))
        target_tables = self._target_tables(metadata_store, tables, max_tables=max_tables)

        catalog = self._build_catalog_payload(metadata_store, semantic, target_tables)
        llm_payload = self._draft_with_llm(dataset_id=dataset_id, catalog=catalog) if self._llm else {}
        proposals = self._build_review_proposals(catalog, semantic, llm_payload)

        now = datetime.now().strftime("%Y%m%d_%H%M%S")
        draft_path = self._review_dir / f"{dataset_id}_semantic_review_{now}.json"
        artifact = {
            "dataset_id": dataset_id,
            "semantic_path": str(Path(spec.semantic_path).resolve()),
            "created_at": datetime.now().isoformat(),
            "draft_source": "llm" if llm_payload else "heuristic",
            "proposals": proposals,
        }
        draft_path.write_text(json.dumps(artifact, ensure_ascii=False, indent=2), encoding="utf-8")

        return {
            "dataset_id": dataset_id,
            "draft_source": artifact["draft_source"],
            "review_file": str(draft_path.resolve()),
            "table_count": len(proposals["table_descriptions"]),
            "column_count": len(proposals["column_enrichments"]),
            "business_term_count": len(proposals["business_terms"]),
        }

    def list_review_files(self, dataset_id: str) -> list[str]:
        pattern = f"{dataset_id}_semantic_review_*.json"
        files = sorted(self._review_dir.glob(pattern), reverse=True)
        return [str(item.resolve()) for item in files]

    def publish_review(self, dataset_id: str, review_file: str) -> dict[str, Any]:
        spec = self._get_spec(dataset_id)
        review_path = Path(review_file).resolve()
        if not review_path.exists():
            raise ValueError(f"review_file_not_found: {review_path}")
        if self._review_dir.resolve() not in review_path.parents:
            raise ValueError("review_file_must_be_under_semantic_review_dir")

        artifact = self._load_json(review_path)
        proposals = artifact.get("proposals", {})
        semantic_path = Path(spec.semantic_path).resolve()
        semantic = self._load_json(semantic_path)

        models = {item.get("name"): item for item in semantic.get("models", []) if item.get("name")}
        business_terms = dict(semantic.get("business_terms", {}))

        applied_table_count = 0
        applied_column_count = 0
        applied_term_count = 0

        for item in proposals.get("table_descriptions", []):
            if item.get("status") != "approved":
                continue
            table = str(item.get("table") or "").strip()
            suggested = str(item.get("suggested") or "").strip()
            if not table or not suggested:
                continue
            if table in models:
                models[table]["description"] = suggested
                applied_table_count += 1

        for item in proposals.get("column_enrichments", []):
            if item.get("status") != "approved":
                continue
            table = str(item.get("table") or "").strip()
            column = str(item.get("column") or "").strip()
            if not table or not column or table not in models:
                continue
            model = models[table]
            columns = model.get("columns", [])
            for col in columns:
                if col.get("name") != column:
                    continue
                suggested_desc = str(item.get("suggested_description") or "").strip()
                suggested_aliases = self._normalize_aliases(item.get("suggested_aliases", []))
                if suggested_desc:
                    col["description"] = suggested_desc
                if suggested_aliases:
                    col["aliases"] = suggested_aliases
                applied_column_count += 1
                break

        for item in proposals.get("business_terms", []):
            if item.get("status") != "approved":
                continue
            term = str(item.get("term") or "").strip()
            suggested = item.get("suggested", {}) or {}
            aliases = self._normalize_aliases(suggested.get("aliases", []))
            if not term or not aliases:
                continue
            business_terms[term] = aliases
            applied_term_count += 1

        semantic["models"] = list(models.values())
        semantic["business_terms"] = business_terms

        backup_path = semantic_path.with_suffix(f".{datetime.now().strftime('%Y%m%d_%H%M%S')}.bak.json")
        backup_path.write_text(json.dumps(self._load_json(semantic_path), ensure_ascii=False, indent=2), encoding="utf-8")
        semantic_path.write_text(json.dumps(semantic, ensure_ascii=False, indent=2), encoding="utf-8")

        self._publish_business_terms_registry(proposals)

        return {
            "dataset_id": dataset_id,
            "semantic_path": str(semantic_path),
            "backup_path": str(backup_path),
            "applied_table_descriptions": applied_table_count,
            "applied_column_enrichments": applied_column_count,
            "applied_business_terms": applied_term_count,
        }

    def _publish_business_terms_registry(self, proposals: dict[str, Any]) -> None:
        registry_path = Path(__file__).resolve().parent.parent / "semantic" / "business_terms_registry.json"
        if not registry_path.exists():
            return
        registry = self._load_json(registry_path)
        terms = dict(registry.get("terms", {}))

        for item in proposals.get("business_terms", []):
            if item.get("status") != "approved":
                continue
            term = str(item.get("term") or "").strip()
            suggested = item.get("suggested", {}) or {}
            aliases = self._normalize_aliases(suggested.get("aliases", []))
            if not term or not aliases:
                continue
            terms[term] = {
                "aliases": aliases,
                "default_table": str(suggested.get("default_table") or "").strip(),
                "definition": str(suggested.get("definition") or "").strip(),
            }

        registry["terms"] = terms
        registry_path.write_text(json.dumps(registry, ensure_ascii=False, indent=2), encoding="utf-8")

    def _build_catalog_payload(
        self,
        metadata_store: MetadataStore,
        semantic: dict[str, Any],
        target_tables: list[str],
    ) -> dict[str, Any]:
        semantic_models = {item.get("name"): item for item in semantic.get("models", []) if item.get("name")}
        catalog_models: list[dict[str, Any]] = []

        for table in target_tables:
            model = semantic_models.get(table, {})
            current_desc = str(model.get("description") or "").strip()
            columns: list[dict[str, Any]] = []
            model_columns = {item.get("name"): item for item in model.get("columns", []) if item.get("name")}
            for column_name in metadata_store.get_columns(table):
                col = model_columns.get(column_name, {})
                columns.append(
                    {
                        "name": column_name,
                        "type": "",
                        "current_description": str(col.get("description") or "").strip(),
                        "current_aliases": self._normalize_aliases(col.get("aliases", [])),
                    }
                )
            catalog_models.append(
                {
                    "name": table,
                    "current_description": current_desc,
                    "columns": columns,
                }
            )

        return {
            "models": catalog_models,
            "business_terms": semantic.get("business_terms", {}),
        }

    def _build_review_proposals(
        self,
        catalog: dict[str, Any],
        semantic: dict[str, Any],
        llm_payload: dict[str, Any],
    ) -> dict[str, Any]:
        llm_models = {item.get("name"): item for item in llm_payload.get("models", []) if item.get("name")}

        table_items: list[dict[str, Any]] = []
        column_items: list[dict[str, Any]] = []

        for model in catalog.get("models", []):
            table = model["name"]
            current_desc = model.get("current_description", "")
            suggested_desc = current_desc
            llm_model = llm_models.get(table, {})
            llm_desc = str(llm_model.get("description") or "").strip()
            if llm_desc:
                suggested_desc = llm_desc
            elif not suggested_desc:
                suggested_desc = self._heuristic_table_description(table)

            table_items.append(
                {
                    "table": table,
                    "current": current_desc,
                    "suggested": suggested_desc,
                    "status": "pending",
                    "review_comment": "",
                }
            )

            llm_columns = {item.get("name"): item for item in llm_model.get("columns", []) if item.get("name")}
            for column in model.get("columns", []):
                name = column["name"]
                current_col_desc = column.get("current_description", "")
                current_aliases = self._normalize_aliases(column.get("current_aliases", []))
                llm_col = llm_columns.get(name, {})
                suggested_col_desc = str(llm_col.get("description") or "").strip() or current_col_desc
                if not suggested_col_desc:
                    suggested_col_desc = self._heuristic_column_description(table, name)
                suggested_aliases = self._normalize_aliases(llm_col.get("aliases", []))
                if not suggested_aliases:
                    suggested_aliases = self._heuristic_aliases(name)
                column_items.append(
                    {
                        "table": table,
                        "column": name,
                        "current_description": current_col_desc,
                        "suggested_description": suggested_col_desc,
                        "current_aliases": current_aliases,
                        "suggested_aliases": suggested_aliases,
                        "status": "pending",
                        "review_comment": "",
                    }
                )

        term_items: list[dict[str, Any]] = []
        current_terms = semantic.get("business_terms", {})
        llm_terms = llm_payload.get("business_terms", [])
        for term in llm_terms:
            term_name = str(term.get("term") or "").strip()
            aliases = self._normalize_aliases(term.get("aliases", []))
            if not term_name or not aliases:
                continue
            term_items.append(
                {
                    "term": term_name,
                    "current": {
                        "aliases": self._normalize_aliases(current_terms.get(term_name, [])),
                    },
                    "suggested": {
                        "aliases": aliases,
                        "default_table": str(term.get("default_table") or "").strip(),
                        "definition": str(term.get("definition") or "").strip(),
                    },
                    "status": "pending",
                    "review_comment": "",
                }
            )

        if not term_items:
            term_items.extend(self._heuristic_terms(catalog, current_terms))

        return {
            "table_descriptions": table_items,
            "column_enrichments": column_items,
            "business_terms": term_items,
        }

    def _draft_with_llm(self, dataset_id: str, catalog: dict[str, Any]) -> dict[str, Any]:
        if not self._llm:
            return {}
        user_prompt = (
            f"dataset_id={dataset_id}\n"
            "Input catalog JSON:\n"
            f"{json.dumps(catalog, ensure_ascii=False)}"
        )
        try:
            payload = self._llm.chat_json(self.SYSTEM_PROMPT, user_prompt)
            if isinstance(payload, dict):
                return payload
        except Exception:
            return {}
        return {}

    @staticmethod
    def _normalize_aliases(values: Any) -> list[str]:
        if not isinstance(values, list):
            return []
        seen: set[str] = set()
        aliases: list[str] = []
        for item in values:
            value = str(item).strip()
            if not value:
                continue
            key = value.lower()
            if key in seen:
                continue
            seen.add(key)
            aliases.append(value)
        return aliases[:12]

    @staticmethod
    def _heuristic_table_description(table: str) -> str:
        lower = table.lower()
        if lower.startswith("fact_"):
            return f"{table} fact table for business event records."
        if lower.startswith("dim_"):
            return f"{table} dimension table for grouping attributes."
        return f"{table} table used in analytics workflows."

    @staticmethod
    def _heuristic_column_description(table: str, column: str) -> str:
        if column.endswith("_id"):
            return f"Identifier field {column} in {table}."
        if "time" in column or "date" in column or column.endswith("_at"):
            return f"Time field {column} in {table}."
        if "amount" in column or "price" in column or "cost" in column:
            return f"Amount field {column} in {table}."
        return f"Business field {column} in {table}."

    @staticmethod
    def _heuristic_aliases(column: str) -> list[str]:
        aliases = [column.replace("_", " ")]
        if column.endswith("_id"):
            aliases.append(column[:-3])

        lower = column.lower()
        if lower.endswith("_at") or "time" in lower or "date" in lower:
            aliases.append("time")
        if "amount" in lower or "price" in lower or "cost" in lower:
            aliases.append("value")
        if "count" in lower or lower.endswith("_cnt"):
            aliases.append("count")
        dedup: list[str] = []
        seen: set[str] = set()
        for alias in aliases:
            value = alias.strip()
            if not value:
                continue
            key = value.lower()
            if key in seen:
                continue
            seen.add(key)
            dedup.append(value)
        return dedup[:8]

    def _heuristic_terms(self, catalog: dict[str, Any], current_terms: dict[str, Any]) -> list[dict[str, Any]]:
        _ = catalog, current_terms
        return []

    @staticmethod
    def _target_tables(metadata_store: MetadataStore, tables: list[str] | None, max_tables: int) -> list[str]:
        all_tables = metadata_store.list_tables()
        if not tables:
            return all_tables[:max_tables]
        allow = set(all_tables)
        selected = [item for item in tables if item in allow]
        return selected[:max_tables]

    def _get_spec(self, dataset_id: str) -> DatasetSpec:
        spec = self._dataset_specs.get(dataset_id)
        if not spec:
            raise ValueError(f"unknown_dataset: {dataset_id}")
        return spec

    @staticmethod
    def _load_json(path: Path) -> dict[str, Any]:
        if not path.exists():
            return {}
        return json.loads(path.read_text(encoding="utf-8-sig"))

    @staticmethod
    def _init_llm() -> LLMClient | None:
        try:
            return LLMClient()
        except Exception:
            return None
