# Agent Argus 화면별 API 연동

12/15 사용자 화면 PDF의 1~10쪽과 관리자 콘솔 PDF의 1~8쪽 기준. 각 PDF 뒤쪽의 반복 화면에도 동일한 API를 적용한다.

로그인 응답이 설정한 세션 쿠키를 API 요청에 포함한다. 브라우저에서 API가 별도 출처에 있다면 배포 환경의 프록시·쿠키 설정을 확인한다. 미로그인은 `401`, 관리자 권한 부족은 `403`, 조회할 수 없는 리소스는 경로에 따라 `404`, 현재 상태에서 수행할 수 없는 동작은 보통 `409`다. FastAPI 스키마는 `/docs`와 `/openapi.json`에서 확인한다.

## 사용자 화면

| PDF | 화면 동작 | API와 요청값 |
| --- | --- | --- |
| 1 | 로그인 및 프로필 | `POST /api/auth/login`에 `login_id`, `password`. 로그인 후 `GET /api/auth/me`. 로그아웃은 `POST /api/auth/logout`. |
| 2 | 홈 진입 및 통합 검색 | `GET /api/auth/me`, `GET /api/agents?q=...`, `GET /api/chat/sessions?q=...`, `GET /api/templates`, `GET /api/approvals`. 검색 결과는 에이전트와 대화 API를 함께 호출해서 표시한다. |
| 3 | 대화 검색·선택·전송 | `GET /api/chat/sessions?q=...`, `GET /api/chat/sessions/{id}/messages`. 새 대화는 `POST /api/chat/sessions`에 `agent_id`, 메시지 전송은 `POST /api/chat/sessions/{id}/messages`에 `text`. 응답의 `thread_id`로 `GET /api/threads/{thread_id}/events`를 구독한다. 대화의 `tools`는 메인·서브에이전트가 쓰는 도구 ID이며, 계정 연결이 필요한 도구를 대화 전에 알리는 데 쓴다. |
| 4 | 승인함 목록·상세·처리 | 실행 승인은 `GET /api/approvals?box=to_decide&status=pending`(`box=requested`는 내 요청, `status=done`은 처리 기록), `GET /api/approvals/{id}`, `POST /api/approvals/{id}/decision`에 `outcome`(`approved` 또는 `rejected`). 도구 승인의 `payload`에는 `arguments`, `effect`, `destructive`와 승인을 요청할 때 읽은 지금 상태 `preview`(`title`, `items`, `note`. 없으면 null)가 있다. 공유 요청은 `GET /api/share-requests?status=pending`, 결정은 `POST /api/share-requests/{id}/decision`에 불리언 `approved`와 선택 `comment`. 공유 목록의 `can_decide`로 처리 버튼을 표시한다. |
| 5 | 에이전트 목록·검색·상태·도구 필터 | `GET /api/agents?q=메일&status=published&tool=send_mail`. 필터는 모두 생략 가능하다. `personal`, `dept`, `company` 그룹 안의 개수가 각 탭의 현재 결과 건수다. |
| 6–7 | 에이전트 상세·구성·저장·배포·테스트 | `GET /api/agents/{id}` 및 `GET /api/catalog`. 저장은 `PATCH /api/agents/{id}`에 변경된 `name`, `description`, `draft_spec`. 생성은 `POST /api/agents`에 `name` 및 선택 `description`, `draft_spec`, `from_template_id` 또는 `from_agent_id`. AI 편집은 `POST /api/agents/draft-edit`에 `spec`, `instruction`. 배포는 `POST /api/agents/{id}/publish`에 선택 `note`. 초안 테스트는 `POST /api/agents/{id}/test-runs`에 `message`와 선택 `thread_id`, 결과는 SSE. 공유 신청은 `POST /api/agents/{id}/share-requests`에 `scope`(`dept` 또는 `company`)와 선택 `comment`. |
| 8 | 워크플로 목록·검색·상태·최근 실행 | `GET /api/workflows?q=...&status=published`. 상태는 `draft` 또는 `published`. 응답의 `last_run`에는 실행한 버전, 트리거, 상태, 시작·종료 시각이 들어간다. |
| 9 | 워크플로 상세·편집·배포·실행 | `POST /api/workflows`에 `name`, `GET /api/workflows/{id}`, `PUT /api/workflows/{id}`에 `name`, `draft_graph`. 배포는 `POST /api/workflows/{id}/releases`에 선택 `note`. 배포본 실행은 `POST /api/workflows/{id}/runs`에 `inputs` 객체를 보내고 응답의 `thread_id`로 SSE를 구독한다. 실행 이력은 `GET /api/workflows/{id}/runs?limit=20`. 실패·중단한 실행은 `error`에 직원에게 보일 이유가 온다. SSE의 `node` 이벤트는 에이전트가 도구를 부를 때 `activity`(도구 이름·첫 인자)를 같이 준다. |
| 10 | 템플릿 목록·선택·사용 | `GET /api/templates?q=...`, `GET /api/templates/{id}`. `ready`인 항목은 `POST /api/agents`에 `name`, `from_template_id`를 보내 개인 초안으로 시작한다. |

