export interface Me {
  username: string
  name: string
  role: 'admin' | 'user'
}

export interface Agent {
  id: string
  name: string
  description: string
}

export interface ThoughtStep {
  id: string
  position: number
  thought: string
  tool: string
  toolInput: string
  observation: string
  done: boolean
}

export interface ChatMeta {
  seconds: number
  tokens: number | null
  stopped: boolean
}

export interface ChatMessage {
  key: number
  role: 'user' | 'ai' | 'sys'
  text: string
  steps: ThoughtStep[]
  meta: ChatMeta | null
  streaming: boolean
}

export interface PortalUser {
  username: string
  name: string
  role: 'admin' | 'user'
  agent_ids: string[]
  disabled: boolean
  created_at: string
  updated_at: string
}

export interface HistoryTurn {
  ts: string
  query: string
  answer: string
  total_tokens: number | null
  latency_ms: number
  aborted: boolean
}

export interface ConversationSummary {
  conversation_id: string
  username: string
  user_name: string
  agent_id: string
  agent_name: string
  started_at: string
  last_at: string
  turns: number
  total_tokens: number
  last_query: string
  last_aborted: boolean
}

export interface ConversationTurn {
  ts: string
  username: string
  user_name: string
  agent_id: string
  agent_name: string
  query: string
  answer: string
  conversation_id: string
  total_tokens: number | null
  latency_ms: number
  aborted: boolean
}

export interface ConversationDetail {
  conversation: ConversationSummary
  turns: ConversationTurn[]
}