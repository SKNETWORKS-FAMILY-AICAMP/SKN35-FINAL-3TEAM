# Agent Argus — 사내 업무 에이전트 플랫폼 (SKN35 FINAL 3팀)

은행 직원이 자기 업무용 AI 에이전트를 만들어 쓰는 사내 플랫폼입니다.

- **딥에이전트**: 직원이 이름·지시문·도구·지식 문서·서브에이전트를 골라 만든다 (deepagents · LangGraph).
- **워크플로**: 배포한 딥에이전트를 `(agent_id, version_no)`로 이어 붙인 바깥 그래프다. 예약·메일·문서 트리거를 쓸 수 있다.
- **권한·승인·감사**: 도구를 부를 때마다 거친다. 순서는 ABAC 권한 검사 → 필요하면 승인 → 실행 → 감사 로그.
- **모델**
  - 채팅: KRAFTON Raon-1-mini. RunPod 파드의 llama.cpp 서버에서 돈다.
  - 검사: 도구 결과·문서 적재의 지시문 검사는 Raon이 공격 문장을 고르는 방식으로, 에이전트 게시 검사와 발송 전 글 검사는 Kanana Safeguard로 한다 (`backend/config/safeguard.yaml`).
  - 외부 모델(OpenAI)은 관리자가 허용한 경우에만 쓴다.

## 폴더 구조

```
backend/
  src/
    app/              FastAPI: main.py · routers/(API) · services/(업무 로직) · ingest_worker.py(문서 적재 워커)
    agents/deep/      딥에이전트 조립 (AgentSpec → deepagents)
    agents/workflow/  워크플로 그래프 (에이전트 칸 잇기 · 실행 · 트리거)
    core/             설정 읽기 · 모델 · 미들웨어(권한·승인·검사) · 도구(tools/)
    permission/       ABAC 권한 검사 · 승인 · 감사 계약
    knowledge/        문서 파싱(ingestion) · 청킹·임베딩·검색(rag · retrieval)
    db/               SQLAlchemy 모델 · 조직 시드(seed_org) · 부서 권한 시드 · 비밀번호 설정
  config/             yaml 설정 (모델 · 미들웨어 · 도구 · 워크플로). 업종별 값은 profiles/<이름>/
  alembic/            DB 마이그레이션
  mcp-servers/        gmail(8001) · market(8002) · drive(8003) · extra(9100, 공개 MCP 묶음)
  tests/              pytest (DB 시험은 트랜잭션 안에서 되돌림)
frontend/             Vite + React + TypeScript 화면
data/seed_docs/       사내 문서로 넣는 공개 내규 (기업은행)
scripts/runpod/       Raon·Kanana 서버를 RunPod 파드에 올리는 스크립트
```

## 실행

