<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { api, ApiError } from '../api'
import type { Agent, ConversationDetail, ConversationSummary, Me } from '../types'
import MarkdownBlock from '../components/MarkdownBlock.vue'

const props = defineProps<{ me: Me }>()
const emit = defineEmits<{ unauthorized: [] }>()

const PAGE_SIZE = 50
const rows = ref<ConversationSummary[]>([])
const total = ref(0)
const offset = ref(0)
const loading = ref(false)
const error = ref('')
const userFilter = ref('')
const agents = ref<Agent[]>([])
const agentFilter = ref('')

const selectedKey = ref<string | null>(null)
const detail = ref<ConversationDetail | null>(null)
const detailLoading = ref(false)
const detailError = ref('')

const isAdmin = computed(() => props.me.role === 'admin')
const canPrev = computed(() => offset.value > 0)
const canNext = computed(() => offset.value + PAGE_SIZE < total.value)

async function load(reset = false) {
  if (reset) offset.value = 0
  loading.value = true
  error.value = ''
  try {
    const data = await api.conversations({
      limit: PAGE_SIZE,
      offset: offset.value,
      username: isAdmin.value ? userFilter.value.trim() || undefined : undefined,
      agent_id: agentFilter.value || undefined,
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

async function openConversation(row: ConversationSummary) {
  selectedKey.value = row.conversation_id
  detail.value = null
  detailError.value = ''
  detailLoading.value = true
  try {
    detail.value = await api.conversation(row.conversation_id)
  } catch (cause) {
    if (cause instanceof ApiError && cause.status === 401) {
      emit('unauthorized')
    } else {
      detailError.value = cause instanceof Error ? cause.message : '加载失败'
    }
  } finally {
    detailLoading.value = false
  }
}

function closeDrawer() {
  selectedKey.value = null
  detail.value = null
  detailError.value = ''
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && selectedKey.value) closeDrawer()
}

function formatTime(ts: string) {
  const date = new Date(ts)
  return Number.isNaN(date.getTime()) ? ts : date.toLocaleString('zh-CN', { hour12: false })
}

function previewQuery(query: string) {
  return query.length > 60 ? `${query.slice(0, 60)}…` : query
}

async function loadAgents() {
  try {
    const data = await api.agents()
    agents.value = data.agents
  } catch (cause) {
    if (cause instanceof ApiError && cause.status === 401) emit('unauthorized')
  }
}

onMounted(() => {
  void loadAgents()
  void load(true)
  window.addEventListener('keydown', onKeydown)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown)
})
</script>

<template>
  <div class="audit-view">
    <div class="audit-toolbar">
      <template v-if="isAdmin">
        <input v-model="userFilter" placeholder="按用户名筛选（留空看全部）" @keydown.enter="load(true)">
        <button @click="load(true)">查询</button>
      </template>
      <select v-model="agentFilter" class="agent-filter" @change="load(true)">
        <option value="">全部 Agent</option>
        <option v-for="agent in agents" :key="agent.id" :value="agent.id">
          {{ agent.name }}
        </option>
      </select>
      <button :disabled="loading" @click="load()">{{ loading ? '加载中…' : '刷新' }}</button>
      <span class="count">共 {{ total }} 个会话</span>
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
            <th>最近时间</th>
            <th v-if="isAdmin">用户</th>
            <th>Agent</th>
            <th>最近提问</th>
            <th>轮数</th>
            <th>tokens</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="row in rows"
            :key="row.conversation_id"
            class="clickable"
            :class="{ selected: selectedKey === row.conversation_id }"
            @click="openConversation(row)"
          >
            <td>{{ formatTime(row.last_at) }}</td>
            <td v-if="isAdmin">{{ row.user_name }}（{{ row.username }}）</td>
            <td>{{ row.agent_name }}</td>
            <td class="q">{{ previewQuery(row.last_query) }}</td>
            <td>{{ row.turns }}</td>
            <td>{{ row.total_tokens || '-' }}</td>
            <td><span class="link-text">查看对话</span></td>
          </tr>
        </tbody>
      </table>
    </div>

    <Teleport to="body">
      <template v-if="selectedKey">
        <div class="drawer-overlay" @click="closeDrawer" />
        <aside class="audit-drawer" role="dialog" aria-label="会话详情">
          <header class="drawer-header">
            <div class="drawer-titles">
              <div class="drawer-title">
                {{ detail ? `${detail.conversation.agent_name} · ${detail.conversation.user_name}` : '会话详情' }}
              </div>
              <div v-if="detail" class="drawer-sub">
                {{ detail.conversation.turns }} 轮 · {{ detail.conversation.total_tokens }} tokens ·
                {{ formatTime(detail.conversation.started_at) }} ~ {{ formatTime(detail.conversation.last_at) }}<br>
                会话 ID：{{ detail.conversation.conversation_id || '（无会话 ID）' }}
              </div>
            </div>
            <button class="drawer-close" @click="closeDrawer">关闭</button>
          </header>

          <div class="drawer-body">
            <div v-if="detailLoading" class="empty">加载中…</div>
            <p v-else-if="detailError" class="error-text">{{ detailError }}</p>
            <template v-else-if="detail">
              <div v-for="(turn, index) in detail.turns" :key="index" class="turn">
                <div class="turn-head">第 {{ index + 1 }} 轮</div>
                <div class="turn-q">{{ turn.query }}</div>
                <div class="turn-a">
                  <MarkdownBlock v-if="turn.answer" :text="turn.answer" />
                  <span v-else class="empty">（本轮未产生回答）</span>
                </div>
                <div class="turn-meta">
                  {{ formatTime(turn.ts) }} · {{ turn.latency_ms }}ms
                  <template v-if="turn.total_tokens"> · {{ turn.total_tokens }} tokens</template>
                  <template v-if="turn.aborted"> · 中途停止</template>
                </div>
              </div>
            </template>
          </div>
        </aside>
      </template>
    </Teleport>
  </div>
</template>