// 백엔드 API (FastAPI). /api 는 vite.config.js 프록시가 서버로 넘긴다.
// AUTH_MODE=dev 면 X-User-Id 헤더로 사용자를 고르고, session 이면 로그인 쿠키로 정한다 (서버가 헤더를 무시).

export class ApiError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

function detailText(data, fallback) {
  const detail = data?.detail;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) return detail.map(item => item.msg).join(', ');
  return fallback;
}

// quiet: 뒤에서 도는 조회(배지 등)는 401 이어도 로그인 화면으로 보내지 않는다
export async function api(user, path, { method = 'GET', body, signal, quiet = false } = {}) {
  let res;
  const form = body instanceof FormData;
  try {
    res = await fetch(path, {
      method, signal,
      headers: { 'X-User-Id': user, ...(body !== undefined && !form && { 'Content-Type': 'application/json' }) },
      body: form ? body : body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    throw new ApiError(0, '서버에 연결할 수 없습니다. 백엔드(uvicorn)가 켜져 있는지 확인하세요.');
  }
  if (res.status === 204) return null;
  const data = await res.json().catch(() => null);
  if (res.status === 401 && !quiet) dispatchEvent(new Event('auth-expired'));
  if (!res.ok) throw new ApiError(res.status, detailText(data, res.statusText || '요청을 처리하지 못했습니다.'));
  return data;
}

// SSE(text/event-stream) 응답을 읽는다. data: 줄마다 onEvent, type=result 면 그 이벤트를 돌려준다.
// ': keepalive' 같은 줄은 건너뛴다. 끝까지 result 가 없으면 null.
export async function readEvents(res, onEvent) {
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = '';
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return null;
    buffer += value;
    let end;
    while ((end = buffer.indexOf('\n\n')) >= 0) {
      const chunk = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      for (const line of chunk.split('\n')) {
        if (!line.startsWith('data: ')) continue;
        const event = JSON.parse(line.slice(6));
        if (event.type === 'result') return event;
        if (event.type === 'error') throw new ApiError(event.status ?? 0, event.message);
        onEvent(event);
      }
    }
  }
}

// 채팅 스트리밍 (POST /api/chat/messages/stream). 스트리밍을 모르는 서버면 null → 부르는 쪽이 POST /api/chat/messages 로 다시 보낸다.
// 진행 중에 끊기면 서버는 답을 끝까지 만들어 대화에 저장하므로, 같은 질문을 다시 보내지 않도록 streamLost 오류로 알린다.
export async function streamChat(user, body, { signal, onEvent }) {
  let res;
  try {
    res = await fetch('/api/chat/messages/stream', {
      method: 'POST', signal, headers: { 'X-User-Id': user, 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    });
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    return null;
  }
  if (!res.ok) {
    const data = await res.json().catch(() => null);
    if (res.status === 405 || (res.status === 404 && data?.detail === 'Not Found')) return null;
    if (res.status === 401) dispatchEvent(new Event('auth-expired'));
    throw new ApiError(res.status, detailText(data, res.statusText));
  }
  try {
    const result = await readEvents(res, onEvent);
    if (result) return result;
  } catch (error) {
    if (error instanceof ApiError || error.name === 'AbortError') throw error;
  }
  throw Object.assign(new ApiError(0, '진행 상황 연결이 끊겼습니다. 답은 서버에서 계속 만들어 대화 기록에 저장되니, 잠시 뒤 최근 대화에서 다시 열어 확인해 주세요.'), { streamLost: true });
}

// 워크플로 실행 (POST /api/workflows/run, SSE)
export async function streamWorkflowRun(user, body, { signal, onEvent }) {
  const res = await fetch('/api/workflows/run', {
    method: 'POST', signal, headers: { 'X-User-Id': user, 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  });
  if (!res.ok) {
    const data = await res.json().catch(() => null);
    if (res.status === 401) dispatchEvent(new Event('auth-expired'));
    throw new ApiError(res.status, detailText(data, res.statusText));
  }
  const result = await readEvents(res, onEvent);
  if (result) return result;
  throw new ApiError(0, '실행 상황 연결이 끊겼습니다. 서버에서는 실행이 계속될 수 있습니다.');
}

// 서버가 만든 문서 내려받기 (PDF·DOCX). 변환은 서버가 한다.
export async function downloadDocument(user, document, format) {
  const res = await fetch(`/api/documents/${encodeURIComponent(document.document_id)}/download?format=${format}`, {
    headers: { 'X-User-Id': user },
  });
  if (!res.ok) {
    const data = await res.json().catch(() => null);
    throw new ApiError(res.status, detailText(data, '문서를 받지 못했습니다.'));
  }
  const header = res.headers.get('Content-Disposition') ?? '';
  const encoded = header.match(/filename\*=UTF-8''([^;]+)/i);
  const url = URL.createObjectURL(await res.blob());
  const link = Object.assign(window.document.createElement('a'), {
    href: url, download: encoded ? decodeURIComponent(encoded[1]) : `${document.title}.${format}`,
  });
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
