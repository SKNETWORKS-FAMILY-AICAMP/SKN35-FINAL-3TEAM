<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="frontend/public/argus-eye-logo.svg">
    <img src="frontend/public/argus-eye-logo-light.svg" width="96" alt="Agent Argus 로고">
  </picture>
</p>

<h1 align="center">Agent Argus</h1>

<p align="center">
  <b>규제 산업을 위한 엔터프라이즈 AI 에이전트 플랫폼</b><br>
  직원이 만들고, 플랫폼이 검증하고, 사람이 승인합니다.
</p>

<p align="center">SKN35 FINAL 3팀</p>

## 팀원

<!-- 사진 넣기: docs/team/ 에 정사각형 사진(예: 이름.jpg)을 넣고, 그 팀원의 docs/team/photo.svg 를 사진 파일 이름으로 바꾼다 -->
<table>
  <tr>
    <td align="center" width="20%"><img src="docs/team/photo.svg" width="130" alt="박종원 사진"></td>
    <td align="center" width="20%"><img src="docs/team/photo.svg" width="130" alt="손채영 사진"></td>
    <td align="center" width="20%"><img src="docs/team/photo.svg" width="130" alt="김도영 사진"></td>
    <td align="center" width="20%"><img src="docs/team/photo.svg" width="130" alt="이형민 사진"></td>
    <td align="center" width="20%"><img src="docs/team/photo.svg" width="130" alt="나치훈 사진"></td>
  </tr>
  <tr>
    <td align="center" width="20%"><b>박종원</b><br><a href="https://github.com/Eurypylos0924">@Eurypylos0924</a></td>
    <td align="center" width="20%"><b>손채영</b><br><a href="https://github.com/cchhaaee1023">@cchhaaee1023</a></td>
    <td align="center" width="20%"><b>김도영</b><br><a href="https://github.com/Do-0-K">@Do-0-K</a></td>
    <td align="center" width="20%"><b>이형민</b><br><a href="https://github.com/tommylee9068">@tommylee9068</a></td>
    <td align="center" width="20%"><b>나치훈</b><br><a href="https://github.com/Nachihun">@Nachihun</a></td>
  </tr>
  <tr>
    <td align="center" width="20%">문서 파서 · 청킹<br>추천 템플릿<br>서브에이전트</td>
    <td align="center" width="20%">실행 엔진 · 워크플로<br>가드레일<br>배포</td>
    <td align="center" width="20%">로그인 · 공유<br>권한 · 예약<br>화면 연동</td>
    <td align="center" width="20%">화면 디자인<br>RAG 검색<br>금리 · 환율 리포트</td>
    <td align="center" width="20%">Gmail 커넥터<br>Drive 커넥터<br>계정 연결</td>
  </tr>
</table>

## 소개

은행 직원이 코드 없이 자기 업무용 AI 에이전트를 만들고, 반복되는 업무 프로세스를 워크플로로 자동화하는 사내 플랫폼입니다.
에이전트가 메일을 보내거나 문서를 저장하려고 하면, 실행하기 전에 서버가 권한을 판정하고 필요하면 사람의 승인을 받습니다. 모든 과정은 수정할 수 없는 감사 로그에 남습니다.

| 대화와 실행 전 승인 | 승인함 |
|---|---|
| ![대화 화면에서 메일 발송 승인을 요청하는 모습](frontend/src/features/landing/images/screen-chat.jpg) | ![승인자가 받는 사람과 본문을 확인하는 승인함](frontend/src/features/landing/images/screen-approvals.jpg) |
| **홈** | **에이전트 목록** |
| ![업무를 바로 물어보는 홈 화면](frontend/src/features/landing/images/screen-home.jpg) | ![내 에이전트와 부서·전사 공유 에이전트 목록](frontend/src/features/landing/images/screen-agents.jpg) |

<sub>화면 속 이름과 내용은 예시입니다.</sub>

## 주요 기능

### 1. 에이전트 실행 엔진

- **만들기**: 자연어, 설정 화면, 템플릿으로 지시문·도구·지식 문서·서브에이전트를 고릅니다. 결과는 `AgentSpec`이라는 선언형 명세로 저장됩니다.
- **위임**: 메인 에이전트가 작업을 계획하고, 문서 조사·표 집계·서식 작성 같은 세부 작업을 서브에이전트(기본 14종)에 맡깁니다.
- **공유**: 부서 공유는 부서장이, 전사 공유는 관리자가 승인합니다. 누가 만든 에이전트든 실행한 직원의 권한으로만 동작합니다.
- **워크플로**: 저장한 에이전트를 단계로 이어 업무 프로세스를 자동화합니다. 조건 분기, 동시 실행, 승인 단계, 재시도를 지원하고 직접 실행·예약·메일 수신·문서 등록으로 시작합니다.