에이전트 목록은 배포본이 있으면 최신 배포본의 도구와 서브에이전트 수를 사용한다. 미배포 개인 에이전트는 소유자의 초안으로 표시한다. 목록의 `can_chat`이 참인 항목은 대화 생성에 전달할 수 있다. 수정 가능 여부와 버전 기록은 상세의 `can_edit`, `versions`를 사용한다.

```json
{
  "personal": [{
    "id": 12, "name": "메일 비서", "scope": "personal", "created_by": "E1001",
    "creator_id": 1, "creator_name": "김하늘", "description": "메일 요약",
    "latest_version_no": 2, "updated_at": "2026-12-15T00:30:00Z",
    "status": "published", "tools": ["search_mail"], "subagent_count": 0, "can_chat": true
  }],
  "dept": [],
  "company": []
}
```

## 관리자 콘솔

| PDF | 화면 동작 | API와 요청값 |
| --- | --- | --- |
| 1 | 관리자 로그인 | `POST /api/auth/admin/login`에 `login_id`, `password`. 관리자 역할을 확인한 후 세션을 발급한다. 프로필과 로그아웃은 공통 API를 사용한다. |
| 2 | 대시보드 | `GET /api/admin/dashboard?days=7`. 서울 날짜 기준으로 활성 계정 수, 기간 내 마지막 로그인으로 집계한 사용자 수, 일별 워크플로 실행 상태, 감사 정책 판단 집계, 실행·공유 승인 대기 건수를 반환한다. MCP 상태는 별도 MCP API를 사용한다. |
| 3 | 공유 요청 탭·설정 보기·결정 | `GET /api/share-requests?status=pending` 등. 설정 열기는 `GET /api/admin/share-requests/{id}`의 `submitted_spec`으로 제출한 배포 버전을 표시한다. 결정은 공통 `POST /api/share-requests/{id}/decision`. 기존 부서장 1차·관리자 전사 승인 절차와 지정 승인자 검사를 적용한다. |
| 4 | 추천 템플릿 목록·등록·수정 | `GET /api/admin/templates`, `POST /api/admin/templates`, `PUT /api/admin/templates/{id}`, `DELETE /api/admin/templates/{id}`. 등록·수정 본문은 `name`, `spec`, 선택 `description`, `example`, `enabled`. |
| 5 | 연결 상태 확인 | `GET /api/admin/mcp-servers`. Gmail·Drive·시장 데이터의 배포 설정을 기준으로 도구 목록과 응답 시간, `connected` / `unreachable` / `disabled` / `unconfigured` 상태를 반환한다. 재확인 버튼은 이 API를 다시 호출한다. |
| 6 | 정책 규칙 조회·필터·켜기/끄기 | `GET /api/admin/policy-rules?enabled=true`, `PATCH /api/admin/policy-rules/{rule_id}`에 `{"enabled":false}`. 실행 시 기존 정책 캐시 갱신 주기에 맞춰 반영된다. |
| 7 | 역할별 활성 인원 | `GET /api/admin/roles`. 역할별 활성 계정 수이며 여러 역할이 있는 계정은 역할별로 집계된다. |
| 8 | 감사 로그 검색·상세·CSV | `GET /api/admin/audit-logs?q=메일&from=2026-12-09&to=2026-12-15&limit=20`. 추가 필터는 `event_type`, `decision`, `tool_ok`, `user_id`, `tool_name`. `items`를 표시하고 `next_cursor`를 다음 조회의 `cursor`로 보낸다. 상세 패널은 선택 항목의 `arguments`, `context`, `rule_id`, `reason`을 사용한다. CSV는 같은 필터에 `export_csv=true`, 최대 31일·10,000행이다. |

