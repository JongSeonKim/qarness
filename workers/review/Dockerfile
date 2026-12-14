FROM busybox:1.37.0-musl@sha256:f6a95d611e0a8780fabdb2aec43e31275b2720dfefa3e41b16835bfc42454478
ARG REVISION
ARG VERSION
LABEL org.qarness.role="review" \
    org.qarness.protocol="1.0.0" \
    org.qarness.worker_protocol="1.0.0" \
    org.opencontainers.image.source="https://github.com/JongSeonKim/qarness-runner" \
    org.opencontainers.image.revision="${REVISION}" \
    org.opencontainers.image.version="${VERSION}"
COPY --chmod=755 workers/qarness-worker /usr/local/bin/qarness-worker
USER 10001:10001
ENTRYPOINT ["/usr/local/bin/qarness-worker", "review"]
CMD ["identify"]
