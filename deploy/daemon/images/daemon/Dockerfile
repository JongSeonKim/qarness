FROM python:3.14-slim@sha256:03d49e06b761277805c529646a538515c22d7b1e2240fc62b704b0e027a2ae2e AS python-base

FROM python-base AS builder
COPY deploy/images/daemon/uv-requirements.txt /tmp/uv-requirements.txt
RUN python -m pip install --index-url https://pypi.org/simple --no-cache-dir \
    --require-hashes --no-deps --only-binary :all: -r /tmp/uv-requirements.txt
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
RUN install -d -m 0700 -o 10001 -g 10001 /state/keys /state/journal /state/evidence
USER 10001:10001
ENTRYPOINT ["qarness-runner"]
