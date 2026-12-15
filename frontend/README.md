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
| `/new` | 만들기 시작: AI로 생성 / 워크플로로 잇기(바로 만들어 캔버스로) / 템플릿(관리자 추천 템플릿 또는 공개된 에이전트 복사) |
| `/chat/:sessionId?` | 게시된 에이전트와 대화. 진행 상황(툴·서브에이전트·할 일)과 툴 승인 카드 |
| `/agents` | 내가 만든 / 쓸 수 있는 딥에이전트 |
| `/agents/:id?step=` | 단계형 빌더: 프롬프트 → 모델(파라미터) → 도구(사내·MCP, 실행 전 승인) → 지식(RAG 문서) → 서브에이전트 → 미들웨어 → 테스트·배포. 오른쪽에 미리보기와 AI로 수정 |
| `/workflows`, `/workflows/:id?view=` | 워크플로 편집기: 목록과 캔버스 토글. 시작·종료, 에이전트(버전 고정), 흐름 제어(사람 승인·조건 분기·다중 분기·병렬/합치기·반복·대기), 도구·변수 설정·하위 워크플로·알림, 메모 노드. 실행 취소·복사·복제·자동 정렬·오른쪽 클릭 메뉴, 빈 워크플로에서 AI로 초안 생성, 배포·실행 |
| `/approvals` | 승인 대기함: 내가 결정할 / 내가 요청한 |
| `/admin/shares`, `/admin/templates`, `/admin/mcp` | 관리자: 공유 요청 승인, 추천 템플릿, MCP 서버 (`me.is_admin` 일 때만 보임) |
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
  features/           화면에서 다시 쓰는 덩어리 (채팅 패널, 승인 카드, 빌더 단계, 워크플로 노드 종류·단계 목록·설정 패널)
  pages/user, admin/  라우트 화면
  mocks/              목 데이터와 핸들러
  lib/theme.ts        라이트/다크 모드 (이 브라우저에 기억)
  index.css           색·글꼴·모서리 토큰 (라이트·다크)
  fonts/              Pretendard (OFL, 라이선스 동봉)
