<script setup lang="ts">
import DOMPurify from 'dompurify'
import { marked } from 'marked'
import { computed } from 'vue'

marked.setOptions({ gfm: true, breaks: true })

const props = defineProps<{ text: string }>()

const html = computed(() => {
  const raw = marked.parse(props.text || '', { async: false }) as string
  return DOMPurify.sanitize(raw)
})
</script>

<template>
  <div class="md" v-html="html" />
</template>