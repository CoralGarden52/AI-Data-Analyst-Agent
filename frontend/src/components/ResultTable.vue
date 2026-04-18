<script setup lang="ts">
import { computed } from 'vue'
import type { AnalysisResponse } from '../types/analysis'

const props = defineProps<{ result: AnalysisResponse }>()

const columns = computed(() => props.result.execution_result.columns)
const rows = computed(() => props.result.execution_result.rows)
</script>

<template>
  <section class="panel">
    <div class="panel-head">
      <h3>Result Table</h3>
      <span class="muted">{{ result.execution_result.row_count }} rows</span>
    </div>

    <div class="table-wrap" v-if="columns.length">
      <table>
        <thead>
          <tr>
            <th v-for="col in columns" :key="col">{{ col }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(row, idx) in rows" :key="idx">
            <td v-for="col in columns" :key="col">{{ row[col] }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <p v-else class="muted">No data.</p>
  </section>
</template>
