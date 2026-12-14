# syntax=docker/dockerfile:1
# 컨트롤러 이미지: API 서버와 초기화 명령(backend.scripts.init_stack)을 함께 담는다.
# 5.1에서는 로컬 빈 스택과 CI에서 빌드만 하고 게시하지 않는다.
#
#   docker build --build-arg BUILD_COMMIT=$(git rev-parse HEAD) -t qarness-web:local .

ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.13.15-python3.14-trixie-slim@sha256:7e6ab7c586d3c3f04c87402afbd6ff91173fc7b127f4ee76e89c57e95a7cfca6

FROM node:24.19.0-bookworm-slim@sha256:a9f5f7c91a432850b2a8a7797adf5eadb6c733ceed61167806cee7ea7fbc29df AS web
WORKDIR /app/frontend
COPY frontend/package.json frontend/pnpm-lock.yaml ./
RUN corepack enable && pnpm install --frozen-lockfile
COPY frontend/ ./
RUN pnpm build

FROM ${UV_IMAGE} AS builder
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /app
# 잠금 파일대로 런타임 의존성만 설치한다(개발·검사 도구 제외).
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-default-groups --no-install-project
COPY backend/ /app/backend/

FROM ${UV_IMAGE} AS api
RUN groupadd --system --gid 10001 qarness \
    && useradd --system --uid 10001 --gid 10001 --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin qarness
COPY --from=builder /opt/venv /opt/venv
COPY --from=builder /app /app
COPY --from=web /app/frontend/dist /app/frontend/dist
COPY --chmod=0755 deploy/docker/entrypoint.sh /usr/local/bin/qarness-entrypoint

ARG BUILD_COMMIT=unknown
LABEL org.opencontainers.image.revision=$BUILD_COMMIT \
      org.opencontainers.image.title=qarness-web
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONPATH=/app \
    PYTHONUNBUFFERED=1 \
    QW_BUILD_COMMIT=$BUILD_COMMIT

WORKDIR /app
# 진입점이 root로 시작해 비밀 사본을 만든 뒤 앱 사용자(10001)로 내려 실행한다. 이미지 안에서 root로 도는 앱은 없다.
ENTRYPOINT ["/usr/local/bin/qarness-entrypoint"]
EXPOSE 8000
HEALTHCHECK --interval=5s --timeout=3s --retries=20 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)"]
# 요청률 제한과 설치 상태 기억은 프로세스 안에 있다. 작업자 하나로 실행한다.
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-server-header"]
