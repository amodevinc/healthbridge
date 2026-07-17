FROM ghcr.io/astral-sh/uv:0.9.27 AS uv

FROM python:3.12-slim
COPY --from=uv /uv /uvx /bin/

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

RUN apt-get update \
    && apt-get install --yes --no-install-recommends libzbar0 \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY src ./src
RUN uv sync --frozen --no-dev
EXPOSE 8000
CMD [".venv/bin/uvicorn", "healthbridge.app:app", "--host", "0.0.0.0", "--port", "8000"]
