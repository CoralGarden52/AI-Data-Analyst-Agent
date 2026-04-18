<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { analyzeQuestionStream, generateReport, getSuggestedQuestions, listDatasets } from './services/api'
import type {
  AnalysisDebugPayload,
  AnalysisResponse,
  AnalyzeErrorEvent,
  ReasoningStep,
  ReportGenerateResponse,
} from './types/analysis'
import ChartPanel from './components/ChartPanel.vue'
import { downloadMarkdownReport } from './utils/reportAgent'

type TurnStatus = 'loading' | 'done' | 'error'
type ReportStatus = 'idle' | 'loading' | 'success' | 'error'

interface AnalysisTurn {
  id: string
  question: string
  createdAt: string
  status: TurnStatus
  reportStatus?: ReportStatus
  reportMessage?: string
  liveThoughts: string[]
  result?: AnalysisResponse
  report?: ReportGenerateResponse
  error?: string
  errorDebug?: AnalysisDebugPayload
}

interface SessionItem {
  id: string
  title: string
  createdAt: string
  updatedAt: string
  turns: AnalysisTurn[]
}

const queryInput = ref('')
const sending = ref(false)
const refreshingSuggestions = ref(false)
const sqlDrawerOpen = ref(true)
const selectedDatasetId = ref('')
const starterSuggestions = ref<string[]>([])
const guidedSuggestions = ref<string[]>([])
const generatingReportTurnId = ref<string | null>(null)

let sessionCounter = 1
let turnCounter = 1

function nowISO() {
  return new Date().toISOString()
}

function createSession(title = '新会话'): SessionItem {
  const currentTime = nowISO()
  const id = `session-${sessionCounter++}`
  return {
    id,
    title,
    createdAt: currentTime,
    updatedAt: currentTime,
    turns: [],
  }
}

const sessions = ref<SessionItem[]>([createSession('默认会话')])
const activeSessionId = ref(sessions.value[0].id)
const selectedTurnId = ref<string | null>(null)
const openedSessionMenuId = ref<string | null>(null)

const activeSession = computed(() => sessions.value.find((item) => item.id === activeSessionId.value) ?? sessions.value[0])
const analysisTurns = computed(() => activeSession.value?.turns ?? [])
const hasAskedQuestion = computed(() => analysisTurns.value.some((item) => item.status === 'done'))

const visibleSuggestions = computed(() => {
  if (hasAskedQuestion.value && guidedSuggestions.value.length) {
    return guidedSuggestions.value
  }
  return starterSuggestions.value
})
const suggestionTitle = computed(() => (hasAskedQuestion.value ? '下一步建议问题' : '你可以这样问'))

const selectedTurn = computed(() => {
  const turns = analysisTurns.value
  if (!turns.length) return null
  if (selectedTurnId.value) {
    const selected = turns.find((item) => item.id === selectedTurnId.value)
    if (selected) return selected
  }
  return turns[turns.length - 1]
})

const selectedResult = computed(() => selectedTurn.value?.result ?? null)
const selectedDebug = computed(() => selectedTurn.value?.errorDebug ?? null)
const selectedReasoning = computed(() => {
  if (selectedResult.value) {
    return getReasoningSteps(selectedResult.value)
  }
  if (selectedDebug.value?.reasoning_trace?.length) {
    return sanitizeReasoningSteps(selectedDebug.value.reasoning_trace)
  }
  return []
})
const selectedTrace = computed(() => selectedResult.value?.sql_generation_trace ?? selectedDebug.value?.sql_generation_trace ?? null)
const selectedAttempts = computed(() => selectedResult.value?.sql_attempts ?? selectedDebug.value?.sql_attempts ?? [])

function formatClock(iso: string) {
  return new Date(iso).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
}

function formatStatus(status: TurnStatus) {
  if (status === 'loading') return '思考中'
  if (status === 'error') return '失败'
  return '完成'
}

