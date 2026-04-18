from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from app.config import settings
from app.models import AnalysisResponse, LangSmithTrace, ReportGenerateResponse
from app.services.llm_client import LLMClient

logger = logging.getLogger(__name__)


class ReportAgent:
    """Generate report markdown and ECharts option from SQL analysis outputs."""

    def __init__(self) -> None:
        self._model_id = settings.report_llm_model_id

    @staticmethod
    def _trim_analysis_payload(result: AnalysisResponse) -> dict[str, Any]:
        payload = result.model_dump()
        execution = payload.get("execution_result", {})
        rows = execution.get("rows", []) or []
        execution["rows"] = rows[:80]
        payload["execution_result"] = execution
        attempts = payload.get("sql_attempts", []) or []
        payload["sql_attempts"] = attempts[:8]
        return payload

    @staticmethod
    def _summarize_history_item(result: AnalysisResponse) -> dict[str, Any]:
        final_sql = result.sql_attempts[-1].sql if result.sql_attempts else ""
        return {
            "question": result.question,
            "dataset_id": result.dataset_id,
            "row_count": result.execution_result.row_count,
            "columns": result.execution_result.columns[:20],
            "sample_rows": result.execution_result.rows[:10],
            "final_sql": final_sql,
            "sql_attempts": [item.model_dump() for item in result.sql_attempts[:5]],
            "insight": result.insight.model_dump(),
        }

    @staticmethod
    def _fallback_option(analysis: AnalysisResponse) -> dict[str, Any]:
        columns = analysis.execution_result.columns
        rows = analysis.execution_result.rows
        if not columns or not rows:
            return {"title": {"text": "No Data", "left": "center", "top": "middle"}}

        x_key = columns[0]
        y_key = columns[1] if len(columns) > 1 else columns[0]
        x_data = [str(row.get(x_key, "")) for row in rows]
        y_data: list[float] = []
        for row in rows:
            try:
                y_data.append(float(row.get(y_key, 0) or 0))
            except Exception:
                y_data.append(0.0)
        return {
            "tooltip": {"trigger": "axis"},
            "xAxis": {"type": "category", "data": x_data},
            "yAxis": {"type": "value"},
            "series": [{"type": "bar", "data": y_data}],
        }

    @staticmethod
    def _append_debug(debug_logs: list[str], stage: str, message: str) -> None:
        line = f"[{stage}] {message}"
        debug_logs.append(line)
        logger.info("report_agent %s", line)

    def _start_langsmith_run(
        self,
        *,
        run_inputs: dict[str, Any],
        debug_logs: list[str],
    ) -> tuple[dict[str, Any], LangSmithTrace]:
        run_name = f"report_agent_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}"
        trace = LangSmithTrace(
            enabled=settings.langsmith_tracing,
            project=settings.langsmith_project or None,
            run_name=run_name,
            trace_url=settings.langsmith_project_url or None,
            note="ReportAgent explicit run trace.",
        )
        state: dict[str, Any] = {"run_id": None, "client": None}

        if not settings.langsmith_tracing:
            self._append_debug(debug_logs, "langsmith", "disabled")
            return state, trace
        if not settings.langsmith_api_key:
            self._append_debug(debug_logs, "langsmith", "api_key empty")
            trace.note = "LangSmith api key empty."
            return state, trace

        try:
            from langsmith import Client

            client = Client(api_key=settings.langsmith_api_key, api_url=settings.langsmith_endpoint)
            run_id = str(uuid4())
            client.create_run(
                name=run_name,
                id=run_id,
                run_type="chain",
                project_name=settings.langsmith_project or "default",
                inputs=run_inputs,
            )
            state = {"run_id": run_id, "client": client}
            self._append_debug(debug_logs, "langsmith", f"run started: {run_name}")
            return state, trace
        except Exception as exc:
            self._append_debug(debug_logs, "langsmith", f"start failed: {exc}")
            logger.exception("report_agent langsmith start failed")
            trace.note = f"LangSmith start failed: {exc}"
            return state, trace

    def _finish_langsmith_run(
        self,
        *,
        state: dict[str, Any],
        success: bool,
        outputs: dict[str, Any],
        error: str | None,
        debug_logs: list[str],
    ) -> None:
        run_id = state.get("run_id")
        client = state.get("client")
        if not run_id or client is None:
            return
        try:
            client.update_run(
                run_id,
                end_time=datetime.now(timezone.utc),
                outputs=outputs,
                error=error,
                extra={"success": success},
            )
            self._append_debug(debug_logs, "langsmith", f"run finished success={success}")
        except Exception as exc:
            self._append_debug(debug_logs, "langsmith", f"finish failed: {exc}")
            logger.exception("report_agent langsmith finish failed")

    def _fallback(
        self,
        *,
        question: str,
        analysis: AnalysisResponse,
        warning: str,
        error_detail: str | None,
        debug_logs: list[str],
        langsmith_trace: LangSmithTrace,
    ) -> ReportGenerateResponse:
        answer_md = (
            "# 数据分析报告（Fallback）\n\n"
            f"- 问题: {question}\n"
            f"- 数据集: {analysis.dataset_id}\n\n"
            "## 核心结论\n\n"
            + "\n".join(f"- {item}" for item in analysis.insight.key_findings[:6])
            + "\n\n## 说明\n\n"
            "LLM 报告生成失败或不可用，当前为兜底报告。请查看 warning / error_detail / debug_logs。"
        )
        return ReportGenerateResponse(
            chart_type="bar",
            chart_title="Fallback Chart",
            chart_summary="Default chart because LLM report generation failed or unavailable.",
            echarts_option=self._fallback_option(analysis),
            answer_markdown=answer_md,
            llm_used=False,
            llm_model=self._model_id,
            warning=warning,
            error_detail=error_detail,
            debug_logs=debug_logs,
            langsmith_trace=langsmith_trace,
        )

    def generate(
        self,
        question: str,
        analysis: AnalysisResponse,
        analysis_history: list[AnalysisResponse] | None = None,
    ) -> ReportGenerateResponse:
        debug_logs: list[str] = []
        history = analysis_history or []
        if not history:
            history = [analysis]
        history_payload = [self._summarize_history_item(item) for item in history]

        self._append_debug(debug_logs, "start", f"dataset={analysis.dataset_id}")
        self._append_debug(debug_logs, "context", f"history_count={len(history_payload)}")

        system_prompt = (
            "You are a senior data analyst and BI visualization expert. "
            "Use only provided SQL analysis/query outputs and the user question. "
            "You must consider both current result and historical SQL analyses in this session."
        )
        user_payload = {
            "question": question,
            "dataset_id": analysis.dataset_id,
            "current_analysis_result": self._trim_analysis_payload(analysis),
            "all_session_sql_analyses": history_payload,
        }
        user_prompt = (
            "Return JSON with fields: chart_type, chart_title, chart_summary, echarts_option, answer_markdown.\n"
            "Requirements:\n"
            "- MUST use all_session_sql_analyses and current_analysis_result.\n"
            "- answer_markdown must directly answer user question.\n"
            "- include key evidence from SQL outputs.\n"
            "- choose a chart that best explains trends/distribution/comparison in this context.\n"
            f"Input:\n{json.dumps(user_payload, ensure_ascii=False)}"
        )

        langsmith_inputs: dict[str, Any] = {
            "agent": "report_agent",
            "dataset_id": analysis.dataset_id,
            "question": question,
            "history_count": len(history_payload),
            # keep run input readable and bounded
            "current_analysis_preview": {
                "row_count": analysis.execution_result.row_count,
                "columns": analysis.execution_result.columns[:20],
                "sample_rows": analysis.execution_result.rows[:8],
                "final_sql": analysis.sql_attempts[-1].sql if analysis.sql_attempts else "",
            },
            "history_preview": history_payload[:5],
            "prompt_preview": {
                "system_prompt": system_prompt,
                "user_prompt_head": user_prompt[:1200],
            },
        }

        langsmith_state, langsmith_trace = self._start_langsmith_run(
            run_inputs=langsmith_inputs,
            debug_logs=debug_logs,
        )

        if not settings.report_llm_enabled():
            response = self._fallback(
                question=question,
                analysis=analysis,
                warning="report_llm_not_configured",
                error_detail="REPORT_LLM_API_KEY or REPORT_LLM_MODEL_ID is empty.",
                debug_logs=debug_logs,
                langsmith_trace=langsmith_trace,
            )
            self._finish_langsmith_run(
                state=langsmith_state,
                success=False,
                outputs={
                    "chart_type": response.chart_type,
                    "chart_title": response.chart_title,
                    "chart_summary": response.chart_summary[:400],
                    "has_echarts_option": bool(response.echarts_option),
                    "echarts_option_keys": list(response.echarts_option.keys())[:30],
                    "answer_markdown_preview": response.answer_markdown[:1200],
                    "answer_markdown_length": len(response.answer_markdown or ""),
                    "llm_used": response.llm_used,
                    "llm_model": response.llm_model,
                    "llm_request_id": response.llm_request_id,
                    "warning": response.warning,
                    "error_detail": response.error_detail,
                },
                error=response.error_detail,
                debug_logs=debug_logs,
            )
            return response

        try:
            self._append_debug(debug_logs, "llm", f"calling model={self._model_id}")
            parsed, meta = LLMClient(
                api_key=settings.report_llm_api_key,
                base_url=settings.report_llm_base_url,
                model=settings.report_llm_model_id,
                temperature=settings.report_llm_temperature,
                max_tokens=settings.report_llm_max_tokens,
                timeout_seconds=settings.report_llm_timeout_seconds,
            ).chat_json_with_meta(system_prompt, user_prompt)
            self._append_debug(debug_logs, "llm", f"request_id={meta.get('request_id')}")

            option = parsed.get("echarts_option")
            if not isinstance(option, dict):
                self._append_debug(debug_logs, "parse", "invalid echarts_option, fallback option used")
                option = self._fallback_option(analysis)

            markdown = parsed.get("answer_markdown")
            if not isinstance(markdown, str) or not markdown.strip():
                self._append_debug(debug_logs, "parse", "empty answer_markdown, fallback markdown used")
                markdown = self._fallback(
                    question=question,
                    analysis=analysis,
                    warning="llm_empty_markdown",
                    error_detail="answer_markdown empty",
                    debug_logs=debug_logs.copy(),
                    langsmith_trace=langsmith_trace,
                ).answer_markdown

            response = ReportGenerateResponse(
                chart_type=str(parsed.get("chart_type") or "bar"),
                chart_title=str(parsed.get("chart_title") or "Business Chart"),
                chart_summary=str(parsed.get("chart_summary") or ""),
                echarts_option=option,
                answer_markdown=markdown,
                llm_used=True,
                llm_model=str(meta.get("model") or self._model_id),
                llm_request_id=str(meta.get("request_id") or ""),
                debug_logs=debug_logs,
                langsmith_trace=langsmith_trace,
            )
            self._finish_langsmith_run(
                state=langsmith_state,
                success=True,
                outputs={
                    "history_count": len(history_payload),
                    "chart_type": response.chart_type,
                    "chart_title": response.chart_title,
                    "chart_summary": response.chart_summary[:400],
                    "has_echarts_option": bool(response.echarts_option),
                    "echarts_option_keys": list(response.echarts_option.keys())[:30],
                    "answer_markdown_preview": response.answer_markdown[:1200],
                    "answer_markdown_length": len(response.answer_markdown or ""),
                    "llm_used": response.llm_used,
                    "llm_model": response.llm_model,
                    "llm_request_id": response.llm_request_id,
                    "warning": response.warning,
                },
                error=None,
                debug_logs=debug_logs,
            )
            return response
        except Exception as exc:
            logger.exception("report_agent failed dataset=%s question=%s", analysis.dataset_id, question)
            self._append_debug(debug_logs, "error", f"{exc.__class__.__name__}: {exc}")
            response = self._fallback(
                question=question,
                analysis=analysis,
                warning=f"llm_report_failed: {exc}",
                error_detail=str(exc),
                debug_logs=debug_logs,
                langsmith_trace=langsmith_trace,
            )
            self._finish_langsmith_run(
                state=langsmith_state,
                success=False,
                outputs={
                    "history_count": len(history_payload),
                    "chart_type": response.chart_type,
                    "chart_title": response.chart_title,
                    "chart_summary": response.chart_summary[:400],
                    "has_echarts_option": bool(response.echarts_option),
                    "echarts_option_keys": list(response.echarts_option.keys())[:30],
                    "answer_markdown_preview": response.answer_markdown[:1200],
                    "answer_markdown_length": len(response.answer_markdown or ""),
                    "llm_used": response.llm_used,
                    "llm_model": response.llm_model,
                    "llm_request_id": response.llm_request_id,
                    "warning": response.warning,
                    "error_detail": response.error_detail,
                },
                error=response.error_detail,
                debug_logs=debug_logs,
            )
            return response