### 2. 가드레일

도구 호출은 채팅, 서브에이전트, 워크플로 어디에서 시작해도 같은 검사를 거칩니다.

```mermaid
flowchart TB
  A["도구 호출"] --> B["반출 검사<br/>문서 등급"]
  B --> C["권한 판정<br/>ABAC"]
  B -->|한도 초과| X["차단"]
  C -->|승인 필요| D["사람 승인"]
  C -->|허용| E["실행"]
  C -->|거부| X
  D -->|승인| E
  D -->|거절| X
  E --> F["결과 검사<br/>인젝션 문장 제거"]
  F --> G["에이전트"]
  E -.-> L[("감사 로그")]
  X -.-> L
```

- **속성 기반 권한(ABAC)**: 직원의 부서·역할, 도구의 업무 영역·작업 유형을 관리자가 등록한 규칙과 대조해 허용·승인·거부를 정합니다. 맞는 규칙이 없으면 거부합니다.
- **사람 승인**: 승인자가 받는 사람과 본문을 확인하고, 내용을 고쳐서 승인할 수도 있습니다.
- **반출 통제**: 관리자가 허용한 외부 모델만 호출합니다. 문서 등급(일반·제한·기밀)이 한도를 넘으면 차단하고, 개인정보는 `[이메일_1]` 같은 토큰으로 바꿔 보낸 뒤 서버에서 복원합니다.
- **프롬프트 인젝션 방어**: 도구 결과와 문서에서 공격 문장을 찾아 그 문장만 제거합니다.
- **감사 로그**: 실행·거부·승인 이력을 남기고, DB 트리거로 수정과 삭제를 막습니다.

### 3. 커넥터

기존 업무 시스템을 바꾸지 않고 MCP로 연동합니다. 새 MCP 서버는 관리자가 화면에서 등록하고, 등록한 도구에도 같은 가드레일이 적용됩니다.

| 연결 대상 | 할 수 있는 일 | 방식 |
|---|---|---|
| Gmail | 검색 · 열람 · 발송 · 예약 발송 | 자체 개발 MCP 서버, 직원별 OAuth |
| Google Drive | 검색 · 폴더 보기 · 파일 읽기 | 자체 개발 MCP 서버, 직원별 OAuth |
| 한국은행 ECOS | 환율 · 기준금리 조회, 기간 추이 | 자체 개발 MCP 서버 |
| 공개 MCP | 웹 조회 · 순서도 · 화면 캡처 · 엑셀 | 버전을 고정하고 프록시로 통합 |

### 4. 문서 파싱과 검색

- **형식별 파서**: 확장자가 아니라 파일 내용으로 형식을 판별합니다. HWPX와 법령 파일(HWPML)은 자체 개발 파서로, PDF·엑셀·워드는 Docling에 후처리를 더해 처리합니다.
- **조문·표 단위 청킹**: 조 하나를 청크 하나로 만들고 장·조 경로를 함께 저장합니다. 표는 행마다 `열: 값`으로 바꿔 수치의 뜻을 보존합니다.
- **권한 안에서 검색**: 볼 수 없는 문서는 SQL 단계에서 제외하고, 벡터 검색 후보 10개를 리랭킹해 8개를 근거로 씁니다.

## 시스템 구조

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 18}}}%%
flowchart TB
  U["직원 · 관리자"] --> W["화면<br/>React"]
  W --> API["백엔드<br/>FastAPI"]
  API --> ENG["실행 엔진<br/>Deep Agents<br/>LangGraph"]
  ENG <--> R["업무 모델<br/>Raon-1-mini"]
  ENG --> GR["가드레일<br/>권한 · 승인<br/>반출 · 감사"]
  GR <--> K["검사 모델<br/>Kanana<br/>Safeguard"]
  GR --> T["내장 도구<br/>문서 검색<br/>서식 · 계산"]
  GR --> M["MCP 서버<br/>Gmail · Drive<br/>ECOS · 공개 MCP"]
  API --> DB[("PostgreSQL<br/>pgvector")]
  T --> DB
  WK["문서 적재 워커<br/>파싱 · 청킹<br/>임베딩"] --> DB
