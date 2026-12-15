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
COPY daemon/pyproject.toml ./daemon/
COPY protocol/pyproject.toml ./protocol/
COPY protocol/qarness_protocol ./protocol/qarness_protocol
# Install the protocol wheel into the venv copied to the final image.
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-default-groups --no-install-project --no-editable

FROM python-base AS controller
WORKDIR /app
COPY --from=dependencies /app/.venv ./.venv
COPY pyproject.toml ./
COPY backend/ ./backend/
COPY --from=web /web/dist ./frontend/dist

ARG BUILD_COMMIT=dev
LABEL org.opencontainers.image.revision=$BUILD_COMMIT
ENV BUILD_COMMIT=$BUILD_COMMIT \
    FRONTEND_DIST_DIR=/app/frontend/dist \
    LOG_FILE_ENABLE=false \
    PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

USER 10001:10001
# Verify package isolation with the controller runtime.
RUN python -c 'from importlib.util import find_spec; present = [name for name in ("qarness_daemon", "qarness_exec", "qarness_release", "daemon", "protocol") if find_spec(name)]; assert not present and find_spec("qarness_protocol"), present'
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
