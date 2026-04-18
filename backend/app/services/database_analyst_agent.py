from __future__ import annotations

from app.models import AnalysisResponse
from app.services.next_question_agent import NextQuestionAgent


class DatabaseAnalystAgent:
    """Advisor agent that delegates question suggestion to NextQuestionAgent."""

    def __init__(self) -> None:
        self.next_question_agent = NextQuestionAgent()

    def starter_questions(self, dataset_id: str) -> list[str]:
        try:
            return self.next_question_agent.suggest(
                dataset_id=dataset_id,
                question="",
                result=None,
            )
        except Exception:
            return []

    def guided_next_questions(
        self,
        dataset_id: str,
        question: str,
        result: AnalysisResponse | None = None,
    ) -> list[str]:
        try:
            return self.next_question_agent.suggest(
                dataset_id=dataset_id,
                question=question,
                result=result,
            )
        except Exception:
            return []
