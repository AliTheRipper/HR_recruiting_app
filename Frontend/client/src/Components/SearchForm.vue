<script setup>
import { reactive, computed } from 'vue'

const props = defineProps({
  loading: { type: Boolean, default: false },
  usage: { type: Object, default: () => ({ remaining: 0 }) }
})
const emit = defineEmits(['submit'])

const form = reactive({
  job_title: '',
  skills: '', // comma-separated
  experience: '',
  location: '',
  num_results: 10
})

const ready = computed(() => form.job_title && form.location)

function submitForm(e) {
  e.preventDefault()
  emit('submit', {
    job_title: form.job_title,
    skills: form.skills,
    experience: form.experience,
    location: form.location,
    num_results: form.num_results
  })
}
</script>

<template>
  <form class="card" @submit="submitForm">
    <div class="header">
      <h1>Recruiter LinkedIn Finder</h1>
      <span class="small">Powered by SerpAPI + Vue 3</span>
    </div>

    <div class="row" style="margin-bottom:12px;">
      <div style="grid-column: span 6;">
        <label class="small">Job Title</label>
        <input v-model="form.job_title" class="input" placeholder="e.g., Data Scientist" />
      </div>
      <div style="grid-column: span 6;">
        <label class="small">Location</label>
        <input v-model="form.location" class="input" placeholder="e.g., Paris, France" />
      </div>
      <div style="grid-column: span 12;">
        <label class="small">Required Skills (comma-separated)</label>
        <input v-model="form.skills" class="input" placeholder="Python, TensorFlow, NLP" />
      </div>
      <div style="grid-column: span 8;">
        <label class="small">Experience (optional)</label>
        <input v-model="form.experience" class="input" placeholder="3+ years, Senior, Lead" />
      </div>
      <div style="grid-column: span 4;">
        <label class="small">Results</label>
        <input v-model.number="form.num_results" type="number" min="10" max="20" class="input" />
      </div>
    </div>

    <div style="display:flex; gap:12px;">
      <button class="button primary"
              :disabled="!ready || props.loading || props.usage.remaining === 0"
              type="submit">
        {{ props.loading ? 'Searching…'
                         : props.usage.remaining === 0 ? 'Quota Reached'
                         : 'Search Profiles' }}
      </button>
      <span class="small">Tip: use quotes for exact terms.</span>
    </div>
  </form>
</template>