function getSessionPreview(session: SessionItem) {
  const latest = session.turns[session.turns.length - 1]
  if (!latest) return '暂无提问'
  return latest.question
}

function getReasoningSteps(result: AnalysisResponse): ReasoningStep[] {
  if (result.reasoning_trace?.length) {
    return sanitizeReasoningSteps(result.reasoning_trace)
  }
  return [
    {
      step: '问题解析',
      detail: `目标: ${result.intent.question_goal}; 指标: ${result.intent.metrics.join('、') || 'gmv'}`,
      status: 'info',
    },
    {
      step: '语义选表',
      detail: `候选表: ${result.selected_tables.join('、') || '无'}`,
      status: 'info',
    },
    {
      step: 'SQL 生成',
      detail: `共尝试 ${result.sql_attempts.length} 轮，最终生成可执行 SQL。`,
      status: 'success',
    },
  ]
}

function sanitizeReasoningSteps(steps: ReasoningStep[]): ReasoningStep[] {
  return (steps || []).filter((item) => {
    const stepText = String(item?.step || '')
    const detailText = String(item?.detail || '')
    const isFixedInsightStep =
      stepText.includes('\u7ed3\u679c\u6d1e\u5bdf') ||
      detailText.includes('\u5df2\u6839\u636e\u7ed3\u679c\u751f\u6210\u7ed3\u8bba\u548c\u540e\u7eed\u5efa\u8bae\u95ee\u9898')
    return !isFixedInsightStep
  })
}

function getDisplayFindings(result: AnalysisResponse): string[] {
  return (result.insight.key_findings || []).filter((item) => !item.startsWith('Top row snapshot:'))
}

function appendLiveThought(turn: AnalysisTurn, stage: string, message: string, meta?: Record<string, unknown>) {
  const stageLabel = stage ? `[${stage}] ` : ''
  let line = `${stageLabel}${message}`.trim()
  const errorText = meta?.error ? String(meta.error) : ''
  if (errorText) {
    line += ` | error=${errorText}`
  }
  if (line) {
    const last = turn.liveThoughts[turn.liveThoughts.length - 1]
    if (last === line) return
    turn.liveThoughts = [...turn.liveThoughts, line]
  }
}

function createNewSession() {
  const created = createSession()
  sessions.value.unshift(created)
  activeSessionId.value = created.id
  selectedTurnId.value = null
  openedSessionMenuId.value = null
  queryInput.value = ''
  guidedSuggestions.value = []
}

function pickSession(id: string) {
  activeSessionId.value = id
  selectedTurnId.value = null
  openedSessionMenuId.value = null
}

function toggleSessionMenu(id: string) {
  openedSessionMenuId.value = openedSessionMenuId.value === id ? null : id
}

function pinSession(id: string) {
  const currentIndex = sessions.value.findIndex((item) => item.id === id)
  if (currentIndex <= 0) {
    openedSessionMenuId.value = null
    return
  }

  const [target] = sessions.value.splice(currentIndex, 1)
  if (target) {
    sessions.value.unshift(target)
    activeSessionId.value = id
  }

  openedSessionMenuId.value = null
}

function deleteSession(id: string) {
  const currentIndex = sessions.value.findIndex((item) => item.id === id)
  if (currentIndex < 0) return

  sessions.value.splice(currentIndex, 1)

  if (!sessions.value.length) {
    const fallback = createSession('默认会话')
    sessions.value.push(fallback)
  }

  if (activeSessionId.value === id) {
    activeSessionId.value = sessions.value[0].id
    selectedTurnId.value = null
  }

  openedSessionMenuId.value = null
}

function handleDocumentClick() {
  openedSessionMenuId.value = null
}

function pickTurn(id: string) {
  selectedTurnId.value = id
}

