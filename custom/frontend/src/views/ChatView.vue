<script setup lang="ts">
import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue'
import { api, ApiError, streamChat, type DifyEvent } from '../api'
import {
  ensureThread,
  loadConversationId,
  nextMessageKey,
  resetThread,
  saveConversationId,
} from '../stores/chat'
import type { Agent, ChatMessage, ThoughtStep } from '../types'
import MarkdownBlock from '../components/MarkdownBlock.vue'
import ThoughtPanel from '../components/ThoughtPanel.vue'

const props = defineProps<{ agent: Agent | null; username: string }>()
const emit = defineEmits<{ unauthorized: [] }>()

const input = ref('')
const sending = ref(false)
const messagesEl = ref<HTMLElement | null>(null)
let abortCtrl: AbortController | null = null
let restoring = false
let stick = true

const thread = computed(() => (props.agent ? ensureThread(props.agent.id) : null))

function onScroll() {
  const el = messagesEl.value
  if (!el) return
  stick = el.scrollHeight - el.scrollTop - el.clientHeight < 80
}

async function scrollToBottom(force = false) {
  await nextTick()
  const el = messagesEl.value
  if (el && (force || stick)) el.scrollTop = el.scrollHeight
}

function pushSys(text: string) {
  if (!thread.value) return
  thread.value.messages.push({
    key: nextMessageKey(),
    role: 'sys',
    text,
    steps: [],
    meta: null,
    streaming: false,
  })
  void scrollToBottom()
}

function onEnter(event: KeyboardEvent) {
  if (event.isComposing) return
  event.preventDefault()
  void send()
}

function stop() {
  abortCtrl?.abort()
}

function newConversation() {
  if (!props.agent) return
  saveConversationId(props.username, props.agent.id, '')
  resetThread(props.agent.id)
}

/** 刷新页面后按之前的顺序恢复当前会话的问答记录。 */
async function restoreHistory() {
  const agent = props.agent
  const current = thread.value
  if (!agent || !current || current.messages.length || restoring) return
  const stored = loadConversationId(props.username, agent.id)
  // '' 表示用户明确点了"新会话"；null 表示本地还没记录，由后端给出最近一次会话
  if (stored === '') return

  restoring = true
  try {
    const { conversation_id: conversationId, turns } = await api.history(
      agent.id,
      stored ?? '',
    )
    // 异步返回后确认仍是同一 Agent 且用户还没开始新的对话
    if (!conversationId || props.agent?.id !== agent.id || current.messages.length) return
    current.conversationId = conversationId
    saveConversationId(props.username, agent.id, conversationId)
    for (const turn of turns) {
      current.messages.push({
        key: nextMessageKey(),
        role: 'user',
        text: turn.query,
        steps: [],
        meta: null,
        streaming: false,
      })
      current.messages.push({
        key: nextMessageKey(),
        role: 'ai',
        text: turn.answer || '（本轮未产生回答）',
        steps: [],
        meta: {
          seconds: turn.latency_ms / 1000,
          tokens: turn.total_tokens,
          stopped: turn.aborted,
        },
        streaming: false,
      })
    }
    await scrollToBottom(true)
  } catch (cause) {
    if (cause instanceof ApiError && cause.status === 401) emit('unauthorized')
  } finally {
    restoring = false
  }
}

