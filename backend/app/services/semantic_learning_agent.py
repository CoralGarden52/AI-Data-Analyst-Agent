from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from app.config import settings
from app.models import IntentSpec
from app.services.intent_parser import IntentParser
from app.services.llm_client import LLMClient
from app.services.metadata_store import MetadataStore
from app.services.semantic_layer import SemanticLayer


@dataclass
class SemanticLearningResult:
    selected_tables: list[str]
    schema_context: str
    matched_terms: list[dict[str, Any]]
    join_hints: list[dict[str, Any]]
    notes: list[str]


class SemanticLearningAgent:
    """LLM-enabled semantic agent.

    Responsibilities:
    1) Extract structured semantic intent (metric/dimension/time grain) with an explicit LLM prompt.
    2) Retrieve candidate tables and join hints for SQL generation.
    """

    SYSTEM_PROMPT = (
        "You are SemanticLearningAgent for enterprise analytics.\n"
        "Task: extract structured intent before SQL generation.\n"
        "You must output strict JSON only.\n"
        "Rules:\n"
        "- Prefer explicit business metric and dimension terms from the provided dictionaries.\n"
        "- Map Chinese and English synonyms to canonical names.\n"
        "- If question asks trend/变化趋势, include dimension 'date'.\n"
        "- If question includes 近N天/最近N天/N days, set time_days=N.\n"
        "- Keep dimensions and metrics compact and relevant.\n"
        "- If uncertain, return empty list for that field and let fallback parser handle it.\n"
        "JSON schema:\n"
        "{\n"
        '  "metrics": ["gmv"],\n'
        '  "dimensions": ["region", "channel"],\n'
        '  "filters": [{"field":"business_line","op":"=","value":"food_delivery"}],\n'
        '  "time_days": 30,\n'
        '  "time_grain": "day",\n'
        '  "question_goal": "describe"\n'
        "}"
    )

    def __init__(self, semantic_layer: SemanticLayer, metadata_store: MetadataStore):
        self.semantic_layer = semantic_layer
        self.metadata_store = metadata_store
        self.fallback_parser = IntentParser()
        self._llm = self._init_llm()

    def extract_intent_with_llm(self, question: str, fallback_intent: IntentSpec) -> tuple[IntentSpec, dict[str, Any]]:
        trace: dict[str, Any] = {
            "enabled": bool(self._llm),
            "mode": "fallback_parser",
            "events": [],
            "prompt_preview": "",
        }
        if not self._llm:
            trace["events"].append("LLM disabled/unavailable. Use fallback intent parser.")
            return fallback_intent, trace

        allowed_metrics = sorted(self.metadata_store.get_metrics().keys())
        allowed_dims = self._allowed_dimensions()
        user_prompt = self._build_intent_prompt(question, allowed_metrics, allowed_dims)
        trace["prompt_preview"] = user_prompt[:1800]

        try:
            payload = self._llm.chat_json(self.SYSTEM_PROMPT, user_prompt)
            llm_intent = self._normalize_llm_intent(payload, fallback_intent, allowed_metrics, allowed_dims)
            trace["mode"] = "semantic_learning_llm"
            trace["events"].append("LLM semantic extraction succeeded.")
            trace["raw"] = payload
            return llm_intent, trace
        except Exception as exc:
            trace["events"].append(f"LLM semantic extraction failed: {exc}")
            return fallback_intent, trace

    def analyze(self, question: str, top_k: int = 6) -> SemanticLearningResult:
        selected_tables = self.semantic_layer.select_tables(question, top_k=top_k)
        schema_context = self.semantic_layer.schema_context(selected_tables)
        matched_terms = self._match_business_terms(question)
        join_hints = self._build_join_hints(selected_tables)
        notes = self._build_notes(selected_tables, matched_terms, join_hints)
        notes.append(f"Catalog descriptions loaded: {len(self.semantic_layer.all_table_descriptions)} tables.")
        notes.append(self._llm_mode_note())

        if notes:
            schema_context = f"{schema_context}\n\nSemantic Learning Hints:\n" + "\n".join(f"- {n}" for n in notes)

        return SemanticLearningResult(
            selected_tables=selected_tables,
            schema_context=schema_context,
            matched_terms=matched_terms,
            join_hints=join_hints,
            notes=notes,
        )

    def _build_intent_prompt(self, question: str, allowed_metrics: list[str], allowed_dims: list[str]) -> str:
        business_terms = self.semantic_layer.business_terms
        catalog = self.semantic_layer.catalog_context(max_columns=5)
        return (
            f"Question:\n{question}\n\n"
            f"Allowed metrics: {allowed_metrics}\n"
            f"Allowed dimensions: {allowed_dims}\n"
            f"Business terms dictionary: {business_terms}\n\n"
            f"Warehouse catalog summary:\n{catalog}\n"
        )

    def _allowed_dimensions(self) -> list[str]:
        dims: set[str] = set()
        for term in self.semantic_layer.business_terms.keys():
            token = str(term or "").strip()
            if token:
                dims.add(token)
        dims.add("date")
        return sorted(dims)

    @staticmethod
    def _build_time_range(days: int) -> dict[str, str]:
        days = max(1, min(365, days))
        today = date.today()
        end = today
        start = today - timedelta(days=days - 1)
        previous_start = start - timedelta(days=days)
        previous_end = start - timedelta(days=1)
        return {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "compare": "previous_period",
            "previous_start": previous_start.isoformat(),
            "previous_end": previous_end.isoformat(),
        }

    def _normalize_llm_intent(
        self,
        payload: dict[str, Any],
        fallback_intent: IntentSpec,
        allowed_metrics: list[str],
        allowed_dims: list[str],
    ) -> IntentSpec:
        metrics = [m for m in (payload.get("metrics") or []) if isinstance(m, str) and m in allowed_metrics]
        dimensions = [d for d in (payload.get("dimensions") or []) if isinstance(d, str) and d in allowed_dims]
        filters = payload.get("filters") if isinstance(payload.get("filters"), list) else []
        question_goal = str(payload.get("question_goal") or fallback_intent.question_goal)
        analysis_type = "trend_compare" if question_goal == "find_reasons_for_drop" else "summary"

        time_days_raw = payload.get("time_days")
        try:
            time_days = int(time_days_raw) if time_days_raw is not None else self._infer_days_from_fallback(fallback_intent)
        except Exception:
            time_days = self._infer_days_from_fallback(fallback_intent)
        time_range = self._build_time_range(time_days)

        if not metrics:
            metrics = list(fallback_intent.metrics)
        if not dimensions:
            dimensions = list(fallback_intent.dimensions)
        if not filters:
            filters = list(fallback_intent.filters)

        if self._looks_like_trend(payload, dimensions):
            if "date" not in dimensions:
                dimensions = ["date", *[d for d in dimensions if d != "date"]]

        return IntentSpec(
            analysis_type=analysis_type,
            metrics=metrics,
            dimensions=dimensions,
            filters=filters,
            time_range=time_range,
            question_goal=question_goal,
        )

    @staticmethod
    def _infer_days_from_fallback(intent: IntentSpec) -> int:
        start = intent.time_range.get("start")
        end = intent.time_range.get("end")
        if not start or not end:
            return 30
        try:
            s = date.fromisoformat(start)
            e = date.fromisoformat(end)
            return max(1, (e - s).days + 1)
        except Exception:
            return 30

    @staticmethod
    def _looks_like_trend(payload: dict[str, Any], dimensions: list[str]) -> bool:
        grain = str(payload.get("time_grain") or "").lower()
        if grain in {"day", "date", "week", "month"}:
            return True
        return "date" in dimensions

    def _match_business_terms(self, question: str) -> list[dict[str, Any]]:
        q = question.lower()
        matched: list[dict[str, Any]] = []
        for term, aliases in self.semantic_layer.business_terms.items():
            candidates = [term, *(aliases or [])]
            hit_aliases = [token for token in candidates if token and token.lower() in q]
            if not hit_aliases:
                continue
            matched.append(
                {
                    "term": term,
                    "matched_aliases": sorted(set(hit_aliases)),
                }
            )
        return matched

    def _build_join_hints(self, selected_tables: list[str]) -> list[dict[str, Any]]:
        weights = self.metadata_store.get_join_pattern_weights()
        hints: list[dict[str, Any]] = []
        seen_pairs: set[tuple[str, str]] = set()

        for rel in self.metadata_store.get_join_relations():
            if rel.source_table not in selected_tables or rel.target_table not in selected_tables:
                continue
            pair = tuple(sorted((rel.source_table, rel.target_table)))
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            hints.append(
                {
                    "left": pair[0],
                    "right": pair[1],
                    "join_key": rel.join_key,
                    "join_type": rel.join_type,
                    "learned_weight": round(float(weights.get(pair, 0.0)), 4),
                }
            )

        hints.sort(key=lambda item: item["learned_weight"], reverse=True)
        return hints

    @staticmethod
    def _build_notes(
        selected_tables: list[str], matched_terms: list[dict[str, Any]], join_hints: list[dict[str, Any]]
    ) -> list[str]:
        notes: list[str] = []
        if selected_tables:
            notes.append(f"Candidate tables: {', '.join(selected_tables)}")
        if matched_terms:
            pieces = [f"{item['term']}({', '.join(item['matched_aliases'])})" for item in matched_terms]
            notes.append(f"Matched business terms: {', '.join(pieces)}")
        if join_hints:
            top = join_hints[0]
            notes.append(
                "Top learned join path: "
                f"{top['left']} <-> {top['right']} on {top['join_key']} (weight={top['learned_weight']})"
            )
        return notes

    def _llm_mode_note(self) -> str:
        if self._llm:
            return "Semantic intent extractor: LLM-enabled with dedicated prompt."
        return "Semantic intent extractor: fallback-only (LLM disabled/unavailable)."

    @staticmethod
    def _init_llm() -> LLMClient | None:
        if not settings.llm_enabled():
            return None
        try:
            return LLMClient()
        except Exception:
            return None
