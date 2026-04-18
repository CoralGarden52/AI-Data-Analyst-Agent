from __future__ import annotations

import json
from typing import Any

from app.config import settings
from app.models import AnalysisResponse
from app.services.llm_client import LLMClient


class NextQuestionAgent:
    """Dedicated agent that generates follow-up analytics questions."""

    SYSTEM_PROMPT = (
        "You are Follow-up Question Agent (F) for enterprise analytics.\n"
        "You must read the full analysis output and propose the most valuable next questions.\n"
        "Requirements:\n"
        "1) Output must be Chinese.\n"
        "2) Return JSON only: {\"questions\": [\"...\", \"...\", \"...\"]}.\n"
        "3) Return exactly 3 questions, each actionable for the next analysis step.\n"
        "4) Do not repeat the original user question. Do not add explanations.\n"
        "5) Prioritize anomaly breakdown, comparison validation, and root-cause drill-down.\n"
        "6) If original question is empty, generate good starter questions for the dataset."
    )

    def __init__(self) -> None:
        self._llm = self._init_llm()

    def enabled(self) -> bool:
        return self._llm is not None

    def suggest(
        self,
        dataset_id: str,
        question: str,
        result: AnalysisResponse | None,
    ) -> list[str]:
        if not self._llm:
            return []

        user_prompt = self._build_prompt(dataset_id=dataset_id, question=question, result=result)
        payload = self._llm.chat_json(self.SYSTEM_PROMPT, user_prompt)
        return self._coerce_questions(payload)

    @staticmethod
    def _coerce_questions(payload: dict[str, Any]) -> list[str]:
        raw = payload.get("questions")
        if not isinstance(raw, list):
            return []

        normalized: list[str] = []
        seen: set[str] = set()
        for item in raw:
            text = str(item).strip()
            if not text:
                continue
            if text in seen:
                continue
            seen.add(text)
            normalized.append(text)
            if len(normalized) >= 3:
                break
        return normalized

    @staticmethod
    def _build_prompt(dataset_id: str, question: str, result: AnalysisResponse | None) -> str:
        payload: dict[str, Any] = {
            "dataset_id": dataset_id,
            "question": question,
            "starter_mode": not bool(question.strip()),
            "analysis_result": {},
        }
        if result is not None:
            attempts = result.sql_attempts or []
            payload["analysis_result"] = {
                "selected_tables": result.selected_tables,
                "insight_headline": result.insight.headline,
                "key_findings": result.insight.key_findings[:5],
                "columns": result.execution_result.columns,
                "rows_preview": result.execution_result.rows[:8],
                "row_count": result.execution_result.row_count,
                "sql_strategy": (result.sql_generation_trace.strategy if result.sql_generation_trace else "unknown"),
                "final_sql": attempts[-1].sql if attempts else "",
                "reasoning_steps": [step.model_dump() for step in result.reasoning_trace[:8]],
            }
        return (
            "Generate next-step suggested questions from the following JSON context:\n"
            f"{json.dumps(payload, ensure_ascii=False)}"
        )

    @staticmethod
    def _init_llm() -> LLMClient | None:
        if not settings.next_question_llm_enabled():
            return None
        try:
            return LLMClient(
                api_key=settings.next_question_llm_api_key,
                base_url=settings.next_question_llm_base_url,
                model=settings.next_question_llm_model_id,
                temperature=settings.next_question_llm_temperature,
                max_tokens=settings.next_question_llm_max_tokens,
                timeout_seconds=settings.next_question_llm_timeout_seconds,
            )
        except Exception:
            return None
