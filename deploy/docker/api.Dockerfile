FROM python:3.12-slim-bookworm

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    UV_NO_CACHE=1 \
    PATH="/app/.venv/bin:$PATH"

RUN pip install --no-cache-dir uv

COPY . .

RUN uv sync --locked --no-dev --extra hwp

EXPOSE 8000

CMD ["python", "-m", "uvicorn", "main:app", "--app-dir", "apps/api/src", "--host", "0.0.0.0", "--port", "8000"]
