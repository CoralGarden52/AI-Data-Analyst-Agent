<script setup lang="ts">
import * as echarts from 'echarts'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { AnalysisResponse } from '../types/analysis'

const props = defineProps<{
  result: AnalysisResponse
  option?: Record<string, unknown> | null
  title?: string
  summary?: string
}>()

const chartRef = ref<HTMLDivElement | null>(null)
let chart: echarts.ECharts | null = null

function fallbackOption(result: AnalysisResponse): Record<string, unknown> {
  const columns = result.execution_result.columns
  const rows = result.execution_result.rows
  if (!columns.length || !rows.length) {
    return {
      title: { text: 'No Data', left: 'center', top: 'middle' },
    }
  }

  const xKey = columns[0]
  const yKey = columns[1] || columns[0]
  return {
    tooltip: { trigger: 'axis' },
    xAxis: { type: 'category', data: rows.map((row) => String(row[xKey])) },
    yAxis: { type: 'value' },
    series: [
      {
        type: 'bar',
        data: rows.map((row) => Number(row[yKey] || 0)),
      },
    ],
  }
}

const finalTitle = computed(() => props.title || '自动图表')
const finalSummary = computed(() => props.summary || '默认图表预览（可点击“生成报告”获得 LLM 图表方案）。')
const finalOption = computed(() => {
  if (props.option && typeof props.option === 'object') {
    return props.option
  }
  return fallbackOption(props.result)
})

function renderChart() {
  if (!chartRef.value) return
  if (!chart) chart = echarts.init(chartRef.value)
  chart.setOption(finalOption.value, true)
}

onMounted(() => {
  renderChart()
  window.addEventListener('resize', renderChart)
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', renderChart)
  chart?.dispose()
  chart = null
})

watch(() => props.option, renderChart, { deep: true })
watch(() => props.result, renderChart, { deep: true })
</script>

<template>
  <section class="panel">
    <div class="panel-head">
      <h3>{{ finalTitle }}</h3>
      <span class="muted">ECharts</span>
    </div>
    <p class="panel-summary">{{ finalSummary }}</p>
    <div ref="chartRef" class="chart"></div>
  </section>
</template>
