<script setup lang="ts">
import type { AnalysisResponse } from '../types/analysis'

defineProps<{ result: AnalysisResponse }>()
</script>

<template>
  <section class="panel">
    <div class="panel-head">
      <h3>SQL Attempts</h3>
    </div>

    <div class="attempts">
      <article v-for="attempt in result.sql_attempts" :key="attempt.round" class="attempt">
        <header>
          <span>Round {{ attempt.round }}</span>
          <strong :class="attempt.status === 'success' ? 'ok' : 'bad'">{{ attempt.status }}</strong>
        </header>
        <pre>{{ attempt.sql }}</pre>
        <p v-if="attempt.error" class="error">{{ attempt.error }}</p>
        <p v-if="attempt.repair_action" class="repair">repair: {{ attempt.repair_action }}</p>
      </article>
    </div>
  </section>
</template>