function handleComposerKeydown(event: KeyboardEvent) {
  if (event.isComposing) {
    return
  }
  if (event.key === 'Enter' && !event.shiftKey) {
    event.preventDefault()
    void submitQuery()
  }
}

function latestAskedQuestion() {
  const turns = analysisTurns.value
  if (!turns.length) return ''
  return turns[turns.length - 1]?.question || ''
}

async function refreshSuggestions() {
  if (!selectedDatasetId.value || refreshingSuggestions.value) {
    return
  }

  refreshingSuggestions.value = true
  try {
    const lastQuestion = hasAskedQuestion.value ? latestAskedQuestion() : ''
    const next = await getSuggestedQuestions(selectedDatasetId.value, lastQuestion)
    if (hasAskedQuestion.value) {
      guidedSuggestions.value = next
    } else {
      starterSuggestions.value = next
    }
  } finally {
    refreshingSuggestions.value = false
  }
}

async function generateTurnReport(turn: AnalysisTurn) {
  if (!turn.result || generatingReportTurnId.value) {
    return
  }
  generatingReportTurnId.value = turn.id
  turn.reportStatus = 'loading'
  turn.reportMessage = '报告生成中...'
  try {
    appendLiveThought(turn, 'report_agent', '报告智能体处理中...')
    const history = activeSession.value?.turns
      .filter((item) => item.status === 'done' && item.result)
      .map((item) => item.result as AnalysisResponse) || []
    const report = await generateReport({
      question: turn.question,
      dataset_id: turn.result.dataset_id,
      analysis_result: turn.result,
      analysis_history: history,
    })
    turn.report = report
    appendLiveThought(
      turn,
      'report_agent',
      `LLM调用结果: llm_used=${report.llm_used}, request_id=${report.llm_request_id || 'n/a'}`
    )
    downloadMarkdownReport(report.answer_markdown, turn.question)
    if (report.warning) {
      appendLiveThought(turn, 'report_agent', `报告已生成（含提示）: ${report.warning}`)
      turn.reportStatus = 'success'
      turn.reportMessage = `报告已生成（含提示）：${report.warning}`
    } else {
      appendLiveThought(turn, 'report_agent', `报告已生成（模型: ${report.llm_model || 'unknown'}）`)
      turn.reportStatus = 'success'
      turn.reportMessage = `报告已生成（模型: ${report.llm_model || 'unknown'}）`
    }
  } catch (error: unknown) {
    appendLiveThought(turn, 'report_agent', `报告生成失败: ${(error as Error)?.message || 'unknown_error'}`)
    turn.reportStatus = 'error'
    turn.reportMessage = `报告生成失败: ${(error as Error)?.message || 'unknown_error'}`
  } finally {
    generatingReportTurnId.value = null
  }
}

