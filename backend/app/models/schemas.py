from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class AnalysisRequest(BaseModel):
    question: str = Field(..., description="Natural language analytics question")
    session_id: str | None = Field(default=None, description="Conversation session id")
    dataset_id: str | None = Field(default=None, description="Target dataset id")


class IntentSpec(BaseModel):
    analysis_type: str
    metrics: list[str] = Field(default_factory=list)
    dimensions: list[str] = Field(default_factory=list)
    filters: list[dict[str, Any]] = Field(default_factory=list)
    time_range: dict[str, str] = Field(default_factory=dict)
    question_goal: str = "describe"


class JoinStep(BaseModel):
    table: str
    on: str
    join_type: str = "left"


class JoinPlan(BaseModel):
    base_table: str
    joins: list[JoinStep] = Field(default_factory=list)
    grain_check: str = "unknown"


class LogicalPlan(BaseModel):
    base_table: str
    metrics: list[dict[str, str]] = Field(default_factory=list)
    group_by: list[str] = Field(default_factory=list)
    filters: list[str] = Field(default_factory=list)
    time_field: str = "time_field"
    compare_mode: Literal["previous_period", "none"] = "previous_period"
    order_by: str = "metric_delta asc"
    limit: int = 20


class SQLAttempt(BaseModel):
    round: int
    sql: str
    status: Literal["success", "failed"]
    error: str | None = None
    repair_action: str | None = None


class ExecutionResult(BaseModel):
    columns: list[str] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    row_count: int = 0


class InsightSummary(BaseModel):
    headline: str
    key_findings: list[str] = Field(default_factory=list)
    chart_suggestions: list[str] = Field(default_factory=list)
    next_questions: list[str] = Field(default_factory=list)


class ReasoningStep(BaseModel):
    step: str
    detail: str
    status: Literal["info", "success", "warning", "error"] = "info"


class SQLGenerationTrace(BaseModel):
    strategy: str = "unknown"
    scoped_prompt: str = ""
    draft_sql: str | None = None
    final_sql: str | None = None
    events: list[str] = Field(default_factory=list)


class LangSmithTrace(BaseModel):
    enabled: bool = False
    project: str | None = None
    run_name: str | None = None
    trace_url: str | None = None
    note: str | None = None


class AnalysisResponse(BaseModel):
    question: str
    dataset_id: str
    intent: IntentSpec
    selected_tables: list[str] = Field(default_factory=list)
    join_plan: JoinPlan
    logical_plan: LogicalPlan
    sql_attempts: list[SQLAttempt] = Field(default_factory=list)
    sql_generation_trace: SQLGenerationTrace | None = None
    reasoning_trace: list[ReasoningStep] = Field(default_factory=list)
    langsmith_trace: LangSmithTrace | None = None
    execution_result: ExecutionResult
    insight: InsightSummary
    evidence_chain: dict[str, Any] = Field(default_factory=dict)
    guided_next_questions: list[str] = Field(default_factory=list)


class DatasetInfo(BaseModel):
    id: str
    name: str
    description: str
    starter_questions: list[str] = Field(default_factory=list)


class DatasetListResponse(BaseModel):
    datasets: list[DatasetInfo] = Field(default_factory=list)
    default_dataset_id: str


class SemanticDraftRequest(BaseModel):
    dataset_id: str = Field(..., description="Target dataset id")
    tables: list[str] = Field(default_factory=list, description="Optional table scope")
    max_tables: int = Field(default=50, ge=1, le=200)


class SemanticDraftResponse(BaseModel):
    dataset_id: str
    draft_source: str
    review_file: str
    table_count: int
    column_count: int
    business_term_count: int


class SemanticPublishRequest(BaseModel):
    dataset_id: str = Field(..., description="Target dataset id")
    review_file: str = Field(..., description="Path of review JSON file")


class SemanticPublishResponse(BaseModel):
    dataset_id: str
    semantic_path: str
    backup_path: str
    applied_table_descriptions: int
    applied_column_enrichments: int
    applied_business_terms: int


class ReportGenerateRequest(BaseModel):
    question: str = Field(..., description="Original user question")
    dataset_id: str = Field(..., description="Target dataset id")
    analysis_result: AnalysisResponse = Field(..., description="Result returned by /analyze")
    analysis_history: list[AnalysisResponse] = Field(
        default_factory=list,
        description="All available analysis outputs in current session",
    )


class ReportGenerateResponse(BaseModel):
    chart_type: str = Field(default="bar")
    chart_title: str = Field(default="业务图表")
    chart_summary: str = Field(default="")
    echarts_option: dict[str, Any] = Field(default_factory=dict)
    answer_markdown: str = Field(default="")
    llm_used: bool = Field(default=False)
    llm_model: str | None = None
    llm_request_id: str | None = None
    warning: str | None = None
    error_detail: str | None = None
    debug_logs: list[str] = Field(default_factory=list)
    langsmith_trace: LangSmithTrace | None = None
