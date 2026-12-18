# syntax=docker/dockerfile:1.19

FROM docker.io/chrislusf/seaweedfs:4.53@sha256:ccad23e18639c8b98cee17e7100b95830a06077b56d8e5b006d6dcf8ec5e94a0 AS upstream

FROM scratch
COPY --from=upstream --exclude=usr/bin/weed-worker --exclude=usr/bin/weed-vector / /
LABEL author="Chris Lu" \
    org.opencontainers.image.description="SeaweedFS contains storage for blobs, objects, files, and data lake." \
    org.opencontainers.image.licenses="Apache-2.0" \
    org.opencontainers.image.revision="4ab66fb76da83700739f5839e62fcaf15fb7d02a" \
    org.opencontainers.image.source="https://github.com/seaweedfs/seaweedfs" \
    org.opencontainers.image.title="seaweedfs" \
    org.opencontainers.image.url="https://github.com/seaweedfs/seaweedfs" \
    org.opencontainers.image.vendor="Chris Lu" \
    org.opencontainers.image.version="4.53"
EXPOSE 7333 8333 9333 19333 8888 18888 8080 18080
VOLUME ["/data"]
WORKDIR /data
ENTRYPOINT ["/entrypoint.sh"]
CMD ["mini", "-dir=/data"]
