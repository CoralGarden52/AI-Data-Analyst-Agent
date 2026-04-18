from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

try:
    import numpy as np
except Exception:  # pragma: no cover
    np = None  # type: ignore[assignment]

from app.services.metadata_store import MetadataStore

try:
    import networkx as nx
except Exception:  # pragma: no cover
    nx = None  # type: ignore[assignment]

try:
    import faiss  # type: ignore[import-not-found]
except Exception:  # pragma: no cover
    faiss = None  # type: ignore[assignment]

try:
    from sentence_transformers import SentenceTransformer
except Exception:  # pragma: no cover
    SentenceTransformer = None  # type: ignore[assignment]


class SchemaRetriever:
    """Hybrid schema retriever for large or complex warehouses."""

    def __init__(self, metadata_store: MetadataStore, semantic: dict[str, Any], semantic_path: Path):
        self.metadata_store = metadata_store
        self.semantic = semantic
        self.semantic_path = semantic_path
        self.registry = self._load_business_registry()
        self.models = {item.get("name", ""): item for item in self.semantic.get("models", [])}
        self.tables = self.metadata_store.list_tables()
        self.join_pair_weights = self.metadata_store.get_join_pattern_weights()
        self._graph = self._build_graph()
        self._column_docs, self._doc_table = self._build_column_docs()
        self._encoder = self._init_encoder()
        self._faiss_index = self._build_faiss_index()

    def retrieve_tables(self, question: str, top_k: int = 6) -> list[str]:
        q = question.strip().lower()
        if not q:
            return self.tables[:top_k]

        scores = defaultdict(float)
        for table, score in self._score_with_business_terms(q).items():
            scores[table] += score
        for table, score in self._score_with_semantic_vector(question, k=max(10, top_k * 4)).items():
            scores[table] += score
        for table, score in self._score_with_literal_signals(q).items():
            scores[table] += score

        if not scores:
            return self.tables[:top_k]

        seeds = [item[0] for item in sorted(scores.items(), key=lambda x: x[1], reverse=True)[: max(3, top_k // 2)]]
        for table, score in self._expand_with_graph_walk(seeds).items():
            scores[table] += score

        self._ensure_registry_preferred_tables(scores, q)

        ranked = sorted(scores.items(), key=lambda x: x[1], reverse=True)
        selected = [name for name, score in ranked if score > 0] or [name for name, _ in ranked]
        return selected[:top_k] if selected else self.tables[:top_k]

    def _load_business_registry(self) -> dict[str, dict[str, Any]]:
        default = {
            term: {
                "aliases": aliases,
                "default_table": self._default_table_for_term(term),
                "definition": "",
            }
            for term, aliases in self.semantic.get("business_terms", {}).items()
        }

        registry_path = self.semantic_path.parent / "business_terms_registry.json"
        if not registry_path.exists():
            return default

        payload = json.loads(registry_path.read_text(encoding="utf-8-sig"))
        terms = payload.get("terms", {})
        for term, info in terms.items():
            aliases = list(set((default.get(term, {}).get("aliases", []) or []) + info.get("aliases", [])))
            default[term] = {
                "aliases": aliases,
                "default_table": info.get("default_table") or default.get(term, {}).get("default_table"),
                "definition": info.get("definition", ""),
            }
        return default

    def _default_table_for_term(self, term: str) -> str | None:
        for metric_name, metric_info in self.metadata_store.get_metrics().items():
            if metric_name == term:
                return metric_info.get("default_table")
        return None

    def _build_graph(self):
        if nx is None:
            return None
        graph = nx.Graph()
        for table in self.tables:
            graph.add_node(table)
        for relation in self.metadata_store.get_join_relations():
            pair = tuple(sorted((relation.source_table, relation.target_table)))
            learned_weight = self.join_pair_weights.get(pair, 0.0)
            graph.add_edge(
                relation.source_table,
                relation.target_table,
                key=relation.join_key,
                weight=0.6 + learned_weight,
            )
        return graph

    def _build_column_docs(self) -> tuple[list[str], list[str]]:
        docs: list[str] = []
        tables: list[str] = []
        for table in self.tables:
            model = self.models.get(table, {})
            desc_by_col = {col.get("name"): col for col in model.get("columns", [])}
            for col in self.metadata_store.get_table_schema(table):
                col_name = col["name"]
                semantic_col = desc_by_col.get(col_name, {})
                aliases = " ".join(semantic_col.get("aliases", []) or [])
                description = semantic_col.get("description", "")
                docs.append(f"table {table} column {col_name} {description} {aliases}".strip())
                tables.append(table)
        return docs, tables

    def _init_encoder(self):
        if SentenceTransformer is None:
            return None
        try:
            return SentenceTransformer("all-MiniLM-L6-v2")
        except Exception:
            return None

    def _build_faiss_index(self):
        if self._encoder is None or faiss is None or not self._column_docs or np is None:
            return None
        try:
            vecs = np.asarray(self._encoder.encode(self._column_docs, normalize_embeddings=True), dtype=np.float32)
            index = faiss.IndexFlatIP(vecs.shape[1])
            index.add(vecs)
            return index
        except Exception:
            return None

    def _score_with_business_terms(self, q: str) -> dict[str, float]:
        scores = defaultdict(float)
        for term, info in self.registry.items():
            aliases = [term, *(info.get("aliases", []) or [])]
            if not any(alias and alias.lower() in q for alias in aliases):
                continue

            preferred = info.get("default_table")
            if preferred and preferred in self.tables:
                scores[preferred] += 2.2

            for table_name, model in self.models.items():
                if table_name not in self.tables:
                    continue
                for col in model.get("columns", []):
                    col_aliases = [col.get("name", ""), *(col.get("aliases", []) or [])]
                    if any(alias and alias.lower() in q for alias in col_aliases):
                        scores[table_name] += 1.3
        return scores

    def _score_with_semantic_vector(self, question: str, k: int = 20) -> dict[str, float]:
        if not self._column_docs:
            return {}

        if self._encoder is not None and self._faiss_index is not None and np is not None:
            query_vec = np.asarray(self._encoder.encode([question], normalize_embeddings=True), dtype=np.float32)
            distances, indices = self._faiss_index.search(query_vec, min(k, len(self._column_docs)))
            table_scores = defaultdict(float)
            for rank, (idx, score) in enumerate(zip(indices[0], distances[0], strict=False)):
                if idx < 0:
                    continue
                table_scores[self._doc_table[int(idx)]] += max(0.0, float(score)) * (1.0 / math.sqrt(rank + 1))
            return table_scores

        token_re = re.compile(r"[a-zA-Z0-9_]+")
        q_tokens = set(token_re.findall(question.lower()))
        if not q_tokens:
            return {}
        table_scores = defaultdict(float)
        for doc, table in zip(self._column_docs, self._doc_table, strict=False):
            d_tokens = set(token_re.findall(doc.lower()))
            overlap = len(q_tokens & d_tokens)
            if overlap > 0:
                table_scores[table] += overlap / max(1.0, len(q_tokens))
        return table_scores

    def _score_with_literal_signals(self, q: str) -> dict[str, float]:
        scores = defaultdict(float)
        for table in self.tables:
            if table.lower() in q:
                scores[table] += 2.0
            for col in self.metadata_store.get_columns(table):
                if col.lower() in q:
                    scores[table] += 0.8
        return scores

    def _expand_with_graph_walk(self, seeds: list[str]) -> dict[str, float]:
        scores = defaultdict(float)
        if not seeds:
            return scores

        if self._graph is None:
            neighbor_map: dict[str, set[str]] = defaultdict(set)
            for relation in self.metadata_store.get_join_relations():
                neighbor_map[relation.source_table].add(relation.target_table)
                neighbor_map[relation.target_table].add(relation.source_table)
            for seed in seeds:
                for n1 in neighbor_map.get(seed, set()):
                    w1 = self._edge_weight(seed, n1)
                    scores[n1] += 0.45 + 0.75 * w1
                    for n2 in neighbor_map.get(n1, set()):
                        if n2 == seed:
                            continue
                        w2 = self._edge_weight(n1, n2)
                        scores[n2] += 0.18 + 0.45 * ((w1 + w2) / 2.0)
            return scores

        for seed in seeds:
            if seed not in self._graph:
                continue
            for n1 in self._graph.neighbors(seed):
                w1 = self._edge_weight(seed, n1)
                scores[n1] += 0.45 + 0.75 * w1
                for n2 in self._graph.neighbors(n1):
                    if n2 == seed:
                        continue
                    w2 = self._edge_weight(n1, n2)
                    scores[n2] += 0.18 + 0.45 * ((w1 + w2) / 2.0)
        return scores

    def _edge_weight(self, left: str, right: str) -> float:
        pair = tuple(sorted((left, right)))
        return min(1.0, max(0.0, self.join_pair_weights.get(pair, 0.0)))

    def _ensure_registry_preferred_tables(self, scores: dict[str, float], q: str) -> None:
        for term, info in self.registry.items():
            aliases = [term, *(info.get("aliases", []) or [])]
            if any(alias and alias.lower() in q for alias in aliases):
                table = info.get("default_table")
                if table and table in self.tables:
                    scores[table] += 0.5
