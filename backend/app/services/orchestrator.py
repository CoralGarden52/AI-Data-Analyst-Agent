from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, TypedDict

from langgraph.constants import END, START
from langgraph.graph import StateGraph

from app.config import settings
from app.models import AnalysisResponse, JoinPlan, JoinStep, LogicalPlan, SQLAttempt
from app.services.database_analyst_agent import DatabaseAnalystAgent
from app.services.execution_service import ExecutionService
from app.services.insight_agent import InsightAgent
from app.services.intent_parser import IntentParser
from app.services.langchain_sql_agent import LangChainSQLAgentService
from app.services.metadata_store import MetadataStore
from app.services.repair_agent import RepairAgent
from app.services.semantic_learning_agent import SemanticLearningAgent
from app.services.semantic_layer import SemanticLayer
from app.services.sql_review_agent import SQLReviewAgent
from app.services.sql_validator import SQLValidator


class WorkflowState(TypedDict, total=False):
    question: str
    intent: Any
    selected_tables: list[str]
    schema_context: str
    candidate_sql: str
    current_sql: str
    sql_attempts: list[SQLAttempt]
    execution_result: Any
    error: str
    repair_action: str
    retry_count: int
    join_plan: JoinPlan
    logical_plan: LogicalPlan
    insight: Any
    sql_generation_trace: dict[str, Any]
    semantic_learning: dict[str, Any]


class AnalysisExecutionError(RuntimeError):
    def __init__(self, message: str, debug_payload: dict[str, Any] | None = None):
        super().__init__(message)
        self.debug_payload = debug_payload or {}


