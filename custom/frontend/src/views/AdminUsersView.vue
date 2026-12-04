<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { api, ApiError } from '../api'
import type { Agent, Me, PortalUser } from '../types'

const props = defineProps<{ me: Me }>()
const emit = defineEmits<{ unauthorized: [] }>()

const users = ref<PortalUser[]>([])
const agents = ref<Agent[]>([])
const loading = ref(false)
const error = ref('')
const searchQuery = ref('')

const dialogOpen = ref(false)
const editing = ref<PortalUser | null>(null)
const saving = ref(false)
const formError = ref('')
const form = reactive({
  username: '',
  name: '',
  password: '',
  role: 'user' as 'admin' | 'user',
  agentIds: [] as string[],
})

const deleteTarget = ref<PortalUser | null>(null)
const deleting = ref(false)
const deleteError = ref('')

const disableTarget = ref<PortalUser | null>(null)
const toggling = ref(false)
const disableError = ref('')

const filteredUsers = computed(() => {
  const keyword = searchQuery.value.trim().toLowerCase()
  if (!keyword) return users.value
  return users.value.filter(
    (user) =>
      user.username.toLowerCase().includes(keyword) ||
      user.name.toLowerCase().includes(keyword),
  )
})

const agentNameById = computed(() =>
  Object.fromEntries(agents.value.map((agent) => [agent.id, agent.name])),
)

function handleError(cause: unknown) {
  if (cause instanceof ApiError && cause.status === 401) {
    emit('unauthorized')
    return
  }
  error.value = cause instanceof Error ? cause.message : '请求失败'
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const [userData, agentData] = await Promise.all([api.adminUsers(), api.agents()])
    users.value = userData.users
    agents.value = agentData.agents
  } catch (cause) {
    handleError(cause)
  } finally {
    loading.value = false
  }
}

function resetForm() {
  form.username = ''
  form.name = ''
  form.password = ''
  form.role = 'user'
  form.agentIds = []
  formError.value = ''
}

function openCreate() {
  editing.value = null
  resetForm()
  dialogOpen.value = true
}

function openEdit(user: PortalUser) {
  editing.value = user
  form.username = user.username
  form.name = user.name
  form.password = ''
  form.role = user.role
  form.agentIds = [...user.agent_ids]
  formError.value = ''
  dialogOpen.value = true
}

function closeDialog() {
  if (saving.value) return
  dialogOpen.value = false
}

function toggleAgent(agentId: string) {
  const index = form.agentIds.indexOf(agentId)
  if (index >= 0) form.agentIds.splice(index, 1)
  else form.agentIds.push(agentId)
}

async function save() {
  if (saving.value) return
  formError.value = ''
  if (!form.name.trim()) {
    formError.value = '请输入姓名'
    return
  }
  if (!editing.value) {
    if (!form.username.trim()) {
      formError.value = '请输入用户名'
      return
    }
    if (form.password.length < 6) {
      formError.value = '密码至少 6 位'
      return
    }
  } else if (form.password && form.password.length < 6) {
    formError.value = '密码至少 6 位（留空则不修改）'
    return
  }

  saving.value = true
  try {
    const agentIds = form.role === 'admin' ? [] : [...form.agentIds]
    if (editing.value) {
      await api.updateUser(editing.value.username, {
        name: form.name.trim(),
        role: form.role,
        password: form.password || undefined,
        agent_ids: agentIds,
      })
    } else {
      await api.createUser({
        username: form.username.trim(),
        name: form.name.trim(),
        password: form.password,
        role: form.role,
        agent_ids: agentIds,
      })
    }
    dialogOpen.value = false
    await load()
  } catch (cause) {
    if (cause instanceof ApiError && cause.status === 401) emit('unauthorized')
    else formError.value = cause instanceof Error ? cause.message : '保存失败'
  } finally {
    saving.value = false
  }
}

function askDelete(user: PortalUser) {
  deleteTarget.value = user
  deleteError.value = ''
}

function askDisable(user: PortalUser) {
  disableTarget.value = user
  disableError.value = ''
}

function closeDisable() {
  if (!toggling.value) disableTarget.value = null
}

async function confirmDisable() {
  if (!disableTarget.value || toggling.value) return
  toggling.value = true
  disableError.value = ''
  try {
    await api.updateUser(disableTarget.value.username, { disabled: true })
    disableTarget.value = null
    await load()
  } catch (cause) {
    if (cause instanceof ApiError && cause.status === 401) emit('unauthorized')
    else disableError.value = cause instanceof Error ? cause.message : '操作失败'
  } finally {
    toggling.value = false
  }
}

async function toggleDisabled(user: PortalUser) {
  if (!user.disabled) {
    askDisable(user)
    return
  }
  if (toggling.value) return
  toggling.value = true
  try {
    await api.updateUser(user.username, { disabled: false })
    await load()
  } catch (cause) {
    handleError(cause)
  } finally {
    toggling.value = false
  }
}

async function confirmDelete() {
  if (!deleteTarget.value || deleting.value) return
  deleting.value = true
  deleteError.value = ''
  try {
    await api.deleteUser(deleteTarget.value.username)
    deleteTarget.value = null
    await load()
  } catch (cause) {
    if (cause instanceof ApiError && cause.status === 401) emit('unauthorized')
    else deleteError.value = cause instanceof Error ? cause.message : '删除失败'
  } finally {
    deleting.value = false
  }
}

function permissionLabel(user: PortalUser) {
  if (user.role === 'admin') return '全部 Agent'
  if (!user.agent_ids.length) return '无'
  return user.agent_ids
    .map((agentId) => agentNameById.value[agentId] ?? agentId)
    .join('、')
}

function formatTime(ts: string) {
  const date = new Date(ts)
  return Number.isNaN(date.getTime()) ? ts : date.toLocaleString('zh-CN', { hour12: false })
}

