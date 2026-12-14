# 프론트엔드

은행 직원용 에이전트 빌드 플랫폼 화면. Vite + React + TypeScript, shadcn/ui(Radix + Tailwind), TanStack Query, 워크플로 캔버스는 React Flow.

## 실행

```bash
cp .env.example .env   # VITE_USE_MOCK=true 면 백엔드 없이 목 데이터로 돈다
npm install
npm run dev
```

- 목을 끄고 로컬 백엔드에 붙이려면 `.env` 에서 `VITE_USE_MOCK=false`, `API_PROXY_TARGET=http://<백엔드 주소>` 로 둔다. 개발 서버가 `/api` 를 그 주소로 넘긴다.
- 목은 서비스 워커 없이 브라우저 `fetch` 를 가로채서 답한다 (`src/mocks/`). 백엔드가 생기면 이 폴더는 지워도 된다.

## 화면

틀과 색은 이전 프론트(Agent Argus)를 따른다: 왼쪽 묶음 메뉴(접으면 아이콘만) + 위쪽 경로·승인 알림·다크 모드 줄, Pretendard, 얇은 선과 차분한 파랑. 관리자 화면은 메뉴 아래 '관리자 콘솔'로 들어가면 메뉴 묶음이 통째로 바뀐다.

| 경로 | 화면 |
| --- | --- |
| `/new` | 만들기 시작: 말로 설명하기 / 워크플로로 잇기 / 템플릿(관리자 추천 템플릿 또는 공개된 에이전트 복사) |
| `/chat/:sessionId?` | 게시된 에이전트와 대화. 진행 상황(툴·서브에이전트·할 일)과 툴 승인 카드 |
| `/agents` | 내가 만든 / 쓸 수 있는 딥에이전트 |
| `/agents/:id?step=` | 단계형 빌더: 역할 → 두뇌(모델) → 도구 → 팀원(서브에이전트) → 안전장치 → 시험·게시. 오른쪽에 미리보기와 말로 고치기 |
| `/workflows`, `/workflows/:id` | 워크플로 편집기: 단계 목록(기본)과 캔버스 토글. 게시된 딥에이전트(버전 고정)·승인 칸·조건 칸을 잇기, 말로 초안(모델 선택), 게시·실행 |
| `/approvals` | 승인 대기함: 내가 결정할 / 내가 요청한 |
| `/admin/shares`, `/admin/templates` | 관리자: 공유 요청 승인, 추천 템플릿 (`me.is_admin` 일 때만 보임) |
| `/admin/permissions`, `/admin/policies`, `/admin/audit` | 관리자: 화면 권한(등급 × 화면·기능), 정책 규칙, 감사 로그 |

사용자 화면은 화면 권한(`GET /api/page-permissions`)에 따라 메뉴에서 빠지고, 주소로 와도 막힌다. 버튼(보내기·게시·공유 요청·실행 등)도 같은 권한 키로 숨긴다. 상세 화면은 경로 줄 끝에 에이전트·워크플로·대화 이름을 붙인다.

## 파일

```
src/
  api/types.ts        API 요청·응답·스트림 이벤트 타입 (백엔드와의 약속)
  api/client.ts       엔드포인트 함수. 함수마다 메서드·경로를 주석으로 적었다
  api/hooks.ts        여러 화면이 같이 쓰는 조회 (me, catalog, 대기 승인 수, 화면 권한 useCan)
  providers/stream.tsx 스레드 이벤트(SSE) 구독
  app.tsx             화면 목록 (메뉴 묶음·이름·아이콘·주소) 과 라우트
  components/shell.tsx 앱 틀: 왼쪽 메뉴·위쪽 경로 줄(useCrumb)·다크 모드
  components/layout.tsx 페이지 머리말·카드·불러오는 중 뼈대와 실패 시 다시 시도(QueryStatus)
  components/ui/      shadcn/ui 부품 (크기·선은 이전 프론트에 맞춤)
  features/           화면에서 다시 쓰는 덩어리 (채팅 패널, 승인 카드, 빌더 단계, 워크플로 단계 목록·칸·설정 패널)
  pages/user, admin/  라우트 화면
  mocks/              목 데이터와 핸들러
  lib/theme.ts        라이트/다크 모드 (이 브라우저에 기억)
  index.css           색·글꼴·모서리 토큰 (라이트·다크)
  fonts/              Pretendard (OFL, 라이선스 동봉)
```

## 백엔드에 바라는 것

API 모양은 `src/api/types.ts` 와 `src/api/client.ts` 가 기준이다. 필드 이름은 DB 표(`backend/src/db/models.py`)와 같은 snake_case.

