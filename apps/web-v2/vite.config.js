import { defineConfig } from 'vite';

// 새 화면(v2). API 는 기존 화면과 같은 FastAPI 서버를 쓴다 (기본 http://127.0.0.1:8000).
export default defineConfig({
  server: {
    port: 5175,
    proxy: {
      '/api': { target: process.env.AGENT_API_URL || 'http://127.0.0.1:8000' },
    },
  },
});
