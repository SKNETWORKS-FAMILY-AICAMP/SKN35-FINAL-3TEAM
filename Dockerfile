# syntax=docker/dockerfile:1
# 이미지 3개를 한 파일에서 만든다. 띄우는 법은 compose.yaml 과 README "Docker 로 한 번에 켜기".
#   web      화면(빌드 결과) + Caddy
#   backend  API · 적재 워커 · Gmail/시장/Drive MCP (실행 명령만 다르다)
#   tools    공개 MCP 묶음 (backend/mcp-servers/extra/start.sh)
#   test     배포 전 시험 (이미지로 올리지 않는다)
# 비밀값(.env · .secrets)과 모델 파일은 넣지 않는다. 실행할 때 compose 가 연결한다.
ARG NODE_IMAGE=node:24-trixie-slim
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.12.5-python3.12-trixie-slim

FROM ${NODE_IMAGE} AS node

# ── 화면 ─────────────────────────────────────────────
FROM node AS web-build
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM caddy:2-alpine AS web
COPY Caddyfile /etc/caddy/Caddyfile
COPY --from=web-build /app/frontend/dist /srv

# ── 백엔드 ───────────────────────────────────────────
FROM ${UV_IMAGE} AS backend
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1 PYTHONPATH=/app/backend/src
# PDF 만들기에 쓰는 한글 글꼴 (app/services/document_render.py)
RUN apt-get update && apt-get install -y --no-install-recommends fonts-nanum && rm -rf /var/lib/apt/lists/*
# 폴더 배치는 저장소와 같게 둔다 (코드가 저장소 루트의 data/ · backend/config 를 찾는다)
WORKDIR /app/backend
# 라이브러리 먼저: 코드만 바뀌면 이 층은 다시 만들지 않는다
COPY backend/pyproject.toml backend/uv.lock ./
COPY backend/mcp-servers/gmail/pyproject.toml mcp-servers/gmail/
COPY backend/mcp-servers/market/pyproject.toml mcp-servers/market/
COPY backend/mcp-servers/drive/pyproject.toml mcp-servers/drive/
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --all-packages --no-install-workspace
COPY backend/ ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --all-packages
COPY data/seed_docs /app/data/seed_docs
RUN useradd --uid 1000 --create-home app && mkdir -p /app/data/extra_mcp && chown -R app /app/data
ENV PATH=/app/backend/.venv/bin:$PATH
USER app
# --proxy-headers: Caddy 가 알려 준 https 여부로 로그인 쿠키에 Secure 를 붙인다. 이 포트는 밖에 열지 않는다 (compose)
CMD ["uvicorn", "app.main:app", "--app-dir", "src", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]

# 배포 전 시험: 실제로 띄울 환경에서 돌린다 (DB·모델이 필요한 시험은 건너뛴다). docker build --target test .
FROM backend AS test
USER root
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --all-packages && pytest -q -p no:cacheprovider

# ── 공개 MCP 묶음 ────────────────────────────────────
FROM ${UV_IMAGE} AS tools
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
 && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
 && apt-get update && apt-get install -y --no-install-recommends fonts-nanum && rm -rf /var/lib/apt/lists/* \
 && useradd --uid 1000 --create-home app
ENV HOME=/home/app EXCEL_MCP_DIR=/app/data/extra_mcp/excel
WORKDIR /app
COPY backend/mcp-servers/extra/start.sh backend/mcp-servers/extra/start.sh
# 한 번 띄워서 start.sh 에 적힌 버전들을 이미지 안에 받아 둔다 (켤 때마다 받지 않게. 버전은 start.sh 한 곳에만 적는다).
# 포트가 열리면 모든 서버가 응답한 것이다. 흐름도용 Chromium 을 화면 캡처도 같이 쓴다
RUN bash backend/mcp-servers/extra/start.sh & \
    for i in $(seq 300); do python3 -c "import socket; socket.create_connection(('127.0.0.1', 9100), 1)" 2>/dev/null && break; sleep 1; done \
 && python3 -c "import socket; socket.create_connection(('127.0.0.1', 9100), 1)" \
 && ln -s "$(find /home/app/.cache/ms-playwright -name chrome -type f | head -1)" /usr/bin/chromium \
 && test -x /usr/bin/chromium && chown -R app /home/app /app && rm -rf /var/lib/apt/lists/*
USER app
CMD ["bash", "backend/mcp-servers/extra/start.sh"]
