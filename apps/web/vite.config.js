import { defineConfig } from 'vite';

// API 요청(/api)은 FastAPI 서버로 넘긴다 (기본 http://127.0.0.1:8000, 다르면 AGENT_API_URL).
export default defineConfig({
  server: {
    port: 5173,
    proxy: {
      '/api': { target: process.env.AGENT_API_URL || 'http://127.0.0.1:8000' },
    },
  },
});
