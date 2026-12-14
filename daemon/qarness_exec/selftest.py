"""Exercise the local worker images using isolated, disposable sibling containers."""

import json
import time
from collections.abc import Generator
from contextlib import contextmanager
from uuid import uuid4

from .engine import CONTAINER_ID, Engine, EngineError, json_object

_WORKER_USER = "10001:10001"
_OWNER_LABEL = "org.qarness.daemon.instance"
_PROBE = (
    "test -e /engine || test -e /var/run/docker.sock || test -e /state/keys || "
    'test -e /state/journal || test -e /state/evidence || test -n "${DOCKER_HOST+x}"'
)


@contextmanager
def _worker(
    engine: Engine,
    owner: str,
    ref: str,
    image_id: str,
    command: list[str],
    *,
    entrypoint: list[str] | None = None,
) -> Generator[str]:
    name = f"qarness-selftest-{uuid4().hex}"
    host_config = {
        "NetworkMode": "none",
        "ReadonlyRootfs": True,
        "CapDrop": ["ALL"],
        "SecurityOpt": ["no-new-privileges"],
        "RestartPolicy": {"Name": "no", "MaximumRetryCount": 0},
        "AutoRemove": False,
        "Privileged": False,
    }
    body: dict[str, object] = {
        "Image": ref,
        "Cmd": command,
        "User": _WORKER_USER,
        "Labels": {_OWNER_LABEL: owner},
        "HostConfig": {**host_config, "LogConfig": {"Type": "json-file"}},
    }
    if entrypoint is not None:
        body["Entrypoint"] = entrypoint
    target = name
    try:
        created = engine.object("POST", f"/containers/create?name={name}", body)
        container_id = created.get("Id")
        if not isinstance(container_id, str) or CONTAINER_ID.fullmatch(container_id) is None:
            raise EngineError("ENGINE_RESPONSE_INVALID", "invalid Docker worker container ID")
        target = container_id
        info = engine.inspect_container(container_id)
        actual = json_object(info.get("HostConfig"))
        config = json_object(info.get("Config"))
        if (
            any(actual.get(key) != value for key, value in host_config.items())
            or any(
                actual.get(key) for key in ("Binds", "GroupAdd", "Mounts", "VolumesFrom", "CapAdd")
            )
            or info.get("Mounts") != []
            or config.get("User") != _WORKER_USER
            or json_object(config.get("Labels")).get(_OWNER_LABEL) != owner
        ):
            raise EngineError(
                "WORKER_ISOLATION_FAILED", "worker inspect differs from isolation spec"
            )
        if info.get("Image") != image_id or config.get("Image") != ref:
            raise EngineError(
                "WORKER_IMAGE_MISMATCH", "worker did not resolve to its release image"
            )
        engine.request("POST", f"/containers/{container_id}/start")
        yield container_id
    finally:
        try:
            # The name also covers a create request that reached Docker but lost its reply.
            engine.request("DELETE", f"/containers/{target}?force=true&v=true")
        except EngineError as error:
            if error.status != 404:
                raise EngineError(
                    "WORKER_CLEANUP_FAILED", "could not remove selftest worker"
                ) from error


def _stdout(engine: Engine, worker: str) -> bytes:
    raw = engine.request("GET", f"/containers/{worker}/logs?stdout=true")
    # With TTY disabled, Docker prefixes each log frame with an eight-byte header.
    output = bytearray()
    while raw:
        size = int.from_bytes(raw[4:8], "big")
        if len(raw) < 8 or len(raw) < 8 + size or raw[:4] != b"\x01\0\0\0":
            raise EngineError("ENGINE_RESPONSE_INVALID", "invalid Docker stdout frame")
        output.extend(raw[8 : 8 + size])
        raw = raw[8 + size :]
    return bytes(output)


def _expect_exit(engine: Engine, worker: str, status: int, probe: str) -> None:
    result = engine.object("POST", f"/containers/{worker}/wait?condition=not-running")
    if result.get("StatusCode") != status or result.get("Error"):
        raise EngineError("WORKER_TEST_FAILED", f"{probe} did not exit with status {status}")


def check_worker(engine: Engine, owner: str, role: str, ref: str, image_id: str) -> None:
    with _worker(engine, owner, ref, image_id, ["identify"]) as worker:
        _expect_exit(engine, worker, 0, "identify")
        try:
            identity: object = json.loads(_stdout(engine, worker))
        except json.JSONDecodeError, UnicodeError:
            raise EngineError("WORKER_TEST_FAILED", "identify did not return JSON") from None
        if identity != {"role": role, "worker_protocol": "1.0.0"}:
            raise EngineError(
                "WORKER_TEST_FAILED", "identify returned an unexpected role or protocol"
            )

    with _worker(engine, owner, ref, image_id, ["-c", _PROBE], entrypoint=["/bin/sh"]) as worker:
        _expect_exit(engine, worker, 1, "protected path probe")

    with _worker(engine, owner, ref, image_id, ["hold"]) as worker:
        # Wait for the worker's signal handler to be installed before sending SIGTERM.
        deadline = time.monotonic() + 5
        while _stdout(engine, worker) != b"holding\n":
            if time.monotonic() >= deadline:
                raise EngineError("WORKER_TEST_FAILED", "hold worker did not become ready")
            time.sleep(0.05)
        engine.request("POST", f"/containers/{worker}/kill?signal=SIGTERM")
        _expect_exit(engine, worker, 0, "hold after SIGTERM")