```

## 기술 스택

| 구분 | 주요 기술 | 역할 |
|---|---|---|
| **화면** | ![React 19](https://img.shields.io/badge/React-19-087EA4?logo=react&logoColor=white) ![TypeScript 7.0](https://img.shields.io/badge/TypeScript-7.0-3178C6?logo=typescript&logoColor=white) ![Vite 8.4](https://img.shields.io/badge/Vite-8.4-646CFF?logo=vite&logoColor=white)<br>![Tailwind CSS 4.3](https://img.shields.io/badge/Tailwind_CSS-4.3-0891B2?logo=tailwindcss&logoColor=white) ![TanStack Query 5](https://img.shields.io/badge/TanStack_Query-5-E0364A?logo=reactquery&logoColor=white) ![React Flow 13](https://img.shields.io/badge/React_Flow-13-D6006C) | 업무 화면과 워크플로 편집기 |
| **백엔드** | ![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white) ![FastAPI 0.167](https://img.shields.io/badge/FastAPI-0.167-009688?logo=fastapi&logoColor=white) ![SQLAlchemy 2.1](https://img.shields.io/badge/SQLAlchemy-2.1-D71F00) ![Alembic 1.20](https://img.shields.io/badge/Alembic-1.20-5B8C1A) | 서비스 API와 권한·승인 처리 |
| **에이전트** | ![Deep Agents 0.7](https://img.shields.io/badge/Deep_Agents-0.7-1C3C3C?logo=langchain&logoColor=white) ![LangGraph 1.3](https://img.shields.io/badge/LangGraph-1.3-1C3C3C?logo=langgraph&logoColor=white) ![LangChain 1.6](https://img.shields.io/badge/LangChain-1.6-1C3C3C?logo=langchain&logoColor=white)<br>![MCP Connectors](https://img.shields.io/badge/MCP-Connectors-4B5563?logo=modelcontextprotocol&logoColor=white) | 에이전트·워크플로 실행, 도구 연결 |
| **모델** | ![KRAFTON Raon-1-mini](https://img.shields.io/badge/KRAFTON-Raon--1--mini-5B3FB5) ![Kanana Safeguard](https://img.shields.io/badge/Kanana-Safeguard-B45309) ![llama.cpp Self-hosted](https://img.shields.io/badge/llama.cpp-Self--hosted-374151) | Raon: 업무 · 인젝션 검사<br>Kanana: 지시문 · 발신 내용 검사 |
| **문서·검색** | ![Docling 2.150](https://img.shields.io/badge/Docling-2.150-2563EB) ![syhwp 0.0.8](https://img.shields.io/badge/syhwp-0.0.8-2563EB) ![HWPX Parser In-house](https://img.shields.io/badge/HWPX_Parser-In--house-2563EB)<br>![KURE-v3 Embedding](https://img.shields.io/badge/KURE--v3-Embedding-0F766E) ![KURE-Reranker-nano Rerank](https://img.shields.io/badge/KURE--Reranker--nano-Rerank-0F766E) | 문서 파싱과 근거 검색 |
| **데이터** | ![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white) ![pgvector Vector Search](https://img.shields.io/badge/pgvector-Vector_Search-336791) | 업무 데이터 · 감사 로그 · 벡터 저장 |
| **배포** | ![Docker Compose](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white) ![Caddy 2](https://img.shields.io/badge/Caddy-2-1F88C0?logo=caddy&logoColor=white) ![GitHub Actions CI/CD](https://img.shields.io/badge/GitHub_Actions-CI%2FCD-2088FF?logo=githubactions&logoColor=white)<br>![Amazon ECR](https://img.shields.io/badge/Amazon-ECR-E47911) ![Amazon EC2](https://img.shields.io/badge/Amazon-EC2-E47911) | 시험부터 서버 교체까지 자동 배포 |

## 평가 결과

**문서 파싱**: 개발에 쓰지 않은 공공 통계 문서 21개(장문 PDF 6 · 엑셀 7 · 한글 8)로 1회 측정했습니다.

| 지표 | Docling | kordoc | Argus |
|---|---:|---:|---:|
| PDF 표 인식 (GriTS Con) | 0.752 | 0.312 | **0.754** |
| PDF 텍스트 재현율 | 0.975 | 0.669 | **0.996** |
| HWPX 표 인식 | 지원 안 함 | 0.924 | **0.993** |
| HWPX 텍스트 재현율 | 지원 안 함 | 0.999 | **1.000** |
| 엑셀 텍스트 재현율 | 0.944 | 0.945 | **0.999** |

**업무 모델 선정**: 모의 도구 과제 10개를 2회씩 실행했습니다 (A40, Q4_K_M 양자화).

| 모델 | 도구 호출 성공 | 과제당 시간(중앙값) |
|---|---:|---:|
| **Raon-1-mini** | **20 / 20** | **3.3초** |
| Qwen3.8-27B | 18 / 20 | 9.6초 |

**검색**: 리랭킹을 적용해 정답 청크가 1위로 나온 비율이 68.8%에서 74.8%로 올랐습니다 (개발용 질의 세트).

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
  eval/               모델·검사 성능 측정 스크립트와 결과
frontend/             Vite + React + TypeScript 화면
data/seed_docs/       사내 문서로 넣는 공개 내규 (기업은행)
data/dept_docs/       부서별 예시 문서
docs/                 설계 원칙 · 팀원 사진(team/)
scripts/runpod/       Raon·Kanana 서버를 RunPod 파드에 올리는 스크립트
scripts/deploy/       서버에서 새 버전으로 교체하는 스크립트
```

