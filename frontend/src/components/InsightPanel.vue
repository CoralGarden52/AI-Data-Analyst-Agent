<script setup lang="ts">
import { computed } from 'vue'
import type { AnalysisResponse } from '../types/analysis'

const props = defineProps<{ result: AnalysisResponse }>()

const items = computed(() => [
  { label: 'Analysis Type', value: props.result.intent.analysis_type },
  { label: 'Metrics', value: props.result.intent.metrics.join(', ') || '-' },
  { label: 'Dimensions', value: props.result.intent.dimensions.join(', ') || '-' },
  { label: 'Time Range', value: `${props.result.intent.time_range.start} ~ ${props.result.intent.time_range.end}` },
  { label: 'Selected Tables', value: props.result.selected_tables.join(', ') || '-' },
  { label: 'Repair Rounds', value: String(props.result.evidence_chain.repair_rounds ?? 0) },
])
</script>

<template>
  <section class="panel">
    <div class="panel-head">
      <h3>Analysis Summary</h3>
    </div>
    <p class="headline">{{ result.insight.headline }}</p>

    <div class="grid-two">
      <div v-for="item in items" :key="item.label" class="kv">
        <span>{{ item.label }}</span>
        <strong>{{ item.value }}</strong>
      </div>
    </div>

    <div class="block">
      <h4>Key Findings</h4>
      <ul>
        <li v-for="(finding, idx) in result.insight.key_findings" :key="idx">{{ finding }}</li>
      </ul>
    </div>

    <div class="block">
      <h4>Next Questions</h4>
      <ul>
        <li v-for="(question, idx) in result.insight.next_questions" :key="idx">{{ question }}</li>
      </ul>
    </div>
  </section>
</template>