onMounted(() => {
  void load()
})
</script>

<template>
  <div class="admin-view">
    <div class="audit-toolbar">
      <input v-model="searchQuery" class="user-search" placeholder="搜索用户名 / 姓名">
      <button class="primary" @click="openCreate">新建用户</button>
      <button :disabled="loading" @click="load">{{ loading ? '加载中…' : '刷新' }}</button>
      <span class="count">{{ filteredUsers.length }} / {{ users.length }} 个用户</span>
    </div>

    <p v-if="error" class="error-text">{{ error }}</p>

    <div class="audit-table-wrap">
      <div v-if="!filteredUsers.length" class="empty">
        {{ users.length ? '没有匹配的用户' : '暂无用户' }}
      </div>
      <table v-else class="audit-table">
        <thead>
          <tr>
            <th>用户名</th>
            <th>姓名</th>
            <th>角色</th>
            <th>状态</th>
            <th>可用 Agent</th>
            <th>更新时间</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="user in filteredUsers"
            :key="user.username"
            :class="{ 'row-disabled': user.disabled }"
          >
            <td>
              {{ user.username }}
              <span v-if="user.username === me.username" class="muted">（我）</span>
            </td>
            <td>{{ user.name }}</td>
            <td>
              <span class="role-badge" :class="user.role">
                {{ user.role === 'admin' ? '管理员' : '普通用户' }}
              </span>
            </td>
            <td>
              <span class="status-badge" :class="{ disabled: user.disabled }">
                {{ user.disabled ? '已禁用' : '正常' }}
              </span>
            </td>
            <td class="agent-cell">{{ permissionLabel(user) }}</td>
            <td>{{ formatTime(user.updated_at) }}</td>
            <td class="actions">
              <button @click="openEdit(user)">编辑</button>
              <button
                v-if="user.username !== me.username"
                :class="{ danger: !user.disabled }"
                :disabled="toggling"
                @click="toggleDisabled(user)"
              >
                {{ user.disabled ? '启用' : '禁用' }}
              </button>
              <button
                v-if="user.username !== me.username"
                class="danger"
                @click="askDelete(user)"
              >
                删除
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <Teleport to="body">
      <div v-if="dialogOpen" class="modal-overlay" @click.self="closeDialog">
        <div class="modal-card">
          <h3>{{ editing ? '编辑用户' : '新建用户' }}</h3>

          <div class="form-row">
            <label for="user-username">用户名</label>
            <input
              id="user-username"
              v-model="form.username"
              :disabled="!!editing"
              maxlength="32"
              placeholder="字母/数字/._-，2-32 位"
            >
          </div>
          <div class="form-row">
            <label for="user-name">姓名</label>
            <input id="user-name" v-model="form.name" maxlength="64" placeholder="显示名称">
          </div>
          <div class="form-row">
            <label for="user-password">密码</label>
            <input
              id="user-password"
              v-model="form.password"
              type="password"
              :placeholder="editing ? '留空则不修改（至少 6 位）' : '至少 6 位'"
            >
          </div>
          <div class="form-row">
            <label for="user-role">角色</label>
            <select id="user-role" v-model="form.role" :disabled="editing?.username === me.username">
              <option value="user">普通用户</option>
              <option value="admin">管理员</option>
            </select>
            <span v-if="editing && editing.username === me.username" class="hint">不能修改自己的角色</span>
          </div>
          <div class="form-block">
            <div class="field-label">可用 Agent</div>
            <div v-if="form.role === 'admin'" class="hint">管理员默认拥有全部 Agent 权限</div>
            <div v-else class="agent-checks">
              <label v-for="agent in agents" :key="agent.id" class="check-item">
                <input
                  type="checkbox"
                  :checked="form.agentIds.includes(agent.id)"
                  @change="toggleAgent(agent.id)"
                >
                {{ agent.name }}
              </label>
              <div v-if="!agents.length" class="empty">暂无 Agent</div>
            </div>
          </div>

          <p v-if="formError" class="error-text">{{ formError }}</p>

          <div class="modal-actions">
            <button :disabled="saving" @click="closeDialog">取消</button>
            <button class="primary" :disabled="saving" @click="save">
              {{ saving ? '保存中…' : '保存' }}
            </button>
          </div>
        </div>
      </div>

      <div v-if="disableTarget" class="modal-overlay" @click.self="closeDisable">
        <div class="modal-card small">
          <h3>禁用用户</h3>
          <p class="confirm-text">
            禁用后 <strong>{{ disableTarget.name }}（{{ disableTarget.username }}）</strong>
            将无法登录，已登录的会话也会立即失效。确定禁用？
          </p>
          <p v-if="disableError" class="error-text">{{ disableError }}</p>
          <div class="modal-actions">
            <button :disabled="toggling" @click="closeDisable">取消</button>
            <button class="danger" :disabled="toggling" @click="confirmDisable">
              {{ toggling ? '处理中…' : '确认禁用' }}
            </button>
          </div>
        </div>
      </div>

      <div v-if="deleteTarget" class="modal-overlay" @click.self="deleteTarget = null">
        <div class="modal-card small">
          <h3>删除用户</h3>
          <p class="confirm-text">
            确定删除 <strong>{{ deleteTarget.name }}（{{ deleteTarget.username }}）</strong>？
            其登录与 Agent 权限会一并删除，审计记录保留。
          </p>
          <p v-if="deleteError" class="error-text">{{ deleteError }}</p>
          <div class="modal-actions">
            <button :disabled="deleting" @click="deleteTarget = null">取消</button>
            <button class="danger" :disabled="deleting" @click="confirmDelete">
              {{ deleting ? '删除中…' : '确认删除' }}
            </button>
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>