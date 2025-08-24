<script setup>
import { computed } from 'vue'

const props = defineProps({
  results: { type: Array, default: () => [] }
})

// Fallback: infer source from URL if backend didn't add `source`
function getSource(item) {
  const s = (item.source || '').toLowerCase()
  if (s) return s
  const url = (item.link || '').toLowerCase()
  if (url.includes('linkedin.com/in')) return 'linkedin'
  if (url.endsWith('.pdf') || url.endsWith('.doc') || url.endsWith('.docx')) return 'pdf'
  if (url.includes('github.com/')) return 'github'
  if (url.includes('stackoverflow.com/users/')) return 'stackoverflow'
  return 'web'
}

function sourceLabel(src) {
  switch (src) {
    case 'linkedin': return 'LinkedIn'
    case 'pdf': return 'PDF Resume'
    case 'github': return 'GitHub'
    case 'stackoverflow': return 'Stack Overflow'
    default: return 'Web'
  }
}

function sourceIcon(src) {
  // simple emoji icons; swap for SVGs if you like
  switch (src) {
    case 'linkedin': return '🔗'
    case 'pdf': return '📄'
    case 'github': return '🐙'
    case 'stackoverflow': return '🧱'
    default: return '🌐'
  }
}
</script>

<template>
  <div class="card">
    <h3 class="card-title">Results <span class="muted">{{ results.length }} matching profiles</span></h3>

    <div class="table-wrap">
      <table class="results">
        <thead>
          <tr>
            <th>Score</th>
            <th>Page Title</th>
            <th>Snippet</th>
            <th>Source</th>
            <th class="right">Profile Link</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(r, i) in results" :key="i">
            <td class="score">{{ r.score }}%</td>
            <td class="title">{{ r.title }}</td>
            <td class="snippet">{{ r.snippet }}</td>

            <!-- New: Source pill -->
            <td class="source">
              <span :class="['badge', `badge--${getSource(r)}`]">
                <span class="icn">{{ sourceIcon(getSource(r)) }}</span>
                {{ sourceLabel(getSource(r)) }}
              </span>
            </td>

            <td class="right link">
              <a :href="r.link" target="_blank" rel="noopener">Open<br />profile ↗</a>
            </td>
          </tr>
          <tr v-if="!results.length">
            <td colspan="5" class="muted">No results yet. Try adjusting your query.</td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<style scoped>
.table-wrap { overflow-x: auto; }
.results { width: 100%; border-collapse: collapse; }
.results th, .results td { padding: .75rem 1rem; border-bottom: 1px solid var(--border); vertical-align: top; }
.results th { text-align: left; font-weight: 600; color: var(--muted); }
.right { text-align: right; }
.score { font-weight: 700; white-space: nowrap; }
.title { min-width: 220px; }
.snippet { color: var(--muted); max-width: 560px; }
.link a { text-decoration: none; }
.source .badge { display: inline-flex; gap:.4rem; align-items:center; font-size:.85rem; padding:.25rem .55rem; border-radius:999px; border:1px solid transparent; }
.badge--linkedin { background:#0a66c21a; color:#62a8ff; border-color:#0a66c233; }
.badge--pdf { background:#b71c1c1a; color:#ff8a80; border-color:#b71c1c33; }
.badge--github { background:#161b221a; color:#aab2bf; border-color:#161b2233; }
.badge--stackoverflow { background:#ff98001a; color:#ffb74d; border-color:#ff980033; }
.badge--web { background:#2e7d321a; color:#a5d6a7; border-color:#2e7d3233; }
.icn { line-height: 1; }
.muted { color: var(--muted); }
</style>