- **카탈로그** `GET /api/catalog`: 빌더에서 고를 모델·툴·서브에이전트·미들웨어. `config/models.yaml`, `tools.yaml`, `subagents.yaml`, `middleware.yaml` 의 `selectable` 을 그대로 내려 준다. 툴의 `needs_approval` 은 `approval_required_effects` 로 정한다. 비밀값·주소는 내려 주지 않는다.
- **스펙** `AgentSpec` 은 `agents/deep/builder.py` 의 `AgentSpec` 과 같다. 단 `subagents` 는 기본 서브에이전트 id 목록이고, `middleware` 는 `{ key, params }` (`MiddlewareChoice`).
- **실행 시작** (`POST /chat/sessions/:id/messages`, `POST /agents/:id/test-runs`, `POST /workflows/:id/runs`) 은 바로 `202 { thread_id }` 를 돌려주고, 진행은 `GET /api/threads/:thread_id/events` 로 받는다.
- **스트림** `GET /api/threads/:thread_id/events` 는 `text/event-stream`. 이벤트마다 `data: <StreamEvent JSON>` 한 줄. 화면은 `fetch` 로 읽으므로 다른 요청과 같은 쿠키 인증을 쓴다.
  - 연결보다 먼저 일어난 이벤트(시작 직후)가 빠지지 않게, 연결하면 지금 돌고 있는 실행의 이벤트를 처음부터 다시 보내 주거나 연결될 때까지 모아 두었다가 보내 줘야 한다.
  - 승인 대기로 멈춘 실행이 승인 후 이어지면 같은 스레드로 `run_started` 부터 다시 흘려보낸다. 다른 사람이 승인해도 마찬가지.
- **승인** `POST /api/approvals/:id/decision` 은 승인자(비었으면 요청자 본인)만 할 수 있다. 아니면 403. 이미 결정된 건은 409.
- **워크플로 그래프** `WorkflowGraph` 가 `workflow.draft_graph`, `workflow_release.graph` 에 저장할 모양이다. 칸은 `agent`(agent_id + version_no 고정), `approval`, `condition` 세 가지. 조건 연산자는 정책 규칙과 같은 `eq/ne/gt/gte/lt/lte/in/not_in/contains`. 칸 사이 값은 `outputs` 의 구조화 출력(짧은 값)과 `type: file`(공유 파일 경로)을 섞어 쓰고, `{{input.key}}`, `{{칸id.key}}` 로 참조한다.
- **오류** 응답 본문은 `{ "detail": "사용자에게 보일 문장" }`.

### 만들기 화면 (시안 C) 에서 더 바라는 것
- `POST /api/agents` 에 `draft_spec`(말로 설명해 받은 초안) · `from_template_id`(추천 템플릿 spec 복사) · `from_agent_id`(공개된 에이전트의 최신 게시 버전 spec 복사) 를 받아 주세요.
- `POST /api/agents/draft-edit` 는 빈 spec + 설명으로도 불려요 (새로 만들기). 지시문·모델·툴·서브에이전트를 채워 주세요.
- `POST /api/workflows/draft-from-text` 에 `model_id`(초안 짜는 모델, 없으면 default_model) 를 받아 주세요.

### 추천 템플릿·화면 권한·도구 설명 (지금은 목업)
- **추천 템플릿** `AgentTemplate`: `GET /api/templates`(켠 것만) · `GET/POST /api/admin/templates` · `PUT/DELETE /api/admin/templates/:id`. 저장할 표가 아직 없어요 (이름·설명·예시 요청·spec·켜기). `ready` 는 서버가 spec 의 모델·툴·서브에이전트가 지금 카탈로그에 다 있는지로 계산해 주세요. 준비 중인 템플릿으로 만들기 요청은 409.
- **화면 권한** `GET /api/page-permissions` → `{ "chat": true, "chat.send": false, ... }` (지금 사용자 등급 기준). 관리: `GET /api/admin/page-permissions` → `{ grades, items: [{ key, page, label, grades }] }`, `PUT /api/admin/page-permissions/:key { grades }`. 이것도 표가 아직 없어요. 키 목록과 기본값은 `src/mocks/data.ts` 의 `pagePermissions` 를 보세요. 화면은 숨기기만 하니 API 도 같은 키로 막아 주세요.
- **도구 묶음·설명**: 카탈로그 툴에 `category`(업무 분류), `description`(한 줄 설명) 을 내려 주시면 빌더 도구 단계에서 검색·묶음으로 보여요. 없으면 '기타'로 묶여요 (tools.yaml 은 툴 담당과 맞출 것).