## 추가 화면 동작

백엔드 디렉터리에서 `uv run alembic upgrade head`로 DB를 최신 리비전으로 올린다. 묶음집 테이블은 `0009`에서 추가된다.

| 동작 | API와 호출 계약 |
| --- | --- |
| 로그인 유지 | 두 로그인 API에 선택 `remember_me`. `true`는 7일, `false`는 브라우저 세션 쿠키와 8시간 서버 만료, 생략은 기존 8시간 쿠키를 사용한다. |
| 비밀번호 재설정 | 관리자가 `POST /api/admin/users/{user_id}/password-reset`으로 15분짜리 코드를 발급하고 본인 확인 후 전달한다. 사용자는 `POST /api/auth/password-reset`에 `{"token":"…","password":"…"}`을 보내면 기존 로그인 세션도 만료된다. 비밀번호는 12자 이상이다. |
| 비밀번호 변경 | 로그인한 본인이 `POST /api/auth/password`에 `{"current_password":"…","new_password":"…"}`을 보낸다. 지금 쓰는 세션만 남고 다른 세션은 만료된다. 지금 비밀번호를 계속 틀리면 로그인과 같은 한도로 잠긴다(429). |
| Gmail·Drive 계정 | `GET /api/connections`으로 본인의 연결 상태 확인. `POST /api/connections/{provider}/connect`의 `url`을 열어 조직 포털에서 연결한다. 서버 설정은 `ARGUS_GMAIL_CONNECTION_PORTAL`, `ARGUS_DRIVE_CONNECTION_PORTAL`이며 포털은 자체 로그인과 Google 승인을 처리해야 한다. 계정 상태 확인에는 업데이트된 Gmail·Drive MCP 서버가 필요하다. |
| 채팅 첨부 | `POST /api/attachments`에 멀티파트 `file`을 보내고 응답의 정수 `id`를 보관한다. `GET /api/attachments/{id}`에서 `ready`를 확인한 뒤 `POST /api/chat/sessions/{id}/messages` 본문에 `attachment_ids`를 최대 5개 보낸다. `partial`은 소유자가 `POST /api/attachments/{id}/accept-partial`로 확인할 수 있다. 파일당 20MB다. |
| 에이전트별 주간 활동 | `GET /api/agents`의 `weekly_runs`, `weekly_tests`. 현재 사용자 기준 최근 7일간 종료한 실행을 집계한다. 새 실행 기록부터 반영된다. |
| 공유 요청 알림 | 공유 요청을 만들면 지정 승인자에게 `share_request`, 승인·반려되면 요청자에게 `share_result` 알림을 PostgreSQL `notification`에 같은 트랜잭션으로 기록한다. 알림에서 `/shares?request_id=…`로 이동하며 마이그레이션 `0017`이 필요하다. |
| 자동 실행 결과 | `GET /api/workflows/auto-runs?limit=20&offset=0`: 예약·메일·문서로 저절로 돈 내 실행을 워크플로와 상관없이 최신순으로. `items`는 실행 요약에 `workflow_id`, `workflow_name`, `alert_id`(아직 안 본 결과의 알림, 봤거나 도는 중이면 null)를 더한 것이고 `total`, `unread`, `next_offset`, `enabled`(켜 둔 자동 실행이 있는지), `next`(가장 가까운 예약의 `workflow_id`, `workflow_name`, `at`)를 같이 준다. 저절로 돈 실행이 끝나면(완료·실패·반려) 만든 사람에게 `workflow` 알림이 가고 `GET /api/inbox/{alert_id}`로 열면 본 것이 된다. 결과 값은 `GET /api/workflows/{id}/runs/{run_id}`의 `result`(종료 단계가 내보낸 값), `reply`(에이전트의 마지막 답), `documents`(실행 중 문서함에 저장한 문서)로 읽는다. |
| 워크플로 목록 거르기 | `GET /api/workflows` 목록에는 활성 `triggers` 배열이 있으며 `trigger=manual`, `schedule`, `mail`, `document`로 필터링한다. |
| 초안·단일 단계 실행 | `POST /api/workflows/{id}/test-runs`에 `inputs`와 선택 `node_id`·`from_run_id`. `node_id`만 주면 시작과 그 단계만 돌고, `from_run_id`(내 지난 실행)를 같이 주면 앞 단계의 값과 문서 등급을 그 실행에서 이어받는다. 이때 `inputs`는 그 단계가 쓰는 것만 있으면 된다. 당시 초안을 기록하고 SSE에서 결과를 받는다. 기존 엔진이 실행 가능한 에이전트 노드에 적용한다. 도구·조건·독립 승인 노드는 기존 그래프 실행 제한을 따른다. 시험에서도 에이전트 도구 권한·승인 규칙이 적용된다. |
| 워크플로 트리거 | `GET /api/workflows/{id}/triggers`, `PUT /api/workflows/{id}/triggers/{kind}`. 공통으로 `enabled`, 고정 `inputs`를 받는다. `schedule`은 서울 시간 `time`(`HH:mm`), 선택 `weekdays`(`0` 월요일부터 `6` 일요일) 또는 `last_day_of_month`. `mail`은 만든 사람의 Gmail 받은편지함에 온 새 메일마다 실행하며 `sender`(주소에 들어갈 말)·`subject`(제목에 들어갈 말) 중 하나가 필수이고 Gmail 연결이 있어야 켤 수 있다. 에이전트가 보낸 메일은 건너뛴다. `document`는 만든 사람이 내 문서함에 올려 다 읽은 새 파일마다 실행하며 선택 `file_name`(파일 이름에 들어갈 말). `event_inputs`는 실행 입력 key마다 받은 것에서 넣을 값: 메일 `sender`·`subject`·`body`, 문서 `file`(문서 id)·`title`(파일 이름). 저장한 뒤(`since`)에 들어온 것만 보고 같은 메일·문서로 두 번 돌지 않는다. 응답의 `configuration.checked_at`·`notice`는 메일함을 마지막으로 확인한 때와 확인하지 못한 이유다. 확인 간격은 `config/workflow.yaml`의 `schedule_seconds`·`mail_seconds`. |
| 예약 알림·메일 도구 | 빌더 도구 목록에 `schedule_notification`, `schedule_mail`, `list_scheduled_actions`, `cancel_scheduled_action`이 포함된다. 알림은 지정한 분 뒤 또는 현재 에이전트·워크플로 실행이 끝날 때 직원 알림함에 전달된다. 완료 시에는 결과도 포함한다. 메일은 인증된 사용자의 Gmail과 발송 권한 정책을 사용하고 지정한 시각에 보낸다. 예약 목록에서 상태와 ID를 확인하고 대기 중인 예약을 취소한다. DB 마이그레이션 `0014`가 필요하다. |
| 템플릿 관리·미리 실행 | 관리자 등록·수정에 선택 `category`, `department_id`(null은 전사), `display_order`, `recommended`, `banner`. 사용자 목록에 `category` 필터와 `usage_count`가 추가된다. 미리 실행은 `POST /api/templates/{id}/preview`에 `message`, 응답의 스레드를 SSE로 구독한다. |
| 직원 템플릿 등록 | `POST /api/agents/{id}/template`으로 본인이 배포한 에이전트를 등록한다. 소속 부서 범위의 비활성 템플릿으로 생성되며 관리자가 활성화한다. |
| 관리자 실행 집계·내보내기 | `GET /api/admin/dashboard?days=7`의 `daily_agent_runs`, `daily_workflow_runs`, `executions`. `executions.previous_total`은 동일 길이의 직전 구간 종료 건수이며 `success_rate`는 완료 / (완료 + 실패). CSV는 같은 경로의 `export_csv=true`. 채팅·에이전트는 새 실행 기록부터 집계한다. |
| MCP 등록·상태 이력 | `GET /api/admin/mcp-servers/profiles`, `POST /api/admin/mcp-servers`에 `name`, `profile`. 프로필은 운영 설정의 `ARGUS_MCP_PROFILES` JSON 객체에서 이름을 MCP 환경변수 접두사로 연결한다. 사내 DB도 배포 설정에서 읽기 전용 MCP와 서비스 계정을 준비한 뒤 같은 API로 등록한다. 재연결은 `POST /api/admin/mcp-servers/{id}/reconnect`, 최근 기록은 `GET /api/admin/mcp-servers/{id}/history`. |
| 화면 권한 설정 | `GET /api/admin/screen-roles`, `POST`는 `name`(`screen_`으로 시작), `permissions` 객체. 변경은 `PUT /api/admin/screen-roles/{role}`, 할당과 해제는 `PUT`·`DELETE /api/admin/screen-roles/{role}/users/{user_id}`. 값은 `read`, `write`, `none`. 다중 역할에는 가장 제한적인 설정이 적용된다. 대시보드·정책 규칙·감사 로그의 GET 경로는 명시적인 읽기 권한이 있는 직원도 볼 수 있다. 관리자 쓰기에는 기본 관리자 역할이 필요하다. 내 화면 권한은 `GET /api/auth/me`의 `screen_permissions`에 포함된다. |
| 정책 규칙 등록·편집 | `POST /api/admin/policy-rules`는 `policy_rule_id` 포함, `PUT /api/admin/policy-rules/{rule_id}`는 전체 설정. `priority`, `tool`, `decision`, 선택 `mode`, `roles`, `conditions`, `reason`, `enabled`. `observe`는 일치 시 판단을 기록하고 집행 규칙은 그대로 적용한다. `mask`는 해당 도구의 응답 내용과 첨부 데이터를 가린다. |