async function submitQuery() {
  const question = queryInput.value.trim()
  if (!question || sending.value || !activeSession.value) {
    return
  }

  const currentTime = nowISO()
  const turn: AnalysisTurn = {
    id: `turn-${turnCounter++}`,
    question,
    createdAt: currentTime,
    status: 'loading',
    liveThoughts: [],
  }

  activeSession.value.turns.push(turn)
  activeSession.value.updatedAt = currentTime
  selectedTurnId.value = turn.id
  queryInput.value = ''
  sending.value = true
  const streamState: {
    response: AnalysisResponse | null
    streamError: string
    streamErrorPayload: AnalyzeErrorEvent | null
  } = {
    response: null,
    streamError: '',
    streamErrorPayload: null,
  }

  try {
    await analyzeQuestionStream(
      {
        question,
        session_id: activeSession.value.id,
        dataset_id: selectedDatasetId.value,
      },
      {
        onStart: (data) => {
          const message = String(data.message || '')
          if (message) appendLiveThought(turn, 'started', message)
        },
        onProgress: (data) => {
          const message = String(data.message || '')
          const stage = String(data.stage || 'progress')
          const meta = (data.meta || {}) as Record<string, unknown>
          if (message) appendLiveThought(turn, stage, message, meta)
        },
        onDone: (data) => {
          streamState.response = data
        },
        onError: (data) => {
          streamState.streamErrorPayload = data
          streamState.streamError = String(data.detail || 'analysis_failed')
          const stage = String(data.debug?.stage || 'error')
          appendLiveThought(turn, stage, streamState.streamError)
        },
      }
    )

    if (streamState.streamError) {
      throw new Error(streamState.streamError)
    }
    if (!streamState.response) {
      throw new Error('analysis_failed: stream ended without done event')
    }
    const finalResponse = streamState.response

    turn.result = finalResponse
    turn.status = 'done'

    guidedSuggestions.value =
      finalResponse.guided_next_questions?.length
        ? finalResponse.guided_next_questions
        : await getSuggestedQuestions(selectedDatasetId.value, question)

    if (activeSession.value.title === '新会话' || activeSession.value.title === '默认会话') {
      activeSession.value.title = question.slice(0, 14)
    }
  } catch (error: unknown) {
    const detail = (error as { response?: { data?: { detail?: string } } })?.response?.data?.detail
    turn.status = 'error'
    turn.error = detail || (error as Error)?.message || '分析失败，请查看后端日志。'
    if (streamState.streamErrorPayload?.debug) {
      turn.errorDebug = streamState.streamErrorPayload.debug
    }
  } finally {
    activeSession.value.updatedAt = nowISO()
    sending.value = false
  }
}

onMounted(async () => {
  document.addEventListener('click', handleDocumentClick)

  const payload = await listDatasets()
  selectedDatasetId.value = payload.default_dataset_id
  starterSuggestions.value = await getSuggestedQuestions(payload.default_dataset_id)
})

onBeforeUnmount(() => {
  document.removeEventListener('click', handleDocumentClick)
})
</script>

