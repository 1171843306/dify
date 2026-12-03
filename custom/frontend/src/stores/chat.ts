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