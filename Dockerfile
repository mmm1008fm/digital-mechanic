# syntax=docker/dockerfile:1
FROM python:3.12-slim

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1
WORKDIR /app

# pdftotext из poppler-utils нужен импорту руководств: им читаются страницы, которые не разобрал pypdf.
RUN apt-get update \
    && apt-get install -y --no-install-recommends poppler-utils \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml uv.lock ./
RUN --mount=from=ghcr.io/astral-sh/uv:0.13.10,source=/uv,target=/bin/uv \
    --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev

# Открытые переранжировщики для оценки соответствия выдержек вопросу (app/diagnostics/README-relevance.md):
# скачиваются по закреплённым revisions и проверяются по SHA256 из relevance-models.json.
# При сбое сети образ собирается без моделей, а приложение отвечает прежним точным путём.
COPY app/diagnostics/relevance_setup.py app/diagnostics/relevance-models.json /tmp/relevance/
RUN HF_HOME=/tmp/hf /app/.venv/bin/python /tmp/relevance/relevance_setup.py --cache /app/models \
    || { echo "Модели релевантности не скачаны: приложение будет работать без них" >&2; rm -rf /app/models; mkdir -p /app/models; } \
    ; rm -rf /tmp/hf /tmp/relevance && chmod -R a+rX /app/models

COPY app ./app
# Эталон вопросов и скрипты замера: без них страница «Качество ответов» сообщает, что эталона нет.
COPY quality ./quality
RUN groupadd --system --gid 10001 mechanic \
    && useradd --system --uid 10001 --gid 10001 --home-dir /app --no-create-home mechanic \
    && mkdir data && chown mechanic:mechanic data

ARG APP_VERSION=dev
LABEL org.opencontainers.image.title="digital-mechanic" \
      org.opencontainers.image.version="${APP_VERSION}"
ENV PATH=/app/.venv/bin:$PATH \
    DIGITAL_MECHANIC_MODEL_CACHE=/app/models \
    APP_VERSION=${APP_VERSION} \
    UVICORN_HOST=0.0.0.0 \
    UVICORN_PORT=8000

USER 10001:10001
VOLUME /app/data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s \
    CMD ["python", "-c", "import os, urllib.request as r; r.urlopen('http://127.0.0.1:%s/api/health' % os.environ['UVICORN_PORT'], timeout=3)"]
CMD ["uvicorn", "app.main:app"]
