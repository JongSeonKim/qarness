"""Build, resolve, and check the daemon and test worker images."""

import argparse
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import TypedDict, cast

from qarness_release.images import PinnedImage, parse_pinned_image

ROOT = Path(__file__).resolve().parents[1]
PLATFORMS = ("linux/arm64", "linux/amd64")
DOCKERFILES = {
    "daemon": "deploy/images/daemon/Dockerfile",
    "tc": "workers/tc/Dockerfile",
    "review": "workers/review/Dockerfile",
}
INDEX_TYPES = (
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
)
MANIFEST_TYPES = (
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
)
# E05 release contract Image pattern (vault aa6b88e).
RELEASE_IMAGE_PATTERN = re.compile(
    r"^ghcr\.io/jongseonkim/qarness-runner/(test|production)/(daemon|tc|review)"
    r"@sha256:[0-9a-f]{64}$"
)
SOURCE = "https://github.com/JongSeonKim/qarness-runner"
PROTOCOL = "1.0.0"
REVISION = re.compile(r"[0-9a-f]{40}")
LOCAL_HELP = r"""Local registry setup (the release reference syntax omits ports):
  Publish the registry:2 image pinned in AGENTS.md on host port 80.
  Use --registry localhost.
  Docker treats localhost as an insecure HTTP registry.
  docker buildx create --name qarness-local --driver docker-container \
    --driver-opt network=host --buildkitd-config deploy/images/buildkitd.toml --use
  That config enables HTTP and insecure mode for localhost in BuildKit.
"""


class ImageRefs(TypedDict):
    pushed: str
    release: str


