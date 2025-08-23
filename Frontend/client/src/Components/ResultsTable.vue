<script setup>
import { ref, computed } from 'vue'

const props = defineProps({
  results: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false }
})

const sortKey = ref('score')
const sortDir = ref('desc')

function setSort(key) {
  if (sortKey.value === key) {
    sortDir.value = sortDir.value === 'asc' ? 'desc' : 'asc'
  } else {
    sortKey.value = key
    sortDir.value = 'desc'
  }
}

const sorted = computed(() => {
  const arr = [...props.results]
  arr.sort((a, b) => {
    let vA = a[sortKey.value]
    let vB = b[sortKey.value]
    if (typeof vA === 'string') vA = vA.toLowerCase()
    if (typeof vB === 'string') vB = vB.toLowerCase()
    if (vA < vB) return sortDir.value === 'asc' ? -1 : 1
    if (vA > vB) return sortDir.value === 'asc' ? 1 : -1
    return 0
  })
  return arr
})
</script>

<template>
  <div class="card" style="margin-top:16px;">
    <div class="header">
      <h1>Results</h1>
      <span class="small" v-if="!loading">{{ sorted.length }} matching profiles</span>
      <span class="small" v-else>Loading…</span>
    </div>

    <table class="table">
      <thead>
        <tr>
          <th style="width:64px; cursor:pointer;" @click="setSort('score')">Score</th>
          <th style="cursor:pointer;" @click="setSort('title')">Page Title</th>
          <th>Snippet</th>
          <th>Profile Link</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="(r, i) in sorted" :key="r.link + i">
          <td class="score">{{ r.score }}%</td>
          <td>{{ r.title }}</td>
          <td>
            <div style="margin-bottom:6px;">{{ r.snippet }}</div>
            <div>
              <span class="tag" v-for="k in r.matched_keywords" :key="k">{{ k }}</span>
            </div>
          </td>
          <td>
            <a class="link" :href="r.link" target="_blank" rel="noopener">Open profile ↗</a>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>