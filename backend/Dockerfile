# syntax=docker/dockerfile:1
FROM ghcr.io/astral-sh/uv:python3.14-bookworm-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    DINEMATE_DB=/app/data/restaurant.db \
    HOST=0.0.0.0 \
    PORT=8000

WORKDIR /app

# Install Python dependencies from lockfile before copying tests/extra files
COPY pyproject.toml uv.lock ./
COPY dinemate ./dinemate

RUN uv sync --frozen --no-dev \
    && useradd --create-home --shell /bin/sh appuser \
    && mkdir -p /app/data \
    && chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

# Single worker is required because LangGraph InMemorySaver and active sessions live in memory.
CMD ["sh", "-c", "exec /app/.venv/bin/uvicorn dinemate.api:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
