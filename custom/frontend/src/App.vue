<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { api, ApiError } from './api'
import { chatStore, ensureThread } from './stores/chat'
import type { Agent, Me } from './types'
import AuditView from './views/AuditView.vue'
import AdminUsersView from './views/AdminUsersView.vue'
import ChatView from './views/ChatView.vue'
import LoginView from './views/LoginView.vue'

const booting = ref(true)
const me = ref<Me | null>(null)
const agents = ref<Agent[]>([])
const currentAgentId = ref('')
const view = ref<'chat' | 'audit' | 'users'>('chat')
const loadError = ref('')

const currentAgent = computed(
  () => agents.value.find((agent) => agent.id === currentAgentId.value) ?? null,
)

async function loadAgents() {
  const { agents: list } = await api.agents()
  agents.value = list
  if (!list.some((agent) => agent.id === currentAgentId.value)) {
    currentAgentId.value = list[0]?.id ?? ''
  }
  if (currentAgentId.value) ensureThread(currentAgentId.value)
}

async function onLoggedIn(user: Me) {
  loadError.value = ''
  me.value = user
  try {
    await loadAgents()
  } catch (cause) {
    loadError.value = cause instanceof Error ? cause.message : '加载 Agent 列表失败'
  }
}

async function restore() {
  try {
    const user = await api.me()
    me.value = user
    await loadAgents()
  } catch (cause) {
    if (!(cause instanceof ApiError) || cause.status !== 401) {
      loadError.value = cause instanceof Error ? cause.message : '初始化失败'
    }
  } finally {
    booting.value = false
  }
}

function resetToLogin() {
  me.value = null
  agents.value = []
  currentAgentId.value = ''
  view.value = 'chat'
  for (const key of Object.keys(chatStore.threads)) {
    delete chatStore.threads[key]
  }
}

function selectAgent(agentId: string) {
  currentAgentId.value = agentId
  view.value = 'chat'
  ensureThread(agentId)
}

async function logout() {
  try {
    await api.logout()
  } catch {
    // 忽略登出请求失败，本地状态照常清理
  }
  resetToLogin()
}

onMounted(restore)
</script>

<template>
  <div v-if="booting" class="boot">加载中…</div>

  <LoginView v-else-if="!me" @success="onLoggedIn" />

  <template v-else>
    <header class="app-header">
      <h1 class="brand">运维ai助手</h1>
      <nav class="tabs">
        <button :class="{ on: view === 'chat' }" @click="view = 'chat'">对话</button>
        <button
          v-if="me.role === 'admin'"
          :class="{ on: view === 'audit' }"
          @click="view = 'audit'"
        >
          审计日志
        </button>
        <button
          v-if="me.role === 'admin'"
          :class="{ on: view === 'users' }"
          @click="view = 'users'"
        >
          用户管理
        </button>
      </nav>
      <span class="spacer" />
      <span class="who">{{ me.name }}（{{ me.role === 'admin' ? '管理员' : me.username }}）</span>
      <button @click="logout">退出</button>
    </header>

    <main class="app-main">
      <aside class="agent-list">
        <div v-if="!agents.length" class="empty">暂无可用 Agent<br>（联系管理员分配权限）</div>
        <div
          v-for="agent in agents"
          :key="agent.id"
          class="agent"
          :class="{ on: agent.id === currentAgentId && view === 'chat' }"
          @click="selectAgent(agent.id)"
        >
          <div class="agent-name">{{ agent.name }}</div>
          <div v-if="agent.description" class="agent-desc">{{ agent.description }}</div>
        </div>
      </aside>

      <section class="content">
        <p v-if="loadError" class="error-text" style="margin: 12px 16px 0">{{ loadError }}</p>
        <ChatView
          v-if="view === 'chat'"
          :agent="currentAgent"
          :username="me.username"
          @unauthorized="resetToLogin"
        />
        <AuditView v-else-if="view === 'audit'" :me="me" @unauthorized="resetToLogin" />
        <AdminUsersView v-else :me="me" @unauthorized="resetToLogin" />
      </section>
    </main>
  </template>
</template>