## 실행

필요한 것:
- Python 3.12와 [uv](https://docs.astral.sh/uv/)
- Node.js 20.19 이상
- PostgreSQL 16과 pgvector 0.8 이상
- 임베딩 모델 KURE-v3 폴더 (팀 공유 폴더)
- 모델 서버 파드 ([scripts/runpod/README.md](scripts/runpod/README.md))

명령은 모두 저장소 맨 위에서 실행합니다. 맥 터미널과 윈도우 PowerShell에서 똑같이 씁니다 (다른 것은 공개 MCP 묶음 하나이고, 두 가지를 다 적었습니다).

### 1. 처음 한 번

PC마다:

```bash
cp .env.example .env                 # 값은 .env.example 의 설명대로 채운다 (키는 저장소·채팅에 올리지 않는다)
uv sync --directory backend --all-packages
npm --prefix frontend ci
```

DB를 새로 만들었을 때만 합니다. **`.env`의 `DATABASE_URL`이 팀 DB면 하지 마세요.** 특히 `set_password --all`은 전 직원의 비밀번호를 바꿉니다.

```bash
uv run --directory backend alembic upgrade head
uv run --directory backend/src python -m db.seed_org                       # 부서·직원·플랫폼 관리자
uv run --directory backend/src python -m db.seed_department_policy         # 부서별 도구 권한 규칙
uv run --directory backend/src python -m db.seed_default_agent --apply     # 기본 에이전트 '업무 도우미'
uv run --directory backend/src python -m db.set_password --all
uv run --directory backend/src python -m knowledge.rag.load_seed_docs ../../data/seed_docs/ibk   # 사내 문서 넣기
```

### 2. 매번 켜기 (터미널마다 하나씩)

```bash
uv run --directory backend --no-sync --env-file ../.env --package market-mcp market-mcp   # 시장 MCP (8002)
```

```bash
uv run --directory backend --no-sync --env-file ../.env --package gmail-mcp gmail-mcp     # Gmail MCP (8001)
```

```bash
bash backend/mcp-servers/extra/start.sh                                                   # 공개 MCP 묶음 (9100), 맥
```

```powershell
powershell -ExecutionPolicy Bypass -File backend/mcp-servers/extra/start.ps1              # 공개 MCP 묶음 (9100), 윈도우
```

```bash
uv run --directory backend --no-sync uvicorn app.main:app --app-dir src --port 8000 --loop app.main:selector_loop   # API (8000)
```

```bash
uv run --directory backend/src --no-sync python -m app.ingest_worker                      # 문서 적재 워커
```

```bash
npm --prefix frontend run dev                                                             # 화면 (5173)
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
uv run --directory backend pytest                          # 백엔드 (DB 시험은 DATABASE_URL 이 있을 때만, 되돌림)
```

```bash
uv run --directory backend pytest mcp-servers/gmail/tests  # Gmail MCP
```

```bash
npm --prefix frontend run build                            # 화면 타입 검사 + 빌드
```

## 더 보기

- [설계 원칙](docs/설계_원칙.md)
- [화면 API](backend/SCREEN_API.md)
- MCP 서버: [Gmail](backend/mcp-servers/gmail/README.md) · [시장 데이터](backend/mcp-servers/market/README.md) · [Drive](backend/mcp-servers/drive/README.md)
- [모델 서버 설치](scripts/runpod/README.md)
