// 브라우저 fetch 를 가로채 목 핸들러로 답한다. 서비스 워커를 쓰지 않아서 어느 브라우저에서나 돈다.
import { FetchInterceptor } from '@mswjs/interceptors/fetch'
import { defineNetwork, InterceptorSource } from 'msw/experimental'
import { handlers } from './handlers'
import { hmHandlers } from './hm-docs'

export async function startMock() {
  const network = defineNetwork({
    sources: [new InterceptorSource({ interceptors: [new FetchInterceptor()] })],
    handlers: [...handlers, ...hmHandlers], // [hm] 팀 목이 먼저 답하고, 없는 주소만 hm-docs 가 답한다
    onUnhandledFrame: 'bypass',
  })
  await network.enable()
}