```

## 실서버 연결 상태 (`VITE_USE_MOCK=false`)

이어 붙인 것: 로그인·내 정보·로그아웃, 에이전트 목록(범위별)·상세·만들기·저장·배포, 작업 채팅(대화 목록·메시지·스트림), 승인 대기함(결정하면 멈춘 실행을 이어 감), 워크플로(저장·배포·실행·진행 스트림), 공유 요청·결정(`/shares`), 카탈로그, 정책 규칙 보기, 감사 로그, 사용자 검색(관리자). 실서버 응답 모양이 다른 곳은 `src/api/client.ts` 에서 화면 모양으로 바꾼다.

실서버에서 아직 안 되는 것:
- 워크플로는 **시작 → 에이전트 → … → 종료 순서로 잇기만** 돈다 (메모는 무시). 조건·분기·승인 노드·반복·도구·알림 등이 있으면 배포·실행할 때 422 로 어떤 노드가 문제인지 알려 준다. 에이전트 노드의 `task` 문구는 아직 안 쓰고 앞 단계 답을 그대로 넘긴다. 실행 입력은 첫 에이전트에게 한 덩어리 글로 들어간다.
- 답은 끝난 뒤 한 번에 온다 (글자 단위 스트리밍·도구 단계 표시 없음). 워크플로 노드는 끝난 것만 알린다.
- 진행 스트림은 서버 프로세스 메모리에 있다. 워커를 여럿 띄우거나 서버를 다시 켜면 그 전 이벤트는 안 보인다 (대화 내용·승인·실행 상태는 DB·체크포인터에 남는다).
- AI로 워크플로 초안 만들기, 화면 권한, MCP 서버, 지식 문서, 정책 규칙 고치기는 목업에서만 (실서버에선 숨긴다).
- 에이전트 만들기 세 갈래(AI로 생성·템플릿·공개 에이전트 복사)와 빌더의 'AI로 수정', 추천 템플릿 관리는 실서버에서도 된다. 빌더 오른쪽 시험 대화는 배포 전 초안으로 돌고(`POST /api/agents/:id/test-runs`), 대화 목록에는 남지 않는다. 시험 중 승인 대기는 서버를 다시 켜면 이어 갈 수 없다.
- 사용자 기억: 빌더 미들웨어 단계에서 '사용자 기억'을 켠 에이전트는 대화 중에 직원별 메모(공통 `/memories/me.md`, 이 에이전트 `/memories/agent.md`)를 읽고 고친다. 직원은 오른쪽 위 내 이름 → '내 기억'(`/memories`)에서 보고 고치고 지운다. 시험 대화는 읽기만, 워크플로는 안 쓴다. 개인정보가 든 메모는 저장되지 않는다(422). DB 에 `user_memory` 표(마이그레이션 0004)가 있어야 한다. 설정은 `backend/config/middleware.yaml` 의 `memory`. 템플릿은 DB 에 `agent_template` 표(마이그레이션 0003)가 있어야 한다. AI 초안을 짜는 모델과 지시문은 `backend/config/agent_draft.yaml`.

## 백엔드에 바라는 것

API 모양은 `src/api/types.ts` 와 `src/api/client.ts` 가 기준이다. 필드 이름은 DB 표(`backend/src/db/models.py`)와 같은 snake_case.

- **카탈로그** `GET /api/catalog`: 빌더에서 고를 모델·툴·서브에이전트·미들웨어. `config/models.yaml`, `tools.yaml`, `subagents.yaml`, `middleware.yaml` 의 `selectable` 을 그대로 내려 준다. 툴의 `needs_approval` 은 `approval_required_effects` 로 정한다. 비밀값·주소는 내려 주지 않는다.
- **스펙** `AgentSpec` 은 `agents/deep/builder.py` 의 `AgentSpec` 과 같다. 단 `subagents` 는 기본 서브에이전트 id 목록이고, `middleware` 는 `{ key, params }` (`MiddlewareChoice`).
- **실행 시작** (`POST /chat/sessions/:id/messages`, `POST /agents/:id/test-runs`, `POST /workflows/:id/runs`) 은 바로 `202 { thread_id }` 를 돌려주고, 진행은 `GET /api/threads/:thread_id/events` 로 받는다.
- **스트림** `GET /api/threads/:thread_id/events` 는 `text/event-stream`. 이벤트마다 `data: <StreamEvent JSON>` 한 줄. 화면은 `fetch` 로 읽으므로 다른 요청과 같은 쿠키 인증을 쓴다.
  - 연결보다 먼저 일어난 이벤트(시작 직후)가 빠지지 않게, 연결하면 지금 돌고 있는 실행의 이벤트를 처음부터 다시 보내 주거나 연결될 때까지 모아 두었다가 보내 줘야 한다.
  - 승인 대기로 멈춘 실행이 승인 후 이어지면 같은 스레드로 `run_started` 부터 다시 흘려보낸다. 다른 사람이 승인해도 마찬가지.
- **승인** `POST /api/approvals/:id/decision` 은 승인자(비었으면 요청자 본인)만 할 수 있다. 아니면 403. 이미 결정된 건은 409.
- **워크플로 그래프** `WorkflowGraph` 가 `workflow.draft_graph`, `workflow_release.graph` 에 저장할 모양이다. 노드 종류와 데이터 모양은 `types.ts` 의 `WorkflowNode` (아래 '워크플로 노드' 참고). 조건 연산자는 정책 규칙과 같은 `eq/ne/gt/gte/lt/lte/in/not_in/contains`. 노드 사이 값은 `outputs` 의 구조화 출력(짧은 값)과 `type: file`(공유 파일 경로)을 섞어 쓰고, `{{input.key}}`, `{{노드id.key}}` 로 참조한다.
- **오류** 응답 본문은 `{ "detail": "사용자에게 보일 문장" }`.

### 만들기 화면 (시안 C) 에서 더 바라는 것
- `POST /api/workflows/draft-from-text` 에 `model_id`(초안 짜는 모델, 없으면 default_model) 를 받아 주세요.

### 화면 권한·도구 설명 (지금은 목업)
- **화면 권한** `GET /api/page-permissions` → `{ "chat": true, "chat.send": false, ... }` (지금 사용자 등급 기준). 관리: `GET /api/admin/page-permissions` → `{ grades, items: [{ key, page, label, grades }] }`, `PUT /api/admin/page-permissions/:key { grades }`. 이것도 표가 아직 없어요. 키 목록과 기본값은 `src/mocks/data.ts` 의 `pagePermissions` 를 보세요. 화면은 숨기기만 하니 API 도 같은 키로 막아 주세요.
- **도구 묶음·설명**: 카탈로그 툴에 `category`(업무 분류), `description`(한 줄 설명) 을 내려 주시면 빌더 도구 단계에서 검색·묶음으로 보여요. 없으면 '기타'로 묶여요 (tools.yaml 은 툴 담당과 맞출 것).

### 모델 파라미터·MCP·지식·도구별 승인 (지금은 목업)
화면 용어는 업계 용어로 맞췄다 (노드·프롬프트·서브에이전트·미들웨어·배포·사람 승인·조건 분기). API 필드 이름은 그대로.
- **AgentSpec 에 더할 것** (모두 선택): `model_params { temperature, max_tokens, reasoning_effort }` (바꾼 값만), `knowledge: doc.id[]` (agent_knowledge 로 저장해도 되고 버전에 같이 굳혀도 돼요. 문서 검색 도구가 이 안에서만 찾게), `interrupt_on: 도구 id[]` (실행 전 승인을 받을 읽기 도구. 쓰기·발송은 지금처럼 늘 승인).
- **카탈로그에 더할 것**: 모델 `params`(조정할 수 있는 값의 범위·기본값, models.yaml), 도구 `mcp_server`(MCP 서버 id, 내장이면 null)·`uses_knowledge`(고정 문서 안에서 찾는 도구), 최상위 `mcp_servers [{ id, label, status, tool_count }]`.
- **문서** `GET /api/documents?q=` → `KnowledgeDoc[]` (doc 표: id·title·category·security_grade·소유 부서·updated_at). 사용자 권한·등급으로 걸러 주세요.
- **MCP 서버 관리** `GET/POST /api/admin/mcp-servers`, `PUT/DELETE /api/admin/mcp-servers/:id`, `POST /api/admin/mcp-servers/:id/refresh`. 지금 `tools.yaml` 의 `mcp_servers` 와 `EXTRA_MCP_URLS` 를 DB 로 옮기는 셈이에요. 토큰은 값 대신 환경변수 이름(`token_env`)만 주고받아요. 도구별 효과(read/write/send)·켜기를 관리자가 고칠 수 있게 해 주세요 (extra_mcp.py 의 이름 짐작을 덮어씀). 툴 담당과 맞출 것.

### 워크플로 노드 (지금은 목업 실행)
다른 워크플로 빌더(Dify·n8n·OpenAI Agent Builder)에 있는 노드를 맞췄다. 분기는 모두 규칙으로만 판단한다 (모델 판단 분기 없음). 실행 엔진(LangGraph 바깥 그래프)이 아래를 돌려 주세요. 목업 동작은 `src/mocks/handlers.ts` 의 `playWorkflow`.
- **시작** `start`: 워크플로마다 하나. `trigger` = `manual` / `chat` / `schedule { cron }` (workflow_run.trigger 와 같은 셋). 예약은 배포 버전으로 돌려 주세요. 입력 변수는 지금처럼 `graph.inputs`. 시작 노드가 없는 예전 그래프는 화면이 시작 노드를 붙여 읽어요.
- **종료** `end { outputs: [{ key, value }] }`: 실행 결과. 갈래마다 따로 둘 수 있어요. 하위 워크플로로 불리면 이 값을 `result` 로 돌려줘요.
- **갈래** 선의 `branch` 가 나가는 갈래예요: 조건 `true/false`, 다중 분기 `case id`·`default`, 사람 승인 `approved/rejected`. 승인에 반려 갈래가 없으면 반려 때 실행을 멈춰요. `approval.timeout_hours` 가 지나면 반려로 처리해 주세요.
- **다중 분기** `switch { attr, cases: [{ id, op, value }] }`: 위에서부터 처음 맞는 case, 없으면 `default`.
- **병렬** `parallel` 뒤 갈래를 동시에, **합치기** `merge { wait: all|any }` 로 모아요.
- **반복** `loop { items, agent_id, version_no, task, concurrency, outputs }`: 목록 값(`items` 경로)의 항목마다 에이전트를 돌리고 `{{item}}` 에 항목을 넣어요. 결과는 `results`(목록)·`count`.
- **대기** `wait { mode: duration, minutes } | { mode: until, until }`: 체크포인터로 멈췄다가 이어 가 주세요.
- **도구** `tool { tool_id, args: [{ key, value }] }`: 모델 없이 도구 하나를 바로 불러요. 권한 미들웨어(정책·승인)를 그대로 거쳐 주세요. 도구 인자 스키마를 카탈로그에 내려 주면 칸을 자동으로 채울 수 있어요 (툴 담당과 맞출 것).
- **변수 설정** `transform { assignments: [{ key, type, value }] }`: 템플릿으로 값을 만들어요.
- **하위 워크플로** `subworkflow { workflow_id, release_no, inputs }`: 배포된 다른 워크플로를 버전 고정으로 불러요. 자기 자신을 부르는 순환은 배포할 때 막아 주세요.
- **알림** `notify { channel: inbox|mail, to_user_ids, title, message }`: 받는 사람이 비면 실행한 사람. 메일은 발송이라 정책을 거쳐요. 알림함은 아직 API 가 없어요 (승인 알림과 같은 곳이면 좋아요).
- **메모** `note { text }`: 화면용. 실행에서 무시해 주세요.
- **실패 처리**: 에이전트·반복·도구·하위 워크플로에 `retry`(다시 할 횟수)·`on_error: stop|continue`.
