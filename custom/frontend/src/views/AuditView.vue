<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { api, ApiError } from '../api'
import type { AuditRow, Me } from '../types'
import MarkdownBlock from '../components/MarkdownBlock.vue'

const props = defineProps<{ me: Me }>()
const emit = defineEmits<{ unauthorized: [] }>()

const PAGE_SIZE = 100
const rows = ref<AuditRow[]>([])
const total = ref(0)
const offset = ref(0)
const loading = ref(false)
const error = ref('')
const userFilter = ref('')
const expandedId = ref<number | null>(null)

const isAdmin = computed(() => props.me.role === 'admin')
const canPrev = computed(() => offset.value > 0)
const canNext = computed(() => offset.value + PAGE_SIZE < total.value)

async function load(reset = false) {
  if (reset) offset.value = 0
  expandedId.value = null
  loading.value = true
  error.value = ''
  try {
    const data = await api.audit({
      limit: PAGE_SIZE,
      offset: offset.value,
      username: isAdmin.value ? userFilter.value.trim() || undefined : undefined,
    })
    rows.value = data.rows
    total.value = data.total
  } catch (cause) {
    if (cause instanceof ApiError && cause.status === 401) {
      emit('unauthorized')
    } else {
      error.value = cause instanceof Error ? cause.message : '加载失败'
    }
  } finally {
    loading.value = false
  }
}

function prevPage() {
  if (!canPrev.value) return
  offset.value = Math.max(0, offset.value - PAGE_SIZE)
  void load()
}

function nextPage() {
  if (!canNext.value) return
  offset.value += PAGE_SIZE
  void load()
}

function formatTime(ts: string) {
  const date = new Date(ts)
  return Number.isNaN(date.getTime()) ? ts : date.toLocaleString('zh-CN', { hour12: false })
}

function previewAnswer(answer: string) {
  const flat = answer.trim()
  return flat.length > 160 ? `${flat.slice(0, 160)}…` : flat
}

function toggleExpand(id: number) {
  expandedId.value = expandedId.value === id ? null : id
}

onMounted(() => load(true))
</script>

<template>
  <div class="audit-view">
    <div class="audit-toolbar">
      <template v-if="isAdmin">
        <input v-model="userFilter" placeholder="按用户名筛选（留空看全部）" @keydown.enter="load(true)">
        <button @click="load(true)">查询</button>
      </template>
      <button :disabled="loading" @click="load()">{{ loading ? '加载中…' : '刷新' }}</button>
      <span class="count">共 {{ total }} 条</span>
      <span class="spacer" />
      <button :disabled="!canPrev" @click="prevPage">上一页</button>
      <button :disabled="!canNext" @click="nextPage">下一页</button>
    </div>

    <p v-if="error" class="error-text">{{ error }}</p>

    <div class="audit-table-wrap">
      <div v-if="!rows.length" class="empty">暂无记录</div>
      <table v-else class="audit-table">
        <thead>
          <tr>
            <th>时间</th>
            <th>用户</th>
            <th>Agent</th>
            <th>提问</th>
            <th>回答</th>
            <th>tokens</th>
            <th>耗时</th>
            <th>状态</th>
          </tr>
        </thead>
        <tbody>
          <template v-for="row in rows" :key="row.id">
            <tr>
              <td>{{ formatTime(row.ts) }}</td>
              <td>{{ row.user_name }}（{{ row.username }}）</td>
              <td>{{ row.agent_name }}</td>
              <td class="q">{{ row.query }}</td>
              <td
                class="a clickable"
                :title="expandedId === row.id ? '点击收起' : '点击查看完整内容'"
                @click="toggleExpand(row.id)"
              >
                {{ previewAnswer(row.answer) }}
                <span v-if="row.answer.length > 160" class="expand-hint">
                  {{ expandedId === row.id ? '收起' : '展开' }}
                </span>
              </td>
              <td>{{ row.total_tokens ?? '-' }}</td>
              <td>{{ row.latency_ms }}ms</td>
              <td>{{ row.aborted ? '中途停止' : '完成' }}</td>
            </tr>
            <tr v-if="expandedId === row.id" class="audit-detail-row">
              <td colspan="8">
                <div class="audit-detail">
                  <div class="detail-label">完整提问</div>
                  <div class="audit-question">{{ row.query }}</div>
                  <div class="detail-label">完整回答</div>
                  <div v-if="row.answer" class="audit-answer">
                    <MarkdownBlock :text="row.answer" />
                  </div>
                  <div v-else class="audit-empty">（空）</div>
                </div>
              </td>
            </tr>
          </template>
        </tbody>
      </table>
    </div>
  </div>
</template>