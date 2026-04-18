from __future__ import annotations

import re
from datetime import date, timedelta

from app.models import IntentSpec


class IntentParser:
    def parse(self, question: str) -> IntentSpec:
        q = (question or "").lower()
        metrics = self._extract_metrics(q)
        dimensions = self._extract_dimensions(q)
        filters = self._extract_filters(q)
        time_range = self._extract_time_range(q)
        goal = self._extract_goal(q)
        analysis_type = "trend_compare" if goal == "find_reasons_for_drop" else "summary"

        return IntentSpec(
            analysis_type=analysis_type,
            metrics=metrics,
            dimensions=dimensions,
            filters=filters,
            time_range=time_range,
            question_goal=goal,
        )

    @staticmethod
    def _extract_metrics(question: str) -> list[str]:
        # Keep fallback parser domain-agnostic. Semantic learning will map metrics.
        return []

    @staticmethod
    def _extract_dimensions(question: str) -> list[str]:
        dims: list[str] = []
        if any(token in question for token in ["trend", "趋势", "走势", "变化", "按天", "每日"]):
            dims.append("date")
        return dims

    @staticmethod
    def _extract_filters(question: str) -> list[dict[str, str]]:
        # Keep fallback parser domain-agnostic. Semantic learning will extract filters.
        return []

    @staticmethod
    def _extract_time_range(question: str) -> dict[str, str]:
        today = date.today()
        days = 30

        num_match = re.search(r"(\d+)\s*(day|days|天)", question)
        if num_match:
            days = int(num_match.group(1))
        elif "week" in question or "7天" in question:
            days = 7
        elif "quarter" in question or "90天" in question:
            days = 90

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

    @staticmethod
    def _extract_goal(question: str) -> str:
        reason_keys = ["why", "reason", "drop", "下降", "下滑", "减少"]
        return "find_reasons_for_drop" if any(key in question for key in reason_keys) else "describe"
