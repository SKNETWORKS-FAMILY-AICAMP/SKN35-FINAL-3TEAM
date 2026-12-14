// 실행 환경 값. .env(.env.example 참고)에서 읽는다.
export const config = {
  apiBaseUrl: import.meta.env.VITE_API_BASE_URL ?? '', // 비우면 같은 주소의 /api
  useMock: import.meta.env.VITE_USE_MOCK === 'true', // true 면 MSW 목 서버로 동작
}
