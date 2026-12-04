import { reactive } from 'vue'
import type { ChatMessage } from '../types'

interface Thread {
  conversationId: string
  messages: ChatMessage[]
}

let nextKey = 1

export function nextMessageKey(): number {
  return nextKey++
}

/** 按 Agent 维度保存会话与消息，切换 Agent 不丢上下文。 */
export const chatStore = reactive({
  threads: {} as Record<string, Thread>,
})

export function ensureThread(agentId: string): Thread {
  if (!chatStore.threads[agentId]) {
    chatStore.threads[agentId] = { conversationId: '', messages: [] }
  }
  return chatStore.threads[agentId]
}

export function resetThread(agentId: string): void {
  chatStore.threads[agentId] = { conversationId: '', messages: [] }
}

// 当前会话 ID 持久化在浏览器本地（按 用户+Agent），刷新后据此从后端拉取历史
const CONVERSATION_KEY_PREFIX = 'portal.conversation.'

function conversationKey(username: string, agentId: string): string {
  return `${CONVERSATION_KEY_PREFIX}${username}.${agentId}`
}

export function loadConversationId(username: string, agentId: string): string {
  try {
    return localStorage.getItem(conversationKey(username, agentId)) || ''
  } catch {
    return ''
  }
}

export function saveConversationId(
  username: string,
  agentId: string,
  conversationId: string,
): void {
  try {
    if (conversationId) {
      localStorage.setItem(conversationKey(username, agentId), conversationId)
    } else {
      localStorage.removeItem(conversationKey(username, agentId))
    }
  } catch {
    // 隐私模式下 localStorage 可能不可用，忽略即可
  }
}