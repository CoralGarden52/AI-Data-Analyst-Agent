export interface AnalysisRequest {
  question: string
  session_id?: string | null
  dataset_id?: string | null
}

export interface IntentSpec {
  analysis_type: string
  metrics: string[]
  dimensions: string[]
  filters: Record<string, unknown>[]
  time_range: Record<string, string>
  question_goal: string
}

export interface JoinStep {
  table: string
  on: string
  join_type: string
}

export interface JoinPlan {
  base_table: string
  joins: JoinStep[]
  grain_check: string
}

export interface LogicalPlan {
  base_table: string
  metrics: Array<{ name: string; expr: string }>
  group_by: string[]
  filters: string[]
  time_field: string
  compare_mode: string
  order_by: string
  limit: number
}

export interface SQLAttempt {
  round: number
  sql: string
  status: 'success' | 'failed'
  error?: string | null
  repair_action?: string | null
}

export interface ReasoningStep {
  step: string
  detail: string
  status: 'info' | 'success' | 'warning' | 'error'
}

export interface SQLGenerationTrace {
  strategy: string
  scoped_prompt: string
  draft_sql?: string | null
  final_sql?: string | null
  events: string[]
}

export interface LangSmithTrace {
  enabled: boolean
  project?: string | null
  run_name?: string | null
  trace_url?: string | null
  note?: string | null
}

export interface ExecutionResult {
  columns: string[]
  rows: Array<Record<string, unknown>>
  row_count: number
}

export interface InsightSummary {
  headline: string
  key_findings: string[]
  chart_suggestions: string[]
  next_questions: string[]
}

export interface AnalysisResponse {
  question: string
  dataset_id: string
  intent: IntentSpec
  selected_tables: string[]
  join_plan: JoinPlan
  logical_plan: LogicalPlan
  sql_attempts: SQLAttempt[]
  sql_generation_trace?: SQLGenerationTrace | null
  reasoning_trace?: ReasoningStep[]
  langsmith_trace?: LangSmithTrace | null
  execution_result: ExecutionResult
  insight: InsightSummary
  evidence_chain: Record<string, unknown>
  guided_next_questions: string[]
}

export interface AnalysisDebugPayload {
  question?: string
  dataset_id?: string
  stage?: string
  error?: string
  intent?: IntentSpec | null
  selected_tables?: string[]
  sql_attempts?: SQLAttempt[]
  sql_generation_trace?: SQLGenerationTrace | null
  reasoning_trace?: ReasoningStep[]
  semantic_learning?: Record<string, unknown>
  exception_type?: string
  traceback_tail?: string[]
}

export interface AnalyzeErrorEvent {
  detail?: string
  error_type?: string
  debug?: AnalysisDebugPayload
}

export interface DatasetInfo {
  id: string
  name: string
  description: string
  starter_questions: string[]
}

export interface DatasetListResponse {
  datasets: DatasetInfo[]
  default_dataset_id: string
}

export interface ReportGenerateRequest {
  question: string
  dataset_id: string
  analysis_result: AnalysisResponse
  analysis_history?: AnalysisResponse[]
}

export interface ReportGenerateResponse {
  chart_type: string
  chart_title: string
  chart_summary: string
  echarts_option: Record<string, unknown>
  answer_markdown: string
  llm_used: boolean
  llm_model?: string | null
  llm_request_id?: string | null
  warning?: string | null
  error_detail?: string | null
  debug_logs?: string[]
  langsmith_trace?: LangSmithTrace | null
}
