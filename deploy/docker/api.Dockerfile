FROM python:3.12-slim-bookworm

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    UV_NO_CACHE=1 \
    PATH="/app/.venv/bin:$PATH"

RUN pip install --no-cache-dir uv==0.13.7

COPY pyproject.toml uv.lock README.md ./
# uv checks every workspace member when validating the shared lockfile.
COPY mcp-servers/gmail/pyproject.toml mcp-servers/gmail/README.md ./mcp-servers/gmail/
COPY mcp-servers/market/pyproject.toml mcp-servers/market/README.md ./mcp-servers/market/
COPY mcp-servers/drive/pyproject.toml mcp-servers/drive/README.md ./mcp-servers/drive/
RUN uv sync --locked --no-dev --extra hwp --no-install-workspace

COPY . .
RUN uv sync --locked --no-dev --extra hwp

EXPOSE 8000

CMD ["python", "-m", "uvicorn", "main:app", "--app-dir", "apps/api/src", "--host", "0.0.0.0", "--port", "8000"]
