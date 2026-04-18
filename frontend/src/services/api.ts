import axios from 'axios'
import type {
  AnalysisRequest,
  AnalysisResponse,
  AnalyzeErrorEvent,
  DatasetListResponse,
  ReportGenerateRequest,
  ReportGenerateResponse,
} from '../types/analysis'

const api = axios.create({
  baseURL: '/api',
  timeout: 60000,
})

export async function analyzeQuestion(payload: AnalysisRequest): Promise<AnalysisResponse> {
  const { data } = await api.post<AnalysisResponse>('/analyze', payload)
  return data
}

export interface AnalyzeStreamHandlers {
  onStart?: (data: Record<string, unknown>) => void
  onProgress?: (data: Record<string, unknown>) => void
  onDone: (data: AnalysisResponse) => void
  onError?: (data: AnalyzeErrorEvent) => void
}

export async function analyzeQuestionStream(payload: AnalysisRequest, handlers: AnalyzeStreamHandlers): Promise<void> {
  const response = await fetch('/api/analyze', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Accept: 'text/event-stream',
    },
    body: JSON.stringify(payload),
  })

  if (!response.ok || !response.body) {
    throw new Error(`stream_failed: ${response.status}`)
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder('utf-8')
  let buffer = ''

  const dispatchEvent = (rawEvent: string) => {
    const lines = rawEvent.split('\n')
    let eventName = 'message'
    const dataLines: string[] = []

    for (const line of lines) {
      if (line.startsWith('event:')) {
        eventName = line.slice(6).trim()
      }
      if (line.startsWith('data:')) {
        dataLines.push(line.slice(5).trim())
      }
    }

    if (!dataLines.length) return

    let parsed: Record<string, unknown> = {}
    try {
      parsed = JSON.parse(dataLines.join('\n'))
    } catch {
      parsed = { raw: dataLines.join('\n') }
    }

    if (eventName === 'started') {
      handlers.onStart?.(parsed)
      return
    }
    if (eventName === 'progress') {
      handlers.onProgress?.(parsed)
      return
    }
    if (eventName === 'done') {
      handlers.onDone(parsed as AnalysisResponse)
      return
    }
    if (eventName === 'error') {
      handlers.onError?.(parsed as AnalyzeErrorEvent)
    }
  }

  while (true) {
    const { done, value } = await reader.read()
    if (done) break

    buffer += decoder.decode(value, { stream: true })

    let boundary = buffer.indexOf('\n\n')
    while (boundary !== -1) {
      const rawEvent = buffer.slice(0, boundary).trim()
      buffer = buffer.slice(boundary + 2)
      if (rawEvent) {
        dispatchEvent(rawEvent)
      }
      boundary = buffer.indexOf('\n\n')
    }
  }
}

export async function listDatasets(): Promise<DatasetListResponse> {
  const { data } = await api.get<DatasetListResponse>('/datasets')
  return data
}

export async function getSuggestedQuestions(datasetId: string, lastQuestion = ''): Promise<string[]> {
  const { data } = await api.get<{ questions: string[] }>('/suggested-questions', {
    params: {
      dataset_id: datasetId,
      last_question: lastQuestion,
    },
  })
  return data.questions || []
}

export async function generateReport(payload: ReportGenerateRequest): Promise<ReportGenerateResponse> {
  const { data } = await api.post<ReportGenerateResponse>('/report/generate', payload)
  return data
}
