import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'

// 开发模式下把 /api 代理到本地后端（默认 8787）
export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8787',
        changeOrigin: false,
      },
    },
  },
})