### 내 문서함

에이전트가 저장한 양식 문서와 시장 보고서를 기존 저장소에서 조회한다. 채팅 도구가 반환하는 `document_id`를 상세와 다운로드에 그대로 사용한다. 모든 호출은 로그인 세션과 문서 소유권을 확인한다.

| 동작 | API와 호출 계약 |
| --- | --- |
| 목록 열기·검색 | `GET /api/documents?q=보고서&kind=market_report&limit=20&offset=0`. 필터는 선택이며 `kind` 예시는 `form`, `market_report`. `items`에는 문서 ID, 분류, 제목, 작성 시각, 고객정보 포함 표시가 실리고, `total`과 `next_offset`으로 목록을 이어서 읽는다. |
| 항목 열기 | `GET /api/documents/{document_id}`. `document.blocks`에 제목·본문·목록·표 등이 구조화되어 있다. |
| 다운로드 | `GET /api/documents/{document_id}/download?format=pdf` 또는 `format=docx`. 성공한 다운로드는 기존 저장소에 기록된다. 한국어 PDF 글꼴을 자동으로 찾지 못하는 서버는 `ARGUS_DOCUMENT_PDF_FONT`에 글꼴 경로를 설정한다. |
| 내 문서 삭제 | `DELETE /api/documents/{document_id}`. 성공하면 `204`, 남의 문서나 없는 문서는 `404`. |
| 묶음집 목록 | `GET /api/me/collections`. 각 묶음집의 `id`, `name`, `description`, `item_keys`, `updated_at`을 반환한다. 삭제됐거나 이용 권한이 사라진 문서는 목록의 `item_keys`에서 제외한다. |
| 묶음집 저장·삭제 | `POST /api/me/collections` 또는 `PUT /api/me/collections/{id}`에 `name`, 선택 `description`, `item_keys` 배열을 보낸다. 키는 `generated:{document_id}` 또는 `knowledge:{id}` 형식이다. 내 문서이거나 읽을 수 있는 사내 문서만 저장할 수 있다. `DELETE /api/me/collections/{id}`가 성공하면 `204`이며 담았던 문서 자체는 보존된다. |

