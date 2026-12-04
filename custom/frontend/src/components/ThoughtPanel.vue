<script setup lang="ts">
import type { ThoughtStep } from '../types'

withDefaults(
  defineProps<{ steps: ThoughtStep[]; streaming?: boolean }>(),
  { streaming: false },
)
</script>

<template>
  <details class="thoughts" :open="streaming">
    <summary>思考过程（{{ steps.length }} 步）</summary>
    <ol>
      <li v-for="step in steps" :key="step.id">
        <div class="step-head">
          <span v-if="step.done || step.observation" class="done-ico">✓</span>
          <span v-else class="spin" />
          <span>步骤 {{ step.position }}</span>
          <span v-if="step.tool" class="tool">{{ step.tool }}</span>
        </div>
        <div v-if="step.thought" class="step-thought">{{ step.thought }}</div>
        <details v-if="step.toolInput" class="step-detail">
          <summary>调用参数</summary>
          <pre>{{ step.toolInput }}</pre>
        </details>
        <details v-if="step.observation" class="step-detail">
          <summary>执行结果</summary>
          <pre>{{ step.observation }}</pre>
        </details>
      </li>
    </ol>
  </details>
</template>