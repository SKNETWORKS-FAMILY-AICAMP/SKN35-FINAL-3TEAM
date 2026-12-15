# 프론트엔드

은행 직원용 에이전트 빌드 플랫폼 화면. Vite + React + TypeScript, shadcn/ui(Radix + Tailwind), TanStack Query, 워크플로 캔버스는 React Flow. 화면 배치는 피그마 시안을 따른다.

## 실행

백엔드(`backend/`)를 먼저 띄운다. 프론트는 항상 백엔드 API 에 붙는다 (목 데이터 없음).

```bash
cp .env.example .env
npm install
npm run dev
```

- 개발 서버는 `/api` 를 `API_PROXY_TARGET` 으로 넘긴다 (비우면 `http://127.0.0.1:8000`).
- 다른 주소의 API 를 직접 부르려면 `VITE_API_BASE_URL` 을 채운다 (비우면 같은 주소의 `/api`).

## 화면

| 경로 | 화면 |
| --- | --- |
| `/home` | 홈: 맡길 일 입력(새 에이전트 'AI로 생성'으로 넘김), 바로 가기, 추천 템플릿 |
| `/chat/:sessionId?` | 게시된 에이전트와 대화. 진행 상황(툴·서브에이전트·할 일)과 툴 승인 카드 |
| `/documents` | 내 문서함: 에이전트가 만든 내 문서 + 볼 수 있는 부서·직무·전사 문서, 묶음집 |
| `/approvals` | 승인함: 내가 결정할 / 내가 요청한 |
| `/shares` | 공유 요청: 팀장이 부서·전사 공유를 결정 |
| `/agents`, `/agents/:id` | 에이전트 목록(내·부서·전사)과 빌더: 프롬프트 → 모델 → 도구 → 지식 → 서브에이전트 → 미들웨어, 오른쪽 시험 대화·AI로 수정, 배포·공유 요청 |
| `/workflows`, `/workflows/:id` | 워크플로 목록과 편집기(목록·캔버스): 게시된 딥에이전트를 노드로 잇고 승인·분기·반복·대기·도구·알림 등을 넣어 배포·실행 |
| `/templates` | 추천 템플릿 |
| `/new` | 새 에이전트: AI로 생성 / 템플릿 / 쓸 수 있는 에이전트 복사 |
| `/memories` | 내 기억 (사용자 기억 미들웨어를 켠 에이전트가 쓰는 메모) |
| `/admin/dashboard` | 관리자 대시보드 (관리자 콘솔 첫 화면) |
| `/admin/shares`, `/admin/documents`, `/admin/templates` | 공유 요청 승인, 전사 문서, 추천 템플릿 |
| `/admin/mcp`, `/admin/policies`, `/admin/permissions` | MCP 서버, 정책 규칙, 화면 권한(역할 × 화면) |
| `/admin/audit` | 감사 로그 |

- 사용자 화면은 `/auth/me` 의 `screen_permissions`(역할별 화면 권한, 가장 엄한 값)에 따라 메뉴에서 빠지고 주소로 와도 막힌다. 정해지지 않은 화면은 막지 않는다. 버튼 같은 기능 키(점이 든 키)는 그 화면의 `write` 가 있어야 보인다.
- 관리자 콘솔(`/admin/*`)은 `is_admin` 일 때만 보인다.

## 파일

```
src/
  api/types.ts          API 요청·응답·스트림 이벤트 타입 (백엔드와의 약속)
  api/client.ts         엔드포인트 함수. 함수마다 메서드·경로를 주석으로 적었다. 서버 응답 모양이 화면과 다른 곳은 여기서 맞춘다
  api/hm-docs.ts        대시보드·전사 문서·내 문서함 API (타입과 함수를 같이 둠)
  api/hooks.ts          여러 화면이 같이 쓰는 조회 (me, catalog, 대기 승인 수, 화면 권한 useCan)
  providers/stream.tsx  스레드 이벤트(SSE) 구독
  app.tsx               화면 목록 (메뉴 묶음·이름·아이콘·주소) 과 라우트
  components/shell.tsx  앱 틀: 왼쪽 메뉴·위쪽 경로 줄(useCrumb)·다크 모드
  components/layout.tsx 페이지 머리말·불러오는 중 뼈대와 실패 시 다시 시도(QueryStatus)
  components/ui/        shadcn/ui 부품
  features/             화면에서 다시 쓰는 덩어리 (채팅 패널, 승인 카드, 빌더 단계, 에이전트·템플릿 카드, 워크플로 노드·단계 목록·설정 패널)
  pages/user, admin/    라우트 화면
  lib/theme.ts          라이트/다크 모드 (이 브라우저에 기억)
  index.css             색·글꼴·모서리 토큰 (라이트·다크)
  fonts/                Pretendard (OFL, 라이선스 동봉)
```

## API 약속

- 필드 이름은 DB 표(`backend/src/db/models.py`)와 같은 snake_case. 오류 응답 본문은 `{ "detail": "사용자에게 보일 문장" }`.
- 로그인은 쿠키(`POST /api/auth/login`). 모든 요청은 `credentials: 'include'`.
- 실행 시작(`POST /chat/sessions/:id/messages`, `POST /agents/:id/test-runs`, `POST /workflows/:id/runs`)은 바로 `202 { thread_id }` 를 돌려주고, 진행은 `GET /api/threads/:thread_id/events`(`text/event-stream`, 이벤트마다 `data: <StreamEvent JSON>`)로 받는다. 승인 후 이어지는 실행도 같은 스레드로 흐른다.
- 진행 스트림은 서버 프로세스 메모리에 있다. 서버를 다시 켜면 그 전 이벤트는 안 보인다 (대화·승인·실행 상태는 DB·체크포인터에 남는다).

## 서버에는 있는데 아직 화면에 없는 것

- 채팅 첨부 파일: `/api/attachments`, 메시지 보낼 때 `attachment_ids`
- 사내 메일·드라이브 계정 연결: `GET /api/connections`, `POST /api/connections/:provider/connect`
- 워크플로: 목록의 상태·단계 수·트리거·마지막 실행·소유자, 통계 `GET /api/workflows/stats`, 실행 기록 `GET /api/workflows/:id/runs`, 트리거(예약·메일·문서) `GET·PUT /api/workflows/:id/triggers`, 시험 실행 `POST /api/workflows/:id/test-runs`
- 관리자: 화면 역할 만들기 `POST /api/admin/screen-roles`, 사용자에게 역할 배정 `PUT·DELETE /api/admin/screen-roles/:role/users/:user_id`, 역할 목록 `GET /api/admin/roles`, 비밀번호 재설정 코드 `POST /api/admin/users/:id/password-reset` 과 재설정 `POST /api/auth/password-reset`, 관리자 로그인 `POST /api/auth/admin/login`, MCP 연결 기록 `GET /api/admin/mcp-servers/:id/history`
- 템플릿 미리보기 `POST /api/templates/:id/preview`, 내 에이전트를 템플릿으로 `POST /api/agents/:id/template`
- 정책 규칙의 `mode`(enforce·observe·mask), 화면 권한 키 `admin_knowledge`(전사 문서)

## 서버에 아직 없는 것

- 묶음집 `GET·POST /api/me/collections`, `PUT·DELETE /api/me/collections/:id`. 화면은 404 면 안내만 띄운다 (`api/hm-docs.ts`).
