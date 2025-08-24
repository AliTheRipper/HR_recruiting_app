<script setup>
import { ref, onMounted } from 'vue'
import api from './api'
import SearchForm from './components/SearchForm.vue'
import ResultsTable from './components/ResultsTable.vue'

const results = ref([])
const loading = ref(false)
const lastQuery = ref('')
const error = ref('')
const usage = ref({ used: 0, limit: 0, remaining: 0 })

async function refreshUsage() {
  try {
    const { data } = await api.get('/api/usage')
    usage.value = data
  } catch {}
}

async function handleSubmit(payload) {
  loading.value = true
  error.value = ''
  results.value = []
  try {
    const { data } = await api.post('/api/search', payload)
    lastQuery.value = data.query
    results.value = data.results || []
  } catch (e) {
    error.value = e?.response?.data?.error || e.message || 'Request failed'
  } finally {
    loading.value = false
    await refreshUsage()
  }
}

onMounted(refreshUsage)
</script>

<template>
  <div class="container">
    <div class="card" style="margin-top:12px;">
      <h2>API Usage</h2>
      <p>{{ usage.used }} / {{ usage.limit }} used ({{ usage.remaining }} left)</p>
      <progress :value="usage.used" :max="usage.limit"></progress>
    </div>

    <SearchForm :loading="loading" :usage="usage" @submit="handleSubmit" />

    <div v-if="lastQuery" class="small" style="margin-top:8px;">
      Query used: <span class="kbd">{{ lastQuery }}</span>
    </div>

    <div v-if="error" class="card" style="margin-top:12px; border-color:#6b2b2b; color:#ffb4b4;">
      <strong>Error:</strong> {{ error }}
    </div>

    <div class="table-wrap">
      <ResultsTable :results="results" :loading="loading" />
    </div>

    <div class="footer">
      <p>Tip: add exact phrases in quotes, e.g. <span class="kbd">"MLOps"</span>, <span class="kbd">"AWS SageMaker"</span>.</p>
    </div>
  </div>
</template>
