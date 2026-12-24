# One image for the api, the worker and migrations; docker-compose.yml picks the command.
# Base images are pinned by digest, because a tag can be moved to different contents later.

FROM node:24-slim@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202 AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-fund --no-audit
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim-trixie@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS backend
COPY --from=ghcr.io/astral-sh/uv:0.14@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /build
# Dependencies first, so a code change doesn't reinstall them.
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY backend/src ./src
RUN uv sync --locked --no-dev --no-editable

FROM python:3.12-slim-trixie@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin mizan
COPY --from=backend /app/.venv /app/.venv
COPY --from=frontend /build/dist /app/frontend
COPY backend/alembic.ini /app/
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 FRONTEND_DIR=/app/frontend
WORKDIR /app
USER mizan
EXPOSE 8000
# Exec form: the process gets SIGTERM directly. No HEALTHCHECK here, because the worker uses this
# image too and serves no HTTP.
CMD ["uvicorn", "--factory", "mizan.main:create_app", "--host", "0.0.0.0", "--port", "8000"]
