<script setup lang="ts">
import { ref } from 'vue'
import { api, ApiError } from '../api'
import type { Me } from '../types'

const emit = defineEmits<{ success: [me: Me] }>()

const username = ref('')
const password = ref('')
const error = ref('')
const submitting = ref(false)

async function submit() {
  if (submitting.value) return
  error.value = ''
  if (!username.value.trim() || !password.value) {
    error.value = '请输入用户名和密码'
    return
  }
  submitting.value = true
  try {
    const me = await api.login(username.value.trim(), password.value)
    emit('success', me)
  } catch (cause) {
    error.value = cause instanceof ApiError ? cause.message : '登录失败，请稍后重试'
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <div class="login-page">
    <div class="login-card">
      <h2>ELK日志分析登录</h2>
      <label for="username">用户名</label>
      <input
        id="username"
        v-model="username"
        autocomplete="username"
        autofocus
        @keydown.enter="submit"
      >
      <label for="password">密码</label>
      <input
        id="password"
        v-model="password"
        type="password"
        autocomplete="current-password"
        @keydown.enter="submit"
      >
      <button class="primary" :disabled="submitting" @click="submit">
        {{ submitting ? '登录中…' : '登 录' }}
      </button>
      <div class="err">{{ error }}</div>
      <div class="hint">
        演示账号：<br>
        admin / admin123（全部 Agent + 审计）<br>
        alice / alice123（仅 CRM 助手）<br>
        bob / bob123（无 Agent 权限）
      </div>
    </div>
  </div>
</template>