### 관리자 문서 관리함

관리자가 등록한 사내 지식 문서의 현재 버전과 적재 상태를 관리한다. 개인 첨부와 에이전트가 만든 내 문서함 문서는 이 목록에 포함하지 않는다. 화면 권한 키는 `admin_knowledge`다.

| 동작 | API와 호출 계약 |
| --- | --- |
| 목록·검색 | `GET /api/admin/knowledge/documents`. 선택 필터는 `q`(제목·파일명), `category`, `scope`, `status`, `enabled`, `limit`, `before_id`. 다음 페이지 요청에는 응답의 `next_before_id`를 보낸다. |
| 등록·파싱 요청 | `POST /api/admin/knowledge/documents`. 멀티파트에 `file`, `scope`, `security_grade`, `category`, 선택 `title`, `domain`을 보낸다. 직무 공개에는 `domain`이 필수다. `202` 응답의 `id`로 상태를 조회한다. |
| 상태·누락 페이지 | `GET /api/admin/knowledge/documents/{id}`. 문서 상태는 `processing`, `ready`, `partial`, `failed`. `parsing`에는 작업 상태, 시도 횟수, 페이지 수, 누락 페이지, 오류와 종료 시각이 들어간다. |
| 재파싱·부분 완료 확인 | 실패하거나 부분 완료한 문서는 `POST /api/admin/knowledge/documents/{id}/retry`로 다시 대기열에 넣는다. 누락 페이지를 검토한 관리자는 `POST /api/admin/knowledge/documents/{id}/accept-partial`로 읽힌 부분의 검색 사용을 승인할 수 있다. |
| 원본·파싱 JSON 다운로드 | `GET /api/admin/knowledge/documents/{id}/files/original` 또는 `/files/parsed`. 문서의 보안 등급을 충족하는 관리자에게 허용한다. |
| 검색 사용 설정 | `PATCH /api/admin/knowledge/documents/{id}`에 `{"enabled":false}` 또는 `true`. 사용을 끄면 문서 검색에서 제외되고 원본·파싱 결과는 보존한다. |

