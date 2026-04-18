<script setup lang="ts">
import { computed, ref } from 'vue'
import type { AnalysisResponse } from '../types/analysis'

const props = defineProps<{ result: AnalysisResponse }>()
const expanded = ref(false)

const finalSql = computed(() => String(props.result.evidence_chain.final_sql ?? ''))
const schemaContext = computed(() => String(props.result.evidence_chain.schema_context ?? ''))
</script>

<template>
  <section class="panel">
    <div class="panel-head">
      <h3>Evidence Chain</h3>
      <button class="btn-light" @click="expanded = !expanded">
        {{ expanded ? 'Collapse' : 'Expand' }}
      </button>
    </div>

    <div class="block">
      <h4>Final SQL</h4>
      <pre>{{ finalSql }}</pre>
    </div>

    <div class="block" v-if="expanded">
      <h4>Semantic Context</h4>
      <pre>{{ schemaContext }}</pre>
    </div>
  </section>
</template>
