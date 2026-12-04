import type {
  Agent,
  ConversationDetail,
  ConversationSummary,
  HistoryTurn,
  Me,
  PortalUser,
} from './types'

export class ApiError extends Error {
  status: number

  constructor(status: number, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  if (init.body) headers.set('Content-Type', 'application/json')
  const response = await fetch(path, { ...init, headers, credentials: 'same-origin' })
  const data = (await response.json().catch(() => ({}))) as { error?: string }
  if (!response.ok) {
    throw new ApiError(response.status, data.error || `请求失败（${response.status}）`)
  }
  return data as T
}

export const api = {
  me: () => request<Me>('/api/me'),
  login: (username: string, password: string) =>
    request<Me>('/api/login', {
      method: 'POST',
      body: JSON.stringify({ username, password }),
    }),
  logout: () => request<{ ok: boolean }>('/api/logout', { method: 'POST' }),
  agents: () => request<{ agents: Agent[] }>('/api/agents'),
  history: (agentId: string, conversationId: string) =>
    request<{ conversation_id: string; turns: HistoryTurn[] }>(
      `/api/agents/${encodeURIComponent(agentId)}/history?conversation_id=${encodeURIComponent(conversationId)}`,
    ),
  conversations: (params: {
    limit?: number
    offset?: number
    username?: string
    agent_id?: string
  } = {}) => {
    const search = new URLSearchParams()
    if (params.limit) search.set('limit', String(params.limit))
    if (params.offset) search.set('offset', String(params.offset))
    if (params.username) search.set('username', params.username)
    if (params.agent_id) search.set('agent_id', params.agent_id)
    const qs = search.toString()
    return request<{ rows: ConversationSummary[]; total: number }>(
      `/api/audit/conversations${qs ? `?${qs}` : ''}`,
    )
  },
  conversation: (groupKey: string) =>
    request<ConversationDetail>(
      `/api/audit/conversations/${encodeURIComponent(groupKey)}`,
    ),
  adminUsers: () => request<{ users: PortalUser[] }>('/api/admin/users'),
  createUser: (payload: {
    username: string
    name: string
    password: string
    role: 'admin' | 'user'
    agent_ids: string[]
  }) =>
    request<PortalUser>('/api/admin/users', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateUser: (
    username: string,
    payload: {
      name?: string
      password?: string
      role?: 'admin' | 'user'
      agent_ids?: string[]
      disabled?: boolean
    },
  ) =>
    request<PortalUser>(`/api/admin/users/${encodeURIComponent(username)}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  deleteUser: (username: string) =>
    request<{ ok: boolean }>(`/api/admin/users/${encodeURIComponent(username)}`, {
      method: 'DELETE',
    }),
}

export interface DifyEvent {
  event?: string
  answer?: string
  conversation_id?: string
  message_id?: string
  id?: string
  position?: number
  thought?: string
  tool?: string
  tool_input?: string
  observation?: string
  message?: string
  metadata?: { usage?: { total_tokens?: number } }
  [key: string]: unknown
}

export interface ChatStreamHandlers {
  onThought: (event: DifyEvent) => void
  onMessage: (answer: string, event: DifyEvent) => void
  /** Agent 型应用的分片流（agent_message），最终会有一次完整 message 事件 */
  onAgentMessage?: (answer: string, event: DifyEvent) => void
  onMessageReplace?: (answer: string, event: DifyEvent) => void
  onMessageEnd: (event: DifyEvent) => void
  onError: (message: string) => void
}

/** 调用后端代理并逐事件回调；客户端 abort 会中断上游生成。 */
export async function streamChat(
  agentId: string,
  body: { query: string; conversation_id: string },
  handlers: ChatStreamHandlers,
  signal: AbortSignal,
): Promise<void> {
  const response = await fetch(`/api/agents/${encodeURIComponent(agentId)}/chat`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    credentials: 'same-origin',
    body: JSON.stringify(body),
    signal,
  })

  if (!response.ok) {
    const data = (await response.json().catch(() => ({}))) as { error?: string }
    throw new ApiError(response.status, data.error || `请求失败（${response.status}）`)
  }
  if (!response.body) {
    throw new ApiError(502, '当前浏览器不支持流式响应')
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  const handleBlock = (block: string) => {
    for (const line of block.split('\n')) {
      if (!line.startsWith('data:')) continue
      const raw = line.slice(5).trim()
      if (!raw) continue
      let event: DifyEvent
      try {
        event = JSON.parse(raw) as DifyEvent
      } catch {
        continue
      }
      switch (event.event) {
        case 'agent_thought':
          handlers.onThought(event)
          break
        case 'message':
          handlers.onMessage(String(event.answer ?? ''), event)
          break
        case 'agent_message':
          handlers.onAgentMessage?.(String(event.answer ?? ''), event)
          break
        case 'message_replace':
          handlers.onMessageReplace?.(String(event.answer ?? ''), event)
          break
        case 'message_end':
          handlers.onMessageEnd(event)
          break
        case 'error':
          handlers.onError(String(event.message ?? 'Dify 返回错误'))
          break
        default:
          break
      }
    }
  }

  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, '\n')
    let index: number
    while ((index = buffer.indexOf('\n\n')) >= 0) {
      const block = buffer.slice(0, index)
      buffer = buffer.slice(index + 2)
      if (block.trim()) handleBlock(block)
    }
  }
  if (buffer.trim()) handleBlock(buffer)
}