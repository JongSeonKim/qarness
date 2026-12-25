FROM node:24-trixie-slim AS web
WORKDIR /web
RUN npm install --global pnpm@12.29.0
COPY frontend/package.json frontend/pnpm-lock.yaml ./
RUN --mount=type=cache,target=/root/.local/share/pnpm/store pnpm install --frozen-lockfile
COPY frontend/ ./
RUN pnpm build

FROM ghcr.io/astral-sh/uv:0.13.15 AS uv
FROM python:3.14-slim-trixie AS python-base

FROM python-base AS dependencies
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_LINK_MODE=copy
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-default-groups --no-install-project --no-editable

COPY README.md ./
COPY backend/ ./backend/
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-default-groups --no-editable

FROM python-base AS controller
WORKDIR /app
COPY --from=dependencies /app/.venv ./.venv
COPY pyproject.toml ./
COPY backend/ ./backend/
# The runtime user cannot write bytecode, so without this every start compiles in memory and keeps the garbage.
RUN python -m compileall -q .venv backend
COPY deploy/supabase-root-2021-ca.crt ./deploy/
COPY --from=web /web/dist ./frontend/dist

ARG BUILD_COMMIT=dev
LABEL org.opencontainers.image.revision=$BUILD_COMMIT
# A fixed MALLOC_MMAP_THRESHOLD_ stops glibc raising it after a password hash, which keeps 19 MB in a thread arena.
ENV BUILD_COMMIT=$BUILD_COMMIT \
    FRONTEND_DIST_DIR=/app/frontend/dist \
    QARNESS_INSTALL_GUIDE_AUDIT_FILE=/var/lib/qarness/install-guide.jsonl \
    LOG_FILE_ENABLE=false \
    MALLOC_MMAP_THRESHOLD_=131072 \
    PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

RUN install -d -m 0700 -o 10001 -g 10001 /var/lib/qarness

USER 10001:10001
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
