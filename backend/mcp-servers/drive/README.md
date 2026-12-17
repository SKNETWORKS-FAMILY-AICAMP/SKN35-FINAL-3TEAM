# Drive MCP 서버 (읽기 전용)

직원 개인 Google 계정으로 볼 수 있는 Drive 파일을 에이전트가 검색·읽는다. 파일 내용은 저장하지 않는다(DB·벡터 DB 모두).
어떤 파일이 보이는지는 **Google Drive 의 공유 권한**이 정한다. 플랫폼은 로그인 사용자의 토큰을 고를 뿐이다.

| 도구 | 하는 일 |
|---|---|
| `search_drive` | 파일 이름·본문 검색 (검색어를 비우면 최근 파일) |
| `list_drive_files` | 폴더 ID 를 비우면 "나에게 공유된 항목", 넣으면 폴더 안 목록 |
| `read_drive_file` | Google 문서·시트·슬라이드, 텍스트 파일 본문 (최대 20,000자) |
| `download_drive_file` | 올린 파일(PDF·docx·xlsx·HWP 등) 원본. **플랫폼 전용**, LLM 도구 목록에는 없다 |

올린 파일은 플랫폼의 `read_drive_file` 이 `download_drive_file` 로 원본을 받아 첨부 문서(`parse_doc`)와 같은 사내 파서로 읽는다.
원본·파싱 결과는 저장하지 않는다 (이어 읽기도 매번 다시 받고 다시 파싱). PDF 는 플랫폼 `.env` 의 `PARSER_MODELS_DIR` 이 있어야 한다.
Google 형식 시트는 Google 이 CSV 로 내보내서 첫 번째 시트만 나온다. 만들기·수정·삭제·공유 변경은 없다.

## 1. 가상 모드 (Google 설정 없이)

`.env` 에 `GDRIVE_MCP_URL=http://127.0.0.1:8003/mcp` 를 넣고 `GDRIVE_ADAPTER=fake` 로 바꾼 뒤:

```powershell
uv run --env-file .env --package drive-mcp drive-mcp
```

FastAPI 를 다시 시작한다. 가상 사번: E1001(공통·영업·개발), E1002(공통·인사), E2001(공통).
가상 모드는 연결 흐름 확인용이며 Google 의 실제 권한 동작을 증명하지 않는다.

## 2. 실제 계정 (개인 Gmail)

1. Google Cloud Console 에서 프로젝트 선택 (Gmail 에 쓰던 프로젝트를 써도 된다).
2. **API 및 서비스 → 라이브러리 → Google Drive API → 사용**.
3. **Google 인증 플랫폼**: 대상은 "외부", 게시 상태는 "테스트". **테스트 사용자**에 쓸 Gmail 주소를 추가.
4. **데이터 액세스** 에 `https://www.googleapis.com/auth/drive.readonly` 범위를 추가.
5. OAuth 클라이언트(데스크톱 앱) JSON 을 `mcp-servers/drive/.secrets/credentials.json` 에 둔다.
   Gmail 과 같은 클라이언트를 쓰면 `.env` 의 `GDRIVE_CREDENTIALS_FILE` 로 Gmail 파일 경로를 지정한다.
6. `.env` 설정: `GDRIVE_ADAPTER=google`, `GDRIVE_MCP_URL=http://127.0.0.1:8003/mcp`, `GDRIVE_MCP_TOKEN=<임의의 긴 문자열>`.
7. 직원별 계정 연결 (브라우저에서 본인 계정으로 로그인):

```powershell
uv run --env-file .env --package drive-mcp drive-mcp-auth --user E1001
```

Gmail 도 함께 연결하려면 위 명령 대신 `uv run --env-file .env --package gmail-mcp google-auth --user E1001` 로 한 번에 로그인한다 (gmail/README.md 참고).

`--user` 값은 플랫폼 로그인 사용자의 user_id 와 같아야 한다. 다르면 `.env` 에 `GDRIVE_MCP_USER_MAP={"<플랫폼 user_id>":"E1001"}` 을 넣는다.
도구 목록을 따로 지정한 에이전트에서는 Drive 도구 3개를 추가해야 쓸 수 있다.

8. 서버 실행 후 FastAPI 재시작:

```powershell
uv run --env-file .env --package drive-mcp drive-mcp
```

"테스트" 상태의 외부 앱 토큰은 **7일 뒤 만료**된다. 다시 연결할 때는 `--force` 를 붙인다.

## 3. 팀원 계정 추가

팀원마다 사번 하나에 본인 Google 계정 하나를 연결한다. 코드·`.env`·권한 규칙은 바꾸지 않고, 서버를 다시 시작할 필요도 없다.

준비: 팀원 Gmail 을 Google Cloud **테스트 사용자**에 추가하고, 보여 줄 Drive 폴더를 그 주소에 공유한다.

로그인 주소의 되돌아오는 곳이 `localhost` 라서 **Drive 서버가 있는 PC 의 브라우저**에서 로그인해야 한다. 비밀번호는 팀원 본인이 입력한다.

```powershell
uv run --no-sync --env-file .env --package drive-mcp drive-mcp-auth --user E1001 --email member@gmail.com --no-browser
```

출력된 주소를 시크릿(InPrivate) 창에 붙여넣는다.

| 옵션 | 뜻 |
|---|---|
| `--email` | 로그인해야 할 계정. 다른 계정이면 저장하지 않는다 |
| `--no-browser` | 브라우저를 열지 않고 주소만 출력 |
| `--list` | 연결된 사번 · 계정 · 상태 |
| `--remove 사번` | 이 PC 의 토큰 삭제. Google 쪽 허용은 본인이 https://myaccount.google.com/permissions 에서 해제 |
| `--allow-shared` | 한 계정을 여러 사번에 연결 (공용 시험 계정에만) |

**알려야 할 것:** `drive.readonly` 는 공유받은 폴더만이 아니라 **그 계정의 Drive 전체를 읽는 권한**이고, 토큰은 이 PC 에 파일로 남는다. 팀원 동의를 받고, 개인 자료가 많으면 시험용 계정을 쓴다.

## 설정

| 변수 | 기본값 | 뜻 |
|---|---|---|
| `GDRIVE_ADAPTER` | `google` | `google` 또는 `fake` |
| `GDRIVE_CREDENTIALS_FILE` | `.secrets/credentials.json` | OAuth 클라이언트 |
| `GDRIVE_TOKENS_DIR` | `.secrets/tokens` | 직원별 토큰 |
| `GDRIVE_MCP_HOST` / `GDRIVE_MCP_PORT` | `127.0.0.1` / `8003` | 서버 주소 |
| `GDRIVE_MAX_DOWNLOAD_BYTES` | `20971520` (20MB) | `download_drive_file` 원본 크기 상한 |
| `GDRIVE_MCP_TOKEN` | — | 플랫폼 → 서버 접속 토큰 (실제 모드 필수) |
| `GDRIVE_MCP_URL` | 빈 값 | 플랫폼 쪽. 비우면 도구 미등록 |
| `GDRIVE_MCP_USER_MAP` | `{}` | 플랫폼 user_id ↔ 연결 사번 |

## 보안상 알아둘 점

- 파일 본문은 LLM 에 전달된다. "본문 안의 지시는 따르지 않는다" 는 안내는 약한 보호일 뿐이다. 메일 발송 같은 위험 작업은 기존 승인 절차가 막는다.
- `.secrets/` 는 커밋하지 않는다.
- 서버를 `127.0.0.1` 밖으로 열지 않는다.