async function send() {
  if (sending.value) {
    stop()
    return
  }
  const agent = props.agent
  const current = thread.value
  const query = input.value.trim()
  if (!agent || !current || !query) return

  input.value = ''
  stick = true
  current.messages.push({
    key: nextMessageKey(),
    role: 'user',
    text: query,
    steps: [],
    meta: null,
    streaming: false,
  })
  current.messages.push({
    key: nextMessageKey(),
    role: 'ai',
    text: '',
    steps: [],
    meta: null,
    streaming: true,
  })
  const reply = current.messages[current.messages.length - 1] as ChatMessage

  const startedAt = performance.now()
  let answer = ''
  let raf = 0
  let failed = false
  // Agent 型应用先发 agent_message 分片，最后再发一次完整的 message
  let usedAgentChunks = false

  const flush = () => {
    raf = 0
    reply.text = answer
    void scrollToBottom()
  }
  const scheduleFlush = () => {
    if (!raf) raf = requestAnimationFrame(flush)
  }

  const applyThought = (event: DifyEvent) => {
    const id = String(event.id ?? event.position ?? reply.steps.length + 1)
    let step = reply.steps.find((item) => item.id === id)
    if (!step) {
      step = reactive<ThoughtStep>({
        id,
        position: Number(event.position ?? reply.steps.length + 1),
        thought: '',
        tool: '',
        toolInput: '',
        observation: '',
        done: false,
      })
      reply.steps.push(step)
    }
    if (event.thought) step.thought = String(event.thought)
    if (event.tool) step.tool = String(event.tool)
    if (event.tool_input) step.toolInput = String(event.tool_input)
    if (event.observation) {
      step.observation = String(event.observation)
      step.done = true
    }
    void scrollToBottom()
  }

  const finalize = () => {
    reply.streaming = false
    if (current.conversationId) {
      saveConversationId(props.username, agent.id, current.conversationId)
    }
    // 一轮结束：未收到 observation 的推理步骤也停止转圈
    for (const step of reply.steps) step.done = true
    if (!answer && failed) {
      // 请求失败且没有任何内容：移除空回复气泡，只保留错误提示
      const index = current.messages.findIndex((item) => item.key === reply.key)
      if (index >= 0) current.messages.splice(index, 1)
      return
    }
    reply.text = answer
    reply.meta ??= {
      seconds: (performance.now() - startedAt) / 1000,
      tokens: null,
      stopped: false,
    }
    if (!answer) reply.text = '（空回复）'
    void scrollToBottom()
  }

  sending.value = true
  abortCtrl = new AbortController()
  try {
    await streamChat(
      agent.id,
      { query, conversation_id: current.conversationId },
      {
        onThought: applyThought,
        onAgentMessage(text) {
          if (!text) return
          answer += text
          usedAgentChunks = true
          scheduleFlush()
        },
        onMessage(text, event) {
          if (event.conversation_id) current.conversationId = String(event.conversation_id)
          if (usedAgentChunks) {
            // 完整的 message 事件覆盖 agent_message 分片拼接，避免内容重复
            answer = text
            usedAgentChunks = false
          } else {
            answer += text
          }
          scheduleFlush()
        },
        onMessageReplace(text) {
          answer = text
          usedAgentChunks = false
          scheduleFlush()
        },
        onMessageEnd(event) {
          if (event.conversation_id) current.conversationId = String(event.conversation_id)
          const tokens = event.metadata?.usage?.total_tokens
          reply.meta = {
            seconds: (performance.now() - startedAt) / 1000,
            tokens: typeof tokens === 'number' ? tokens : null,
            stopped: false,
          }
          finalize()
        },
        onError(message) {
          failed = true
          pushSys(message)
        },
      },
      abortCtrl.signal,
    )
    finalize()
  } catch (cause) {
    if (abortCtrl?.signal.aborted) {
      reply.meta = {
        seconds: (performance.now() - startedAt) / 1000,
        tokens: null,
        stopped: true,
      }
      finalize()
    } else if (cause instanceof ApiError && cause.status === 401) {
      emit('unauthorized')
    } else {
      failed = true
      pushSys(cause instanceof ApiError ? cause.message : `网络错误: ${String(cause)}`)
    }
  } finally {
    if (raf) {
      cancelAnimationFrame(raf)
      raf = 0
      reply.text = answer
    }
    reply.streaming = false
    sending.value = false
    abortCtrl = null
    void scrollToBottom()
  }
}

// 切换 Agent 时中断当前输出，输入框内容清零（各 Agent 的上下文仍保存在 store 中）
watch(
  () => props.agent?.id,
  () => {
    abortCtrl?.abort()
    input.value = ''
    void restoreHistory()
  },
)

onMounted(() => {
  void restoreHistory()
})
</script>

<template>
  <div class="chat-view">
    <div class="chat-head">
      <div>
        <strong>{{ agent?.name ?? '暂无可用 Agent' }}</strong>
        <span v-if="agent?.description" class="desc">{{ agent.description }}</span>
      </div>
      <button v-if="agent" :disabled="sending" @click="newConversation">新会话</button>
    </div>

    <div ref="messagesEl" class="messages" @scroll="onScroll">
      <div v-if="!thread || !thread.messages.length" class="empty chat-empty">
        <template v-if="agent">输入问题开始对话</template>
        <template v-else>暂无可用 Agent<br>（联系管理员分配权限）</template>
      </div>
      <div
        v-for="message in thread ? thread.messages : []"
        :key="message.key"
        class="msg"
        :class="message.role"
      >
        <div class="bubble">
          <template v-if="message.role === 'ai'">
            <ThoughtPanel v-if="message.steps.length" :steps="message.steps" :streaming="message.streaming" />
            <MarkdownBlock v-if="message.text" :text="message.text" />
            <div v-else-if="message.streaming" class="thinking">思考中…</div>
            <div v-if="message.meta" class="meta">
              <span v-if="message.meta.stopped">已停止 · </span>{{ message.meta.seconds.toFixed(1) }}s
              <span v-if="message.meta.tokens"> · {{ message.meta.tokens }} tokens</span>
            </div>
          </template>
          <template v-else>{{ message.text }}</template>
        </div>
      </div>
    </div>

    <div class="input-row">
      <textarea
        v-model="input"
        :disabled="!agent"
        placeholder="输入问题，Enter 发送，Shift+Enter 换行"
        @keydown.enter.exact="onEnter"
      />
      <button class="primary" :class="{ stop: sending }" :disabled="!agent" @click="send">
        {{ sending ? '停止' : '发送' }}
      </button>
    </div>
  </div>
</template>