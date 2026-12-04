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

// 当前会话 ID 持久化在浏览器本地（按 用户+Agent），刷新后据此从后端拉取历史。
// 返回 null 表示浏览器还没有记录（由后端恢复最近一次会话）；返回 '' 表示用户明确点了"新会话"。
const CONVERSATION_KEY_PREFIX = 'portal.conversation.'
const RESET_MARKER = '__reset__'

function conversationKey(username: string, agentId: string): string {
  return `${CONVERSATION_KEY_PREFIX}${username}.${agentId}`
}

export function loadConversationId(username: string, agentId: string): string | null {
  try {
    const value = localStorage.getItem(conversationKey(username, agentId))
    if (value === null) return null
    return value === RESET_MARKER ? '' : value
  } catch {
    return null
  }
}

export function saveConversationId(
  username: string,
  agentId: string,
  conversationId: string,
): void {
  try {
    // 空字符串代表"用户点了新会话"，写入标记以抑制刷新时恢复旧会话
    localStorage.setItem(
      conversationKey(username, agentId),
      conversationId || RESET_MARKER,
    )
  } catch {
    // 隐私模式下 localStorage 可能不可用，忽略即可
  }
}