<template>
  <div class="wren-shell">
    <aside class="sidebar">
      <div class="brand">
        <p class="brand-kicker">智能数据分析工作台</p>
        <h1>AI Data Analyst Agent</h1>
      </div>

      <button class="new-session-btn" @click="createNewSession">+ 新建会话</button>

      <div class="session-list">
        <div
          v-for="session in sessions"
          :key="session.id"
          class="session-item"
          :class="{ active: session.id === activeSessionId }"
          @click="pickSession(session.id)"
          @keydown.enter="pickSession(session.id)"
          @keydown.space.prevent="pickSession(session.id)"
          tabindex="0"
          role="button"
        >
          <div class="session-top">
            <strong>{{ session.title }}</strong>
            <div class="session-top-actions">
              <span>{{ formatClock(session.updatedAt) }}</span>
              <button
                type="button"
                class="session-menu-trigger"
                aria-label="会话菜单"
                @click.stop="toggleSessionMenu(session.id)"
              >
                ⋯
              </button>
            </div>
          </div>
          <p>{{ getSessionPreview(session) }}</p>
          <div v-if="openedSessionMenuId === session.id" class="session-menu" @click.stop>
            <button type="button" @click.stop="pinSession(session.id)">置顶</button>
            <button type="button" class="danger" @click.stop="deleteSession(session.id)">删除</button>
          </div>
        </div>
      </div>
    </aside>

    <main class="workspace">
      <header class="workspace-header">
        <div>
          <h2>分析画布</h2>
        </div>
        <button class="toggle-drawer-btn" @click="sqlDrawerOpen = !sqlDrawerOpen">
          {{ sqlDrawerOpen ? '收起 SQL 抽屉' : '展开 SQL 抽屉' }}
        </button>
      </header>

      <section class="canvas">
        <div v-if="!analysisTurns.length" class="empty-state">
          <h3>开始一次数据分析</h3>
          <p>在下方输入业务问题，系统会自动生成 SQL 并返回分析结果。</p>
        </div>

        <article
          v-for="turn in analysisTurns"
          :key="turn.id"
          class="turn-card"
          :class="{ selected: turn.id === selectedTurn?.id }"
          @click="pickTurn(turn.id)"
        >
          <div class="user-row">
            <span class="role-tag">用户</span>
            <span class="time-tag">{{ formatClock(turn.createdAt) }}</span>
          </div>
          <p class="question">{{ turn.question }}</p>

          <div class="assistant-row">
            <span class="role-tag assistant">模型</span>
            <span class="status" :class="turn.status">{{ formatStatus(turn.status) }}</span>
          </div>

          <div v-if="turn.status === 'loading'" class="thinking-box">
            <p class="thinking-title">正在推理并生成 SQL...</p>
            <ul class="thinking-stream">
              <li v-for="(thought, idx) in turn.liveThoughts" :key="`${turn.id}-thinking-${idx}`">{{ thought }}</li>
            </ul>
          </div>

          <div v-else-if="turn.status === 'error'" class="error-box">
            <p>{{ turn.error }}</p>
            <ul class="thinking-stream" v-if="turn.liveThoughts.length">
              <li v-for="(thought, idx) in turn.liveThoughts" :key="`${turn.id}-error-thinking-${idx}`">{{ thought }}</li>
            </ul>
            <p v-if="turn.errorDebug?.exception_type">异常类型: {{ turn.errorDebug.exception_type }}</p>
            <p v-if="turn.errorDebug?.stage">失败阶段: {{ turn.errorDebug.stage }}</p>
          </div>

          <div v-else-if="turn.result" class="result-box">
            <div class="headline-card">
              <h4>{{ turn.result.insight.headline }}</h4>
              <p>返回 {{ turn.result.execution_result.row_count }} 行数据</p>
            </div>

            <div class="result-actions">
              <button
                class="report-btn"
                :disabled="generatingReportTurnId === turn.id"
                @click.stop="generateTurnReport(turn)"
              >
                {{ generatingReportTurnId === turn.id ? '生成中...' : '生成报告' }}
              </button>
              <p v-if="turn.reportMessage" class="report-inline-status" :class="turn.reportStatus">
                {{ turn.reportMessage }}
              </p>
            </div>

            <div class="reasoning-card">
              <h4>问题解析</h4>
              <div
                v-for="(step, idx) in getReasoningSteps(turn.result)"
                :key="`${turn.id}-${idx}`"
                class="reasoning-step"
                :class="step.status"
              >
                <strong>{{ step.step }}</strong>
                <p>{{ step.detail }}</p>
              </div>
            </div>

            <div class="finding-card">
              <h4>关键结论</h4>
              <ul>
                <li v-for="(item, idx) in getDisplayFindings(turn.result)" :key="`${turn.id}-f-${idx}`">{{ item }}</li>
              </ul>
            </div>

            <ChartPanel
              :result="turn.result"
              :option="turn.report?.echarts_option"
              :title="turn.report?.chart_title"
              :summary="turn.report?.chart_summary"
            />

            <div v-if="turn.report?.answer_markdown" class="report-card">
              <h4>报告摘要（Markdown）</h4>
              <p v-if="turn.report.warning" class="report-warning">
                warning: {{ turn.report.warning }}
              </p>
              <p v-if="turn.report.error_detail" class="report-warning">
                error_detail: {{ turn.report.error_detail }}
              </p>
              <p v-if="turn.report.llm_request_id" class="report-meta">
                llm_request_id: {{ turn.report.llm_request_id }}
              </p>
              <p v-if="turn.report.langsmith_trace?.run_name" class="report-meta">
                langsmith_run: {{ turn.report.langsmith_trace?.run_name }}
              </p>
              <pre>{{ turn.report.answer_markdown }}</pre>
              <details v-if="turn.report.debug_logs?.length" class="report-debug">
                <summary>报告生成调试日志</summary>
                <ul>
                  <li v-for="(line, idx) in turn.report.debug_logs" :key="`${turn.id}-rdbg-${idx}`">
                    {{ line }}
                  </li>
                </ul>
              </details>
            </div>

            <div class="table-card">
              <h4>SQL 查询结果</h4>
              <div class="table-wrap" v-if="turn.result.execution_result.columns.length">
                <table>
                  <thead>
                    <tr>
                      <th v-for="col in turn.result.execution_result.columns" :key="`${turn.id}-${col}`">{{ col }}</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="(row, rowIndex) in turn.result.execution_result.rows" :key="`${turn.id}-r-${rowIndex}`">
                      <td
                        v-for="col in turn.result.execution_result.columns"
                        :key="`${turn.id}-${rowIndex}-${col}`"
                      >
                        {{ row[col] }}
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        </article>
      </section>

      <footer class="composer">
        <div class="suggestion-area" v-if="visibleSuggestions.length">
          <div class="suggestion-head">
            <p>{{ suggestionTitle }}</p>
            <button
              type="button"
              class="refresh-suggestions-btn"
              :disabled="refreshingSuggestions"
              @click="refreshSuggestions"
            >
              <span :class="{ spinning: refreshingSuggestions }">↻</span>
              换一换
            </button>
          </div>
          <div class="quick-actions">
            <button v-for="item in visibleSuggestions" :key="item" @click="queryInput = item">
              {{ item }}
            </button>
          </div>
        </div>

                <textarea
          v-model="queryInput"
          rows="2"
          @keydown="handleComposerKeydown"
        />
        <button class="send-btn" :disabled="sending" @click="submitQuery">
          {{ sending ? '分析中...' : '发送' }}
        </button>
      </footer>
    </main>

    <aside class="sql-drawer" :class="{ open: sqlDrawerOpen }">
      <div class="drawer-head">
        <h3>SQL 抽屉</h3>
      </div>

      <div v-if="selectedTurn && (selectedResult || selectedDebug)" class="drawer-content">
        <section class="drawer-card">
          <h4>SQL 生成过程</h4>
          <p>策略: {{ selectedTrace?.strategy || 'unknown' }}</p>
          <ul>
            <li
              v-for="(event, idx) in selectedTrace?.events || []"
              :key="`${selectedTurn.id}-evt-${idx}`"
            >
              {{ event }}
            </li>
          </ul>
          <details>
            <summary>查看生成提示词片段</summary>
            <pre>{{ selectedTrace?.scoped_prompt }}</pre>
          </details>
        </section>

        <section class="drawer-card">
          <h4>错误自修复详细日志</h4>
          <article
            v-for="attempt in selectedAttempts"
            :key="`${selectedTurn.id}-sql-${attempt.round}`"
            class="attempt-card"
          >
            <header>
              <strong>第 {{ attempt.round }} 轮</strong>
              <span :class="attempt.status">{{ attempt.status }}</span>
            </header>
            <pre>{{ attempt.sql }}</pre>
            <p v-if="attempt.error" class="error-text">错误: {{ attempt.error }}</p>
            <p v-if="attempt.repair_action" class="repair-text">修复动作: {{ attempt.repair_action }}</p>
          </article>
        </section>

        <section class="drawer-card">
          <h4>当前选中问题推理链</h4>
          <div
            v-for="(step, idx) in selectedReasoning"
            :key="`${selectedTurn.id}-reason-${idx}`"
            class="reasoning-step"
            :class="step.status"
          >
            <strong>{{ step.step }}</strong>
            <p>{{ step.detail }}</p>
          </div>
          <pre v-if="selectedDebug?.traceback_tail?.length">{{ selectedDebug.traceback_tail.join('\n') }}</pre>
        </section>
      </div>

      <div v-else class="drawer-empty">选择一条会话记录后，在这里查看 SQL 细节。</div>
    </aside>
  </div>
</template>











