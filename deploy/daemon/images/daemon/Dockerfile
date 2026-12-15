FROM python:3.14-slim@sha256:03d49e06b761277805c529646a538515c22d7b1e2240fc62b704b0e027a2ae2e AS python-base

# Use the pinned musl uv binary on both platforms, including under QEMU.
FROM ghcr.io/astral-sh/uv:0.13.15@sha256:9e1afff0fa28872489c48436636abdb8b81f1a7cb4ad2052e73cb28b834f0027 AS uv

FROM python-base AS builder
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /src
ENV UV_PYTHON_DOWNLOADS=never UV_NO_CACHE=1
COPY pyproject.toml uv.lock ./
COPY daemon/pyproject.toml daemon/README.md ./daemon/
COPY protocol/pyproject.toml ./protocol/
RUN uv export --locked --package qarness-runner --no-default-groups --no-emit-workspace \
        --output-file /tmp/requirements.txt \
    && uv venv /opt/venv \
    && uv pip install --python /opt/venv/bin/python --require-hashes --no-deps \
        --only-binary :all: -r /tmp/requirements.txt
COPY daemon/qarness_daemon daemon/qarness_daemon
COPY daemon/qarness_exec daemon/qarness_exec
COPY protocol/qarness_protocol protocol/qarness_protocol
RUN uv build --package qarness-protocol --wheel --out-dir /tmp/dist \
    && uv build --package qarness-runner --wheel --out-dir /tmp/dist \
    && uv pip install --python /opt/venv/bin/python --no-deps /tmp/dist/*.whl

FROM python-base
ARG REVISION
ARG VERSION
LABEL org.qarness.role="daemon" \
    org.qarness.protocol="1.0.0" \
    org.qarness.worker_protocol="1.0.0" \
    org.opencontainers.image.source="https://github.com/JongSeonKim/qarness-web" \
    org.opencontainers.image.revision="${REVISION}" \
    org.opencontainers.image.version="${VERSION}"
COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:${PATH}" PYTHONDONTWRITEBYTECODE=1 TMPDIR=/tmp HOME=/tmp
RUN install -d -m 0700 -o 10001 -g 10001 /state/token /state/journal /state/evidence
USER 10001:10001
# Verify package isolation using the same Python and user as the entrypoint.
RUN python -I -c 'from importlib.util import find_spec; modules = ("backend", "fastapi", "sqlalchemy", "qarness_release"); present = [name for name in modules if find_spec(name)]; assert not present and find_spec("qarness_protocol"), present'
ENTRYPOINT ["qarness-runner"]