def _object(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return cast("dict[str, object]", value)


def _repository(registry: str, channel: str, role: str) -> str:
    repository = f"{registry}/jongseonkim/qarness-runner/{channel}/{role}"
    parse_pinned_image(f"{repository}@sha256:{'0' * 64}")
    if "/" in registry:
        raise ValueError("expected a registry host without a path or port")
    return repository


def _revision(value: str) -> str:
    if REVISION.fullmatch(value) is None:
        raise argparse.ArgumentTypeError("expected a full 40-character lowercase Git SHA")
    return value


def _version() -> str:
    with (ROOT / "pyproject.toml").open("rb") as project:
        return cast("str", tomllib.load(project)["project"]["version"])


def _docker(*args: str, capture: bool = True) -> str:
    result = subprocess.run(  # noqa: S603
        ["docker", *args],  # noqa: S607 (use Docker from PATH)
        cwd=ROOT,
        text=True,
        stdout=subprocess.PIPE if capture else sys.stderr,
        stderr=subprocess.PIPE if capture else None,
        check=False,
    )
    if result.returncode:
        detail = (result.stderr or result.stdout or "").strip()
        raise ValueError(f"docker {' '.join(args)} exited {result.returncode}: {detail}")
    return result.stdout or ""


def build(registry: str, channel: str, revision: str, push: bool) -> None:
    version = _version()
    tag = f"v{version}-{revision[:12]}"
    for role, dockerfile in DOCKERFILES.items():
        ref = f"{_repository(registry, channel, role)}:{tag}"
        _docker(
            "buildx",
            "build",
            "--platform",
            ",".join(PLATFORMS),
            "--provenance=false",
            "--sbom=false",
            "--file",
            dockerfile,
            "--build-arg",
            f"REVISION={revision}",
            "--build-arg",
            f"VERSION={version}",
            "--tag",
            ref,
            *(("--push",) if push else ()),
            ".",
            capture=False,
        )
    print(tag)


def _raw_manifest(ref: str) -> dict[str, object]:
    return _object(json.loads(_docker("buildx", "imagetools", "inspect", "--raw", ref)))


def parse_index(index: object, repository: str) -> dict[str, str]:
    """Select platform manifests, explicitly ignoring unknown/unknown attestations."""
    document = _object(index)
    manifests = document.get("manifests")
    if document.get("schemaVersion") != 2 or document.get("mediaType") not in INDEX_TYPES:
        raise ValueError("expected a schema 2 image index")
    if not isinstance(manifests, list):
        raise ValueError("expected a list of manifest descriptors")

    refs: dict[str, str] = {}
    for value in cast("list[object]", manifests):
        descriptor = _object(value)
        platform = _object(descriptor.get("platform"))
        name = f"{platform.get('os')}/{platform.get('architecture')}"
        if name == "unknown/unknown":
            continue
        if name not in PLATFORMS:
            raise ValueError(f"unexpected platform {name}")
        if name in refs:
            raise ValueError(f"duplicate platform {name}")
        if descriptor.get("mediaType") not in MANIFEST_TYPES:
            raise ValueError(f"{name} descriptor must reference an image manifest")
        digest = descriptor.get("digest")
        if not isinstance(digest, str):
            raise ValueError(f"{name} descriptor lacks a digest")
        ref = f"{repository}@{digest}"
        parse_pinned_image(ref)
        refs[name] = ref
    if missing := sorted(set(PLATFORMS) - refs.keys()):
        raise ValueError(f"missing platforms: {', '.join(missing)}")
    return refs


def _release_ref(pushed: PinnedImage) -> str:
    return f"ghcr.io/{pushed.repository}@{pushed.digest}"


def digests(registry: str, channel: str, tag: str) -> dict[str, dict[str, ImageRefs]]:
    refs: dict[str, dict[str, ImageRefs]] = {platform: {} for platform in PLATFORMS}
    for role in DOCKERFILES:
        repository = _repository(registry, channel, role)
        for platform, ref in parse_index(_raw_manifest(f"{repository}:{tag}"), repository).items():
            release = _release_ref(parse_pinned_image(ref))
            if RELEASE_IMAGE_PATTERN.fullmatch(release) is None:
                raise ValueError(f"{platform}/{role}: release reference violates the E05 contract")
            refs[platform][role] = {"pushed": ref, "release": release}
    return refs


def validate_digests(document: object) -> tuple[dict[tuple[str, str], str], list[str]]:
    refs: dict[tuple[str, str], str] = {}
    seen: dict[str, str] = {}
    data = _object(document)
    errors = [f"unexpected platform {extra}" for extra in sorted(data.keys() - set(PLATFORMS))]
    for platform in PLATFORMS:
        try:
            roles = _object(data.get(platform))
        except ValueError:
            errors.append(f"{platform}: expected an object of role references")
            continue
        errors.extend(
            f"{platform}: unexpected role {extra}"
            for extra in sorted(roles.keys() - DOCKERFILES.keys())
        )
        for role in DOCKERFILES:
            name = f"{platform}/{role}"
            try:
                pair = _object(roles.get(role))
                ref = pair.get("pushed")
                if not isinstance(ref, str):
                    raise ValueError("expected a digest-pinned pushed reference")
                pushed = parse_pinned_image(ref)
            except ValueError as error:
                errors.append(f"{name}: {error}")
                continue
            refs[platform, role] = ref
            release = pair.get("release")
            if not isinstance(release, str) or RELEASE_IMAGE_PATTERN.fullmatch(release) is None:
                errors.append(f"{name}: release reference violates the E05 contract")
            elif release != _release_ref(pushed):
                errors.append(f"{name}: pushed and release references must share a path and digest")
            if pushed.repository.rsplit("/", 1)[-1] != role:
                errors.append(f"{name}: pushed repository must end in /{role}")

            digest = pushed.digest
            if digest in seen:
                errors.append(f"{name}: digest {digest} is also used by {seen[digest]}")
            else:
                seen[digest] = name
    return refs, errors


def validate_inspect(document: object, platform: str, role: str, version: str) -> list[str]:
    info = _object(document)
    config = _object(info.get("Config"))
    labels_value = config.get("Labels")
    labels = _object(labels_value) if labels_value is not None else {}
    actual_platform = f"{info.get('Os')}/{info.get('Architecture')}"
    errors: list[str] = []
    if actual_platform != platform:
        errors.append(f"platform is {actual_platform}, expected {platform}")
    user = config.get("User")
    if user not in ("10001", "10001:10001"):
        errors.append(f"image user is {user!r}, expected UID 10001")
    if config.get("Volumes"):
        errors.append("image declares volumes")
    for label, expected in {
        "org.qarness.role": role,
        "org.qarness.protocol": PROTOCOL,
        "org.qarness.worker_protocol": PROTOCOL,
        "org.opencontainers.image.source": SOURCE,
        "org.opencontainers.image.version": version,
    }.items():
        if labels.get(label) != expected:
            errors.append(f"{label} is {labels.get(label)!r}, expected {expected!r}")
    revision = labels.get("org.opencontainers.image.revision")
    if not isinstance(revision, str) or REVISION.fullmatch(revision) is None:
        errors.append("org.opencontainers.image.revision must be a full Git SHA")
    return errors


def _check_image(ref: str, platform: str, role: str, version: str) -> list[str]:
    errors: list[str] = []
    try:
        manifest = _raw_manifest(ref)
        if (
            manifest.get("schemaVersion") != 2
            or manifest.get("mediaType") not in MANIFEST_TYPES
            or not isinstance(manifest.get("config"), dict)
            or not isinstance(manifest.get("layers"), list)
        ):
            raise ValueError("digest must reference a platform image manifest")
        _docker("pull", "--platform", platform, ref)
    except (ValueError, OSError) as error:
        return [str(error)]

    try:
        info: object = json.loads(_docker("image", "inspect", "--format", "{{json .}}", ref))
        errors.extend(validate_inspect(info, platform, role, version))
    except (ValueError, OSError) as error:
        errors.append(str(error))

    try:
        daemon = role == "daemon"
        output = _docker(
            "run",
            "--rm",
            "--pull=never",
            "--platform",
            platform,
            "--network",
            "none",
            "--read-only",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            *(("--tmpfs", "/tmp") if daemon else ()),  # noqa: S108 (container mount)
            ref,
            "--version" if daemon else "identify",
        ).splitlines()
        expected = (
            f"qarness-runner {version}"
            if daemon
            else {
                "role": role,
                "worker_protocol": PROTOCOL,
            }
        )
        if len(output) != 1 or (output[0] if daemon else json.loads(output[0])) != expected:
            errors.append(f"unexpected entrypoint output {output!r}, expected {expected!r}")
    except (ValueError, OSError) as error:
        errors.append(str(error))
    return errors


def check(path: Path) -> int:
    refs, errors = validate_digests(json.loads(path.read_text(encoding="utf-8")))
    version = _version()
    for (platform, role), ref in refs.items():
        failures = _check_image(ref, platform, role, version)
        name = f"{platform}/{role}"
        if failures:
            errors.extend(f"{name}: {failure}" for failure in failures)
        else:
            print(f"OK {name}")
    for error in errors:
        print(f"error: {error}", file=sys.stderr)
    return int(bool(errors))


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, epilog=LOCAL_HELP, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    build_parser = commands.add_parser(
        "build",
        help="Build a two-platform index for each role",
        epilog=LOCAL_HELP,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    digests_parser = commands.add_parser(
        "digests", help="Print pushed and GHCR release references for each platform manifest"
    )
    for target in (build_parser, digests_parser):
        target.add_argument("--registry", required=True)
        target.add_argument("--channel", required=True, choices=("test",))
    build_parser.add_argument("--revision", required=True, type=_revision)
    build_parser.add_argument("--push", action="store_true", help="Export images to the registry")
    digests_parser.add_argument("--tag", required=True)
    check_parser = commands.add_parser(
        "check", help="Pull and verify images using their pushed references"
    )
    check_parser.add_argument("--digests", type=Path, required=True)
    args = parser.parse_args()

    try:
        if args.command == "build":
            build(args.registry, args.channel, args.revision, args.push)
        elif args.command == "digests":
            print(json.dumps(digests(args.registry, args.channel, args.tag), indent=2))
        else:
            return check(args.digests)
    except (ValueError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