필요한 것:
- Python 3.12와 [uv](https://docs.astral.sh/uv/)
- Node.js 20.19 이상
- PostgreSQL 16과 pgvector 0.8 이상
- 임베딩 모델 KURE-v3 폴더 (팀 공유 폴더)
- 모델 서버 파드 ([scripts/runpod/README.md](scripts/runpod/README.md))

### 1. 처음 한 번

```bash
cp .env.example .env                 # 값은 .env.example 의 설명대로 채운다 (키는 저장소·채팅에 올리지 않는다)
cd backend
uv sync --all-packages
uv run alembic upgrade head
uv run python -m src.db.seed_org                 # 부서·직원·플랫폼 관리자
uv run python -m src.db.seed_department_policy   # 부서별 도구 권한 규칙
PYTHONPATH=src uv run python -m db.seed_default_agent --apply   # 기본 에이전트 '업무 도우미'
PYTHONPATH=src uv run python -m db.set_password --all
cd src && uv run python -m knowledge.rag.load_seed_docs ../../data/seed_docs/ibk   # 사내 문서 넣기
```

```bash
npm --prefix frontend ci
```

### 2. 매번 켜기 (저장소 맨 위에서, 터미널마다 하나씩)

```bash
cd backend && uv run --no-sync --env-file ../.env --package market-mcp market-mcp   # 시장 MCP (8002)
```

```bash
cd backend && uv run --no-sync --env-file ../.env --package gmail-mcp gmail-mcp     # Gmail MCP (8001)
```

```bash
bash backend/mcp-servers/extra/start.sh                                             # 공개 MCP 묶음 (9100)
```

```bash
cd backend && uv run --no-sync uvicorn app.main:app --app-dir src --port 8000       # API (8000)
```

```bash
cd backend && PYTHONPATH=src uv run --no-sync python -m app.ingest_worker           # 문서 적재 워커
```

```bash
npm --prefix frontend run dev                                                       # 화면 (5173)
```

- http://localhost:5173 에서 로그인합니다. `/api` 요청은 Vite 프록시가 8000으로 넘깁니다.
- 직원 메일·Drive 연결은 [backend/mcp-servers/gmail/README.md](backend/mcp-servers/gmail/README.md)를 보세요 (`google-auth`).
- ECOS 수집은 [backend/mcp-servers/market/README.md](backend/mcp-servers/market/README.md)를 보세요.

### Docker 로 한 번에 켜기 (맥 · 윈도우 · 서버 공용)

평소 개발은 위 방법으로 하고, Docker 는 배포 전 확인이나 전체를 한 번에 띄울 때 씁니다. 파일은 `Dockerfile` · `compose.yaml` · `Caddyfile` 입니다.

- Docker Desktop(윈도우는 WSL2)이 필요합니다. 백엔드와 적재 워커가 임베딩 모델을 각각 올려 둘이 12GB 넘게 씁니다. 메모리를 14GB 이상 줄 수 없으면 `docker compose stop worker` 로 워커를 끄고 쓰세요 (그동안 새 첨부는 처리되지 않습니다).
- `.env` 는 같은 파일을 씁니다. 모델 폴더는 각자 PC 경로(`EMBEDDING_MODEL_PATH` · `PARSER_MODELS_DIR`)로 적으면 됩니다. MCP 주소와 컨테이너 안 경로는 compose 가 맞춥니다.
- **`.env` 의 `DATABASE_URL` 에 그대로 붙습니다.** 팀 DB 라면 적재 워커와 예약 메일도 팀 데이터로 돕니다.

```bash
docker compose up -d --build
```

http://localhost:8080 에서 로그인합니다. 끌 때는 `docker compose down` (`-v` 를 붙이면 로컬 파일 저장소까지 지웁니다), 로그는 `docker compose logs -f backend` 입니다.

DB 를 새로 만들었을 때는 한 번만:

```bash
docker compose run --rm --no-deps backend sh -c "alembic upgrade head && python -m db.seed_org && python -m db.seed_department_policy && python -m db.seed_default_agent --apply && python -m db.set_password --all"
```

### 데모 서버 자동 배포

`main` 에 합쳐지면 GitHub Actions(`.github/workflows/deploy.yml`)가 시험 → 이미지 만들기 → 서버 교체까지 합니다. 서버에서 하는 일은 `scripts/deploy/deploy.sh` 입니다.

- 새 버전이 정상으로 뜨지 않으면 직전 버전으로 되돌리고, Actions 에 실패로 표시됩니다. 교체하는 1분쯤은 접속이 끊깁니다.
- **DB 구조는 자동으로 바꾸지 않습니다.** 마이그레이션이 있으면 `alembic upgrade head` 를 먼저 하고 `main` 에 합치세요. 안 하면 교체하지 않고 멈춥니다.
- `.env` 는 서버에 따로 있습니다. 새 설정값이 필요하면 서버의 `/opt/argus/.env` 에도 넣어야 합니다.
- 잠시 끄려면 GitHub 저장소 변수 `AUTO_DEPLOY` 를 `false` 로 바꿉니다.

## 설정

전체 목록과 설명은 [.env.example](.env.example)에 있습니다. 주요 항목은 다음과 같습니다.

| 묶음 | 항목 | 설명 |
|---|---|---|
| 채팅 모델 | `LLM_BASE_URL` · `LLM_MODEL` · `LLM_API_KEY` | Raon 서버 주소·모델·키 |
| 외부 모델 | `OPENAI_MODEL` · `OPENAI_API_KEY` | 관리자가 허용할 때만 쓴다 |
| 검사 | `INJECTION_GUARD_*` · `SIREN_GUARD_*` | Kanana 게시 검사 · 발송 전 글 검사 (도구 결과·문서 적재 검사는 `LLM_*` 서버를 쓴다) |
| 설정 파일 | `CONFIG_PROFILE` | `backend/config/profiles/<이름>/` 을 겹쳐 읽는다 (예: bank) |
| DB·문서 | `DATABASE_URL` · `EMBEDDING_MODEL_PATH` · `RERANKER_MODEL_PATH` · `PARSER_MODELS_DIR` | 임베딩 모델이 없으면 문서 검색 도구를 등록하지 않는다 |
| MCP | `GMAIL_MCP_URL` · `MARKET_MCP_URL` · `GDRIVE_MCP_URL` · `ARGUS_MCP_PROFILES` | 비우면 그 도구를 등록하지 않는다 |

## 시험

```bash
cd backend && uv run pytest                          # 백엔드 (DB 시험은 DATABASE_URL 이 있을 때만, 되돌림)
```

```bash
cd backend && uv run pytest mcp-servers/gmail/tests  # Gmail MCP
```

```bash
npm --prefix frontend run build                      # 화면 타입 검사 + 빌드
```
