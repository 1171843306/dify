<script setup lang="ts">
import DOMPurify from 'dompurify'
import { marked } from 'marked'
import { computed } from 'vue'

marked.setOptions({ gfm: true, breaks: true })

const props = defineProps<{ text: string }>()

/** 把 Dify 返回的 /files/... 行内代码转成可点击的下载链接。 */
function linkifyDifyFiles(html: string): string {
  return html.replace(/<code>(\/files\/[^<]*)<\/code>/g, (_match, rawUrl: string) => {
    const url = rawUrl.replace(/&amp;/g, '&')
    const path = url.split('?')[0]
    let name = path.split('/').pop() || '下载文件'
    try {
      name = decodeURIComponent(name)
    } catch {
      // 保留原始文件名
    }
    return `<a class="file-link" href="${url}" target="_blank" rel="noopener">${name}</a>`
  })
}

const html = computed(() => {
  const raw = marked.parse(props.text || '', { async: false }) as string
  return DOMPurify.sanitize(linkifyDifyFiles(raw), { ADD_ATTR: ['target'] })
})
</script>

<template>
  <div class="md" v-html="html" />
</template>