class AnalysisOrchestrator:
    def __init__(
        self,
        dataset_id: str,
        database_url: str | None = None,
        semantic_path: str | None = None,
    ):
        self.dataset_id = dataset_id
        self.metadata = MetadataStore(database_url or settings.database_url, dataset_id=dataset_id)
        self.intent_parser = IntentParser()
        self.semantic_layer = SemanticLayer(self.metadata, semantic_path=semantic_path)
        self.semantic_learning_agent = SemanticLearningAgent(self.semantic_layer, self.metadata)
        self.langchain_sql = LangChainSQLAgentService(self.metadata)
        self.sql_reviewer = SQLReviewAgent()
        self.sql_validator = SQLValidator()
        self.executor = ExecutionService(self.metadata, max_rows=settings.max_rows)
        self.repair_agent = RepairAgent(self.metadata)
        self.insight_agent = InsightAgent()
        self.database_analyst_agent = DatabaseAnalystAgent()
        self.graph = self._build_graph()

    def _build_graph(self):
        graph = StateGraph(WorkflowState)
        graph.add_node("parse_intent", self._parse_intent)
        graph.add_node("schema_linking", self._schema_linking)
        graph.add_node("generate_sql", self._generate_sql)
        graph.add_node("execute_sql", self._execute_sql)
        graph.add_node("repair_sql", self._repair_sql)
        graph.add_node("summarize", self._summarize)

        graph.add_edge(START, "parse_intent")
        graph.add_edge("parse_intent", "schema_linking")
        graph.add_edge("schema_linking", "generate_sql")
        graph.add_edge("generate_sql", "execute_sql")
        graph.add_conditional_edges(
            "execute_sql",
            self._after_execute,
            {
                "summarize": "summarize",
                "repair_sql": "repair_sql",
                "end": END,
            },
        )
        graph.add_edge("repair_sql", "execute_sql")
        graph.add_edge("summarize", END)

        return graph.compile(name="analysis_sql_graph")

    def _parse_intent(self, state: WorkflowState) -> WorkflowState:
        question = state["question"]
        fallback_intent = self.intent_parser.parse(question)
        intent, intent_trace = self.semantic_learning_agent.extract_intent_with_llm(question, fallback_intent)
        return {
            "intent": intent,
            "semantic_learning": {
                "intent_trace": intent_trace,
            },
        }

    def _schema_linking(self, state: WorkflowState) -> WorkflowState:
        question = state["question"]
        semantic_result = self.semantic_learning_agent.analyze(question)
        selected_tables = semantic_result.selected_tables
        schema_context = semantic_result.schema_context
        join_plan = self._build_join_plan(state["intent"], selected_tables)
        logical_plan = self._build_logical_plan(state["intent"], join_plan)
        semantic_learning = dict(state.get("semantic_learning", {}))
        semantic_learning.update(
            {
                "matched_terms": semantic_result.matched_terms,
                "join_hints": semantic_result.join_hints,
                "notes": semantic_result.notes,
            }
        )
        return {
            "selected_tables": selected_tables,
            "schema_context": schema_context,
            "join_plan": join_plan,
            "logical_plan": logical_plan,
            "semantic_learning": semantic_learning,
        }

    def _generate_sql(self, state: WorkflowState) -> WorkflowState:
        question = state["question"]
        schema_context = state["schema_context"]
        selected_tables = state["selected_tables"]
        sql, sql_trace = self.langchain_sql.propose_sql(question, schema_context, selected_tables)
        return {
            "candidate_sql": sql,
            "current_sql": sql,
            "sql_generation_trace": sql_trace,
            "sql_attempts": state.get("sql_attempts", []),
            "retry_count": state.get("retry_count", 0),
        }

    def _execute_sql(self, state: WorkflowState) -> WorkflowState:
        sql = state.get("current_sql") or state.get("candidate_sql", "")
        attempts = list(state.get("sql_attempts", []))
        attempt_id = len(attempts) + 1
        sql_trace = dict(state.get("sql_generation_trace", {}))

        try:
            passed, review_error = self.sql_reviewer.review(
                question=state.get("question", ""),
                intent=state["intent"],
                sql=sql,
            )
            if not passed:
                self._safe_log_execution(state["question"], sql, success=False, error=review_error)
                attempts.append(
                    SQLAttempt(
                        round=attempt_id,
                        sql=sql,
                        status="failed",
                        error=review_error,
                    )
                )
                events = list(sql_trace.get("events", []))
                events.append(review_error)
                sql_trace["events"] = events
                return {"sql_attempts": attempts, "error": review_error, "sql_generation_trace": sql_trace}

            self.sql_validator.validate(sql)
            self.executor.dry_run(sql)
            result = self.executor.execute(sql)
            if result.row_count == 0:
                empty_error = "empty_result: query returned 0 rows"
                self._safe_log_execution(state["question"], sql, success=False, error=empty_error)
                attempts.append(
                    SQLAttempt(
                        round=attempt_id,
                        sql=sql,
                        status="failed",
                        error=empty_error,
                    )
                )
                return {"sql_attempts": attempts, "error": empty_error}

            self._safe_log_execution(state["question"], sql, success=True, error="")
            attempts.append(SQLAttempt(round=attempt_id, sql=sql, status="success"))
            return {"execution_result": result, "sql_attempts": attempts, "error": ""}
        except Exception as exc:
            error_text = str(exc)
            self._safe_log_execution(state["question"], sql, success=False, error=error_text)
            attempts.append(
                SQLAttempt(
                    round=attempt_id,
                    sql=sql,
                    status="failed",
                    error=error_text,
                )
            )
            return {"sql_attempts": attempts, "error": error_text}

    def _safe_log_execution(self, question: str, sql: str, success: bool, error: str) -> None:
        try:
            self.metadata.log_sql_execution(question=question, sql_text=sql, success=success, error_text=error)
        except Exception:
            # Learning/logging must not impact main query flow.
            return

    def _repair_sql(self, state: WorkflowState) -> WorkflowState:
        attempts = list(state.get("sql_attempts", []))
        repaired = self.repair_agent.repair(
            question=state["question"],
            sql=state.get("current_sql", ""),
            error=state.get("error", ""),
            schema_context=state.get("schema_context", ""),
        )
        retry_count = state.get("retry_count", 0) + 1
        if not repaired:
            if attempts and attempts[-1].status == "failed":
                attempts[-1].repair_action = "repair_failed"
            return {
                "retry_count": settings.max_repair_attempts,
                "repair_action": "repair_failed",
                "sql_attempts": attempts,
            }

        repaired_sql, action = repaired
        if attempts and attempts[-1].status == "failed":
            attempts[-1].repair_action = action

        return {
            "current_sql": repaired_sql,
            "retry_count": retry_count,
            "repair_action": action,
            "sql_attempts": attempts,
        }

    def _summarize(self, state: WorkflowState) -> WorkflowState:
        insight = self.insight_agent.summarize(state["intent"], state["execution_result"])
        return {"insight": insight}

    @staticmethod
    def _after_execute(state: WorkflowState) -> str:
        if state.get("execution_result") is not None:
            return "summarize"
        if state.get("error") and state.get("retry_count", 0) < settings.max_repair_attempts:
            return "repair_sql"
        return "end"

    def _build_join_plan(self, intent, selected_tables: list[str]) -> JoinPlan:
        if not selected_tables:
            raise RuntimeError("No candidate tables selected for SQL planning.")
        base_table = self._resolve_base_table(intent, selected_tables)
        relations = self.metadata.get_join_relations()
        joins: list[JoinStep] = []

        for relation in relations:
            if relation.source_table != base_table or relation.target_table not in selected_tables:
                continue
            joins.append(
                JoinStep(
                    table=relation.target_table,
                    on=f"{relation.source_table}.{relation.join_key} = {relation.target_table}.{relation.join_key}",
                    join_type=relation.join_type,
                )
            )
        return JoinPlan(base_table=base_table, joins=joins, grain_check="order_level")

    def _build_logical_plan(self, intent, join_plan: JoinPlan) -> LogicalPlan:
        metrics = [{"name": metric, "expr": metric} for metric in intent.metrics]
        if not metrics:
            metric_defs = self.metadata.get_metrics()
            for metric_name in metric_defs.keys():
                metrics.append({"name": metric_name, "expr": metric_name})
                break
        if not metrics:
            metrics = [{"name": "metric", "expr": "count(*)"}]
        filters = [f"{f['field']} {f['op']} '{f['value']}'" for f in intent.filters]
        time_field = self._resolve_time_field(intent, join_plan.base_table)
        return LogicalPlan(
            base_table=join_plan.base_table,
            metrics=metrics,
            group_by=intent.dimensions,
            filters=filters,
            time_field=time_field,
            compare_mode="previous_period",
            order_by="1 desc",
            limit=settings.default_limit,
        )

    def _resolve_base_table(self, intent, selected_tables: list[str]) -> str:
        metrics = self.metadata.get_metrics()
        for metric_name in intent.metrics:
            default_table = (metrics.get(metric_name) or {}).get("default_table")
            if default_table in selected_tables:
                return default_table
        return selected_tables[0]

    def _resolve_time_field(self, intent, base_table: str) -> str:
        metrics = self.metadata.get_metrics()
        base_columns = set(self.metadata.get_columns(base_table))
        for metric_name in intent.metrics:
            time_field = str((metrics.get(metric_name) or {}).get("default_time_field") or "")
            if time_field and time_field in base_columns:
                return time_field
        for column in base_columns:
            col = column.lower()
            if "time" in col or "date" in col or col in {"dt", "ts", "timestamp"}:
                return column
        return "time_field"

    def run(self, question: str) -> AnalysisResponse:
        state: WorkflowState = {
            "question": question,
            "retry_count": 0,
            "sql_attempts": [],
        }
        try:
            final_state = self.graph.invoke(state)
            return self._build_response(question, final_state)
        except AnalysisExecutionError:
            raise
        except Exception as exc:
            raise AnalysisExecutionError(
                f"analysis_pipeline_failed: {exc}",
                debug_payload=self._build_failure_debug_payload(
                    question=question,
                    state=state,
                    stage="run",
                    error=str(exc),
                ),
            ) from exc

    def run_stream(self, question: str, emit: Callable[[dict[str, Any]], None]) -> AnalysisResponse:
        state: WorkflowState = {
            "question": question,
            "retry_count": 0,
            "sql_attempts": [],
        }
        current_stage = "start"
        try:
            emit({"stage": "start", "message": "收到问题，开始分析..."})

            current_stage = "parse_intent"
            state.update(self._parse_intent(state))
            intent = state["intent"]
            emit(
                {
                    "stage": "parse_intent",
                    "message": (
                        f"问题解析完成：目标={intent.question_goal}；"
                        f"指标={', '.join(intent.metrics) or 'gmv'}；"
                        f"维度={', '.join(intent.dimensions) or '无'}"
                    ),
                }
            )

            current_stage = "schema_linking"
            state.update(self._schema_linking(state))
            emit(
                {
                    "stage": "schema_linking",
                    "message": f"语义选表完成：{', '.join(state.get('selected_tables', [])) or '无'}",
                }
            )

            current_stage = "generate_sql"
            state.update(self._generate_sql(state))
            trace = state.get("sql_generation_trace", {})
            emit(
                {
                    "stage": "generate_sql",
                    "message": f"SQL 生成策略：{trace.get('strategy', 'unknown')}",
                    "meta": {"events": trace.get("events", [])},
                }
            )
            for event in trace.get("events", []):
                emit({"stage": "generate_sql_log", "message": str(event)})

            while True:
                current_stage = "execute_sql"
                state.update(self._execute_sql(state))
                attempts = state.get("sql_attempts", [])
                latest = attempts[-1] if attempts else None
                if latest:
                    status_text = "成功" if latest.status == "success" else "失败"
                    detail = f"第 {latest.round} 轮 SQL 执行{status_text}"
                    if latest.error:
                        detail += f"；错误={latest.error}"
                    emit(
                        {
                            "stage": "execute_sql",
                            "message": detail,
                            "meta": {
                                "round": latest.round,
                                "status": latest.status,
                                "error": latest.error,
                                "repair_action": latest.repair_action,
                            },
                        }
                    )

                next_step = self._after_execute(state)
                if next_step == "repair_sql":
                    current_stage = "repair_sql"
                    emit({"stage": "repair_sql", "message": "执行失败，进入 SQL 自动修复..."})
                    state.update(self._repair_sql(state))
                    repaired_attempts = state.get("sql_attempts", [])
                    if repaired_attempts and repaired_attempts[-1].repair_action:
                        emit(
                            {
                                "stage": "repair_sql",
                                "message": f"修复动作：{repaired_attempts[-1].repair_action}",
                            }
                        )
                    continue

                if next_step == "summarize":
                    current_stage = "summarize"
                    emit({"stage": "summarize", "message": "SQL 执行成功，开始生成业务洞察..."})
                    state.update(self._summarize(state))
                    break

                break

            current_stage = "build_response"
            return self._build_response(question, state)
        except AnalysisExecutionError:
            raise
        except Exception as exc:
            raise AnalysisExecutionError(
                f"analysis_pipeline_failed: {exc}",
                debug_payload=self._build_failure_debug_payload(
                    question=question,
                    state=state,
                    stage=current_stage,
                    error=str(exc),
                ),
            ) from exc

    def _build_response(self, question: str, final_state: WorkflowState) -> AnalysisResponse:
        if final_state.get("execution_result") is None:
            error_text = final_state.get("error", "unknown error")
            raise AnalysisExecutionError(
                f"SQL execution failed: {error_text}",
                debug_payload=self._build_failure_debug_payload(
                    question=question,
                    state=final_state,
                    stage="build_response",
                    error=str(error_text),
                ),
            )

        attempts = final_state.get("sql_attempts", [])
        sql_generation_trace = final_state.get("sql_generation_trace", {})
        langsmith_trace = self._build_langsmith_trace()
        reasoning_trace = self._build_reasoning_trace(question, final_state)
        evidence = {
            "selected_tables": final_state.get("selected_tables", []),
            "repair_rounds": len([item for item in attempts if item.status == "failed"]),
            "final_sql": attempts[-1].sql if attempts else final_state.get("current_sql", ""),
            "schema_context": final_state.get("schema_context", ""),
            "semantic_learning": final_state.get("semantic_learning", {}),
            "sql_strategy": sql_generation_trace.get("strategy", "unknown"),
            "langsmith_enabled": langsmith_trace["enabled"],
            "langsmith_project": langsmith_trace["project"],
            "langsmith_run_name": langsmith_trace["run_name"],
        }

        response = AnalysisResponse(
            question=question,
            dataset_id=self.dataset_id,
            intent=final_state["intent"],
            selected_tables=final_state.get("selected_tables", []),
            join_plan=final_state["join_plan"],
            logical_plan=final_state["logical_plan"],
            sql_attempts=attempts,
            sql_generation_trace=sql_generation_trace,
            reasoning_trace=reasoning_trace,
            langsmith_trace=langsmith_trace,
            execution_result=final_state["execution_result"],
            insight=final_state["insight"],
            evidence_chain=evidence,
            guided_next_questions=[],
        )
        response.guided_next_questions = self.database_analyst_agent.guided_next_questions(
            dataset_id=self.dataset_id,
            question=question,
            result=response,
        )
        return response

    def _build_reasoning_trace(self, question: str, state: WorkflowState) -> list[dict[str, str]]:
        intent = state["intent"]
        selected_tables = state.get("selected_tables", [])
        semantic_learning = state.get("semantic_learning", {})
        sql_trace = state.get("sql_generation_trace", {})
        attempts = state.get("sql_attempts", [])

        trace: list[dict[str, str]] = [
            {
                "step": "问题解析",
                "detail": (
                    f"识别目标={intent.question_goal}; 指标={', '.join(intent.metrics) or 'gmv'}; "
                    f"维度={', '.join(intent.dimensions) or '无显式维度'}。"
                ),
                "status": "info",
            },
            {
                "step": "语义选表",
                "detail": f"候选表: {', '.join(selected_tables) or '无'}。",
                "status": "info",
            },
            {
                "step": "SemanticLearningAgent",
                "detail": "; ".join(
                    (
                        [f"intent_mode={semantic_learning.get('intent_trace', {}).get('mode', 'unknown')}"]
                        + list(semantic_learning.get("notes", []) or [])
                    )
                ),
                "status": "info",
            },
            {
                "step": "SQL 生成策略",
                "detail": f"策略: {sql_trace.get('strategy', 'unknown')}，问题: {question}",
                "status": "info",
            },
        ]

        for event in sql_trace.get("events", []):
            trace.append({"step": "SQL 生成日志", "detail": event, "status": "info"})

        for attempt in attempts:
            if attempt.status == "success":
                trace.append(
                    {
                        "step": f"SQL 执行第 {attempt.round} 轮",
                        "detail": "执行成功。",
                        "status": "success",
                    }
                )
            else:
                detail = f"执行失败: {attempt.error or 'unknown error'}。"
                if attempt.repair_action:
                    detail += f" 修复动作: {attempt.repair_action}。"
                trace.append(
                    {
                        "step": f"SQL 执行第 {attempt.round} 轮",
                        "detail": detail,
                        "status": "warning",
                    }
                )

        trace.append(
            {
                "step": "结果洞察",
                "detail": "已根据结果生成结论和后续建议问题。",
                "status": "success",
            }
        )
        return trace

    def _build_failure_debug_payload(
        self,
        question: str,
        state: WorkflowState,
        stage: str,
        error: str,
    ) -> dict[str, Any]:
        attempts = state.get("sql_attempts", [])
        return {
            "question": question,
            "dataset_id": self.dataset_id,
            "stage": stage,
            "error": error,
            "intent": state.get("intent"),
            "selected_tables": state.get("selected_tables", []),
            "sql_attempts": [item.model_dump() if hasattr(item, "model_dump") else item for item in attempts],
            "sql_generation_trace": state.get("sql_generation_trace", {}),
            "reasoning_trace": self._build_reasoning_trace(question, state) if state.get("intent") else [],
            "semantic_learning": state.get("semantic_learning", {}),
        }

    @staticmethod
    def _build_langsmith_trace() -> dict[str, Any]:
        run_name = f"analysis_sql_graph_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}"
        enabled = settings.langsmith_tracing
        project = settings.langsmith_project or None
        trace_url = settings.langsmith_project_url or None

        note = (
            "已启用 LangSmith 追踪，可在平台中按 run_name 检索。"
            if enabled
            else "LangSmith 未启用。配置 LANGSMITH_TRACING=true 和 LANGSMITH_API_KEY 后可查看链路。"
        )
        return {
            "enabled": enabled,
            "project": project,
            "run_name": run_name,
            "trace_url": trace_url,
            "note": note,
        }
