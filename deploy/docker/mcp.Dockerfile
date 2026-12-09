FROM python:3.12-slim-bookworm

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    UV_NO_CACHE=1 \
    PATH="/app/.venv/bin:$PATH"

RUN pip install --no-cache-dir uv

COPY pyproject.toml uv.lock README.md ./
COPY mcp-servers/ ./mcp-servers/

ARG MCP_PACKAGE
RUN test -n "$MCP_PACKAGE" && uv sync --locked --no-dev --package "$MCP_PACKAGE"
