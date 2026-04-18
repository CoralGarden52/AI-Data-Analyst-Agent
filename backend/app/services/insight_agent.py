from __future__ import annotations

from app.models import ExecutionResult, InsightSummary, IntentSpec


class InsightAgent:
    def summarize(self, intent: IntentSpec, result: ExecutionResult) -> InsightSummary:
        if result.row_count == 0:
            return InsightSummary(
                headline="No rows returned for current filter conditions.",
                key_findings=[
                    "The query executed successfully but returned an empty result set.",
                    "Please verify the date range, filters, and available data in source tables.",
                ],
                chart_suggestions=["table"],
                next_questions=[
                    "Can we expand the time range?",
                    "Can we remove strict filters and rerun?",
                ],
            )

        chart_type = self._recommend_chart(intent, result)
        findings = self._simple_findings(result)

        return InsightSummary(
            headline=f"Found {result.row_count} rows for this analysis request.",
            key_findings=findings,
            chart_suggestions=[chart_type],
            next_questions=[
                "What changed versus previous period by top segments?",
                "Which segment contributes the largest absolute decline?",
                "Should we drill down by region and channel next?",
            ],
        )

    def _recommend_chart(self, intent: IntentSpec, result: ExecutionResult) -> str:
        cols = [c.lower() for c in result.columns]
        if any("date" in c or "time" in c for c in cols):
            return "line"
        if any("ratio" in c or "pct" in c or "share" in c for c in cols):
            return "pie"
        if len(intent.dimensions) >= 1:
            return "bar"
        return "table"

    @staticmethod
    def _simple_findings(result: ExecutionResult) -> list[str]:
        findings: list[str] = []
        numeric_cols = []
        for key in result.columns:
            values = [row.get(key) for row in result.rows]
            if values and all(isinstance(v, (int, float)) for v in values if v is not None):
                numeric_cols.append(key)

        for col in numeric_cols[:2]:
            values = [float(row[col]) for row in result.rows if row.get(col) is not None]
            if not values:
                continue
            findings.append(f"{col}: min={min(values):.2f}, max={max(values):.2f}, avg={sum(values)/len(values):.2f}")

        if not findings:
            findings.append("No numeric columns were found for default statistical summary.")

        return findings
