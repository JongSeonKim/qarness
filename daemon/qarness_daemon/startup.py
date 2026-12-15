"""Release and image verification, journal locking, and the daemon's idle lifecycle."""

import fcntl
import json
import os
import re
import signal
import socket
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO, cast
from urllib.parse import urlsplit

from qarness_exec.engine import CONTAINER_ID, IMAGE_ID, Engine, EngineError, json_object
from qarness_release.canonical import parse_json
from qarness_release.errors import ErrorCode, ReleaseError
from qarness_release.images import release_images

from .trust import ReleaseApproval, verify_approved_release

_RUNTIMES = {"macos": ("docker_desktop",), "linux": ("docker_rootless", "docker_dedicated")}
_MANIFEST_TYPES = {
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
}


class StartupError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class CheckedRelease:
    manifest_sha256: str
    container_id: str
    refs: dict[str, str]
    image_ids: dict[str, str]


def validate_install_args(origin: str, host_os: str, runtime: str) -> None:
    try:
        url = urlsplit(origin)
        valid_port = url.port is None or 0 < url.port <= 65535
    except ValueError:
        raise StartupError("ORIGIN_INVALID", "origin must be an HTTPS origin") from None
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username is not None
        or url.path not in ("", "/")
        or any(char.isspace() or ord(char) < 32 or char in "\\?#" for char in origin)
        or not valid_port
    ):
        raise StartupError("ORIGIN_INVALID", "origin must be an HTTPS origin")
    if runtime not in _RUNTIMES.get(host_os.lower(), ()):
        raise StartupError("RUNTIME_INVALID", "runtime is unsupported for the selected host OS")


def read_approved_metadata(approval: ReleaseApproval) -> CheckedMetadata:
    release = verify_approved_release(
        approval,
        Path(os.environ.get("QARNESS_RELEASE_MANIFEST", "/release/release.json")),
        Path(os.environ.get("QARNESS_RELEASE_SIGNATURE", "/release/release.sig")),
    )
    fields = cast("dict[str, object]", parse_json(release.canonical_bytes))
    platform = fields.get("linux_platform")
    if platform not in ("linux/amd64", "linux/arm64"):
        raise ReleaseError(ErrorCode.IMAGE_REF_INVALID, "invalid release linux_platform")
    refs = release_images(fields.get("images"), approval.channel)
    return CheckedMetadata(release.manifest_sha256, platform, refs)


@dataclass(frozen=True, slots=True)
class CheckedMetadata:
    manifest_sha256: str
    platform: str
    refs: dict[str, str]


def inspect_self(engine: Engine) -> dict[str, object]:
    # E01 uses Docker's default hostname, a prefix of this container's immutable ID.
    hostname = socket.gethostname()
    if re.fullmatch(r"[0-9a-f]{12,64}", hostname) is None:
        raise StartupError("IMAGE_REF_INVALID", "expected Docker's default container hostname")
    try:
        info = engine.inspect_container(hostname)
    except EngineError as error:
        if error.status == 404:
            raise StartupError(
                "IMAGE_REF_INVALID", "running daemon container was not found"
            ) from None
        raise
    container_id = info.get("Id")
    if (
        not isinstance(container_id, str)
        or CONTAINER_ID.fullmatch(container_id) is None
        or not container_id.startswith(hostname)
    ):
        raise StartupError("IMAGE_REF_INVALID", "Docker hostname did not resolve to this ID")
    return info


def check_images(
    engine: Engine, metadata: CheckedMetadata, own: dict[str, object]
) -> CheckedRelease:
    daemon_ref = metadata.refs["daemon"]
    raw_descriptor = own.get("ImageManifestDescriptor")
    descriptor = json_object(raw_descriptor) if raw_descriptor is not None else None
    if json_object(own.get("Config")).get("Image") != daemon_ref or (
        descriptor is not None
        and (
            descriptor.get("digest") != daemon_ref.rsplit("@", 1)[1]
            or descriptor.get("mediaType") not in _MANIFEST_TYPES
        )
    ):
        raise StartupError("IMAGE_REF_INVALID", "daemon was not started from its release digest")
    image_ids: dict[str, str] = {}
    for role, ref in metadata.refs.items():
        image = engine.inspect_image(role, ref)
        if f"{image.get('Os')}/{image.get('Architecture')}" != metadata.platform:
            raise StartupError("IMAGE_REF_INVALID", f"{role} image platform differs from release")
        config = json_object(image.get("Config"))
        labels = config.get("Labels")
        if (
            not isinstance(labels, dict)
            or cast("dict[str, object]", labels).get("org.qarness.role") != role
        ):
            raise StartupError("IMAGE_REF_INVALID", f"{role} image has an incorrect role label")
        image_id = image.get("Id")
        if not isinstance(image_id, str) or IMAGE_ID.fullmatch(image_id) is None:
            raise StartupError("ENGINE_RESPONSE_INVALID", f"invalid local {role} image ID")
        image_ids[role] = image_id
        if role == "daemon" and own.get("Image") != image_id:
            raise StartupError("IMAGE_REF_INVALID", "running daemon image ID differs from release")
    return CheckedRelease(
        metadata.manifest_sha256, cast("str", own["Id"]), metadata.refs, image_ids
    )


def _append(journal: TextIO, event: str, release: CheckedRelease) -> None:
    record = {
        "event": event,
        "container_id": release.container_id,
        "manifest_sha256": release.manifest_sha256,
        "time": datetime.now(UTC).isoformat(),
    }
    journal.write(json.dumps(record) + "\n")
    journal.flush()
    os.fsync(journal.fileno())


def _idle(release: CheckedRelease) -> None:
    stopped = False

    def stop(_signum: int, _frame: object) -> None:
        nonlocal stopped
        stopped = True

    term = signal.signal(signal.SIGTERM, stop)
    interrupt = signal.signal(signal.SIGINT, stop)
    try:
        print(
            json.dumps({"event": "ready", "manifest_sha256": release.manifest_sha256}), flush=True
        )
        while not stopped:
            time.sleep(0.1)
    finally:
        signal.signal(signal.SIGINT, interrupt)
        signal.signal(signal.SIGTERM, term)


def start(origin: str, host_os: str, runtime: str, approval: ReleaseApproval) -> None:
    metadata = read_approved_metadata(approval)
    validate_install_args(origin, host_os, runtime)
    engine = Engine.from_env()
    engine.ping()
    release = check_images(engine, metadata, inspect_self(engine))
    journal_dir = Path(os.environ.get("QARNESS_JOURNAL_DIR", "/state/journal"))
    try:
        with (journal_dir / "daemon.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise StartupError("JOURNAL_LOCKED", "journal is already in use") from None
            with (journal_dir / "daemon.jsonl").open("a", encoding="utf-8") as journal:
                _append(journal, "start", release)
                try:
                    _idle(release)
                finally:
                    _append(journal, "stop", release)
    except OSError:
        raise StartupError("JOURNAL_UNAVAILABLE", "could not access the daemon journal") from None