등록과 재파싱은 기존 DB 대기열을 사용한다. 사내 문서를 처리하려면 서버에서 기존 적재 워커 `uv run python -m app.ingest_worker --only library`와 임베딩 설정이 동작해야 한다. 완전히 파싱된 활성 문서는 기존 사내 지식 검색에 포함된다.

### 대화·워크플로 정리 및 알림함

| 동작 | API와 호출 계약 |
| --- | --- |
| 대화 멈추기·삭제 | `POST /api/chat/sessions/{id}/stop`으로 현재 메시지 실행을 멈춘다. `DELETE /api/chat/sessions/{id}`로 본인 대화와 체크포인트를 삭제한다. 실행 중 삭제는 `409`. |
| 워크플로 실행 멈추기 | `POST /api/workflows/{id}/runs/{run_id}/stop`은 대기열·실행·승인 대기 상태를 `cancelled`로 전환한다. 실행을 멈추면 이미 완료된 외부 작업의 결과는 유지된다. |
| 워크플로 삭제 | `DELETE /api/workflows/{id}`는 본인 워크플로의 버전과 실행 기록을 삭제한다. 진행 중인 실행이 있으면 `409`. |
| 알림함 | `GET /api/inbox`는 목록, `GET /api/inbox/unread-count`는 `{"unread":N}`을 반환한다. `GET /api/inbox/{alert_id}`는 본인 알림을 열고 읽음 처리하며, `DELETE`는 본인 알림만 삭제한다. 기존 로컬 알림의 ID는 `local:` 접두사와 함께 반환된다. |

### 운영 연동이 필요한 부분

- 브라우저 계정 승인과 토큰 발급은 조직 포털 또는 기존 MCP의 계정 등록 명령에서 처리한다. 플랫폼 API는 아이디 입력만으로 외부 계정을 연결하지 않는다.
- Gmail·문서 시스템에서 이벤트 발행 URL, 출처 ID, 공유 토큰을 설정해야 실제 메일 도착과 문서 변경이 연결된다. 저장소에 제공 시스템의 운영 계정이나 배포 설정은 포함되어 있지 않다.
- MCP 이력은 연결 확인을 실행한 시점의 상태다. 사내 DB MCP 서버 자체와 서비스 계정은 배포 환경에 있어야 한다.
- 이미 저장된 채팅의 과거 실행 성공 여부는 역산하지 않는다. 추가된 실행 이벤트부터 집계한다.
