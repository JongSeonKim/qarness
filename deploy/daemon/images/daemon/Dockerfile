FROM ghcr.io/astral-sh/uv:0.13.15@sha256:9e1afff0fa28872489c48436636abdb8b81f1a7cb4ad2052e73cb28b834f0027 AS uv
FROM python:3.14-slim@sha256:03d49e06b761277805c529646a538515c22d7b1e2240fc62b704b0e027a2ae2e AS python-base

FROM python-base AS builder
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /src
ENV UV_PYTHON_DOWNLOADS=never UV_NO_CACHE=1
COPY pyproject.toml uv.lock README.md ./
RUN uv export --locked --no-dev --no-emit-project --output-file /tmp/requirements.txt \
    && uv venv /opt/venv \
    && uv pip install --python /opt/venv/bin/python --require-hashes --no-deps \
        --only-binary :all: -r /tmp/requirements.txt
COPY daemon/qarness_daemon daemon/qarness_daemon
COPY runner/qarness_exec runner/qarness_exec
COPY deploy/qarness_release deploy/qarness_release
RUN uv build --wheel --out-dir /tmp/dist \
    && uv pip install --python /opt/venv/bin/python --no-deps /tmp/dist/*.whl

FROM python-base
ARG REVISION
ARG VERSION
LABEL org.qarness.role="daemon" \
    org.qarness.protocol="1.0.0" \
    org.qarness.worker_protocol="1.0.0" \
    org.opencontainers.image.source="https://github.com/JongSeonKim/qarness-runner" \
    org.opencontainers.image.revision="${REVISION}" \
    org.opencontainers.image.version="${VERSION}"
COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:${PATH}" PYTHONDONTWRITEBYTECODE=1 TMPDIR=/tmp HOME=/tmp
USER 10001:10001
ENTRYPOINT ["qarness-runner"]
