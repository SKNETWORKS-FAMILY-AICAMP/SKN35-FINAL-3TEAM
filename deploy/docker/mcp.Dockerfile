ARG MCP_PACKAGE

FROM node:22-bookworm-slim AS bizdays
WORKDIR /opt/bizdays
RUN npm install --omit=dev --no-audit --no-fund @qinisolabs/bizdays@0.2.2

FROM python:3.12-slim-bookworm AS base

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    UV_NO_CACHE=1 \
    PATH="/app/.venv/bin:$PATH"

RUN pip install --no-cache-dir uv

COPY pyproject.toml uv.lock README.md ./
COPY mcp-servers/ ./mcp-servers/

ARG MCP_PACKAGE
RUN test -n "$MCP_PACKAGE" && uv sync --locked --no-dev --package "$MCP_PACKAGE"

FROM base AS gmail-mcp
FROM base AS drive-mcp

FROM base AS market-mcp
RUN apt-get update && apt-get install -y --no-install-recommends libstdc++6 \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir mcp-proxy==0.15.2
COPY --from=bizdays /usr/local/bin/node /usr/local/bin/node
COPY --from=bizdays /opt/bizdays /opt/bizdays

FROM ${MCP_PACKAGE} AS runtime
