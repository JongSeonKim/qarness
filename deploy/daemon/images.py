"""Build, resolve, and check the daemon and test worker images."""

import argparse
import json
import re
import subprocess
import sys
import tomllib

from pathlib import Path
from typing import TypedDict, cast

from qarness_protocol.images import RELEASE_IMAGE_PATTERN, parse_pinned_image

ROOT = Path(__file__).resolve().parents[2]
PLATFORMS = ('linux/arm64', 'linux/amd64')
DOCKERFILES = {
    'daemon': 'deploy/daemon/images/daemon/Dockerfile',
    'tc': 'workers/tc/Dockerfile',
    'review': 'workers/review/Dockerfile',
}
INDEX_TYPES = (
    'application/vnd.oci.image.index.v1+json',
    'application/vnd.docker.distribution.manifest.list.v2+json',
)
MANIFEST_TYPES = (
    'application/vnd.oci.image.manifest.v1+json',
    'application/vnd.docker.distribution.manifest.v2+json',
)
SOURCE = 'https://github.com/JongSeonKim/qarness-web'
PROTOCOL = '1.0.0'
REVISION = re.compile(r'[0-9a-f]{40}')
REGISTRY = 'ghcr.io'


class ImageRefs(TypedDict):
    pushed: str
    release: str


# Invalid document shapes use the same error handling as other invalid JSON values.
def _object(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError('expected a JSON object')  # ruff:ignore[type-check-without-type-error]
    return cast('dict[str, object]', value)


def _repository(registry: str, channel: str, role: str) -> str:
    repository = f'{registry}/jongseonkim/qarness-runner/{channel}/{role}'
    parse_pinned_image(f'{repository}@sha256:{"0" * 64}')
    if '/' in registry:
        raise ValueError('expected a registry host without a path or port')
    return repository


def _revision(value: str) -> str:
    if REVISION.fullmatch(value) is None:
        raise argparse.ArgumentTypeError('expected a full 40-character lowercase Git SHA')
    return value


def _version() -> str:
    with (ROOT / 'daemon/pyproject.toml').open('rb') as project:
        return cast('str', tomllib.load(project)['project']['version'])


def _docker(*args: str, capture: bool = True, stdin: str | None = None) -> str:
    result = subprocess.run(
        ['docker', *args],
        cwd=ROOT,
        text=True,
        input=stdin,
        stdout=subprocess.PIPE if capture else sys.stderr,
        stderr=subprocess.PIPE if capture else None,
        check=False,
    )
    if result.returncode:
        detail = (result.stderr or result.stdout or '').strip()
        raise ValueError(f'docker {" ".join(args)} exited {result.returncode}: {detail}')
    return result.stdout or ''


def prepare(layouts: Path, revision: str) -> None:
    """Build both platforms into local OCI layouts before registry isolation."""
    layouts.mkdir(parents=True, exist_ok=True)
    for role, dockerfile in DOCKERFILES.items():
        _docker(
            'buildx',
            'build',
            '--platform',
            ','.join(PLATFORMS),
            '--provenance=false',
            '--sbom=false',
            '--file',
            dockerfile,
            '--build-arg',
            f'REVISION={revision}',
            '--build-arg',
            f'VERSION={_version()}',
            '--output',
            f'type=oci,tar=false,dest={layouts / role}',
            '.',
            capture=False,
        )


def build(registry: str, channel: str, revision: str, layouts: Path, *, push: bool) -> None:
    """Assemble the prepared images with the isolated builder and export to the registry."""
    tag = f'v{_version()}-{revision[:12]}'
    for role in DOCKERFILES:
        layout = layouts.resolve() / role
        index = _object(json.loads((layout / 'index.json').read_bytes()))
        descriptors = index.get('manifests')
        if not isinstance(descriptors, list):
            raise ValueError(f'{role}: expected an OCI layout index')  # ruff:ignore[type-check-without-type-error]
        roots = cast('list[object]', descriptors)
        if len(roots) != 1:
            raise ValueError(f'{role}: expected one multi-platform root in the OCI layout')
        digest = _object(roots[0]).get('digest')
        if not isinstance(digest, str) or not re.fullmatch(r'sha256:[0-9a-f]{64}', digest):
            raise ValueError(f'{role}: invalid OCI layout root digest')
        repository = _repository(registry, channel, role)
        _docker(
            'buildx',
            'build',
            '--platform',
            ','.join(PLATFORMS),
            '--provenance=false',
            '--sbom=false',
            '--network=none',
            '--build-context',
            f'prepared=oci-layout://{layout}@{digest}',
            '--file',
            '-',
            '--tag',
            f'{repository}:{tag}',
            *(('--push',) if push else ()),
            '.',
            capture=False,
            stdin='FROM prepared\n',
        )
    print(tag)


def _raw_manifest(ref: str) -> dict[str, object]:
    return _object(json.loads(_docker('buildx', 'imagetools', 'inspect', '--raw', ref)))


def parse_index(index: object, repository: str) -> dict[str, str]:
    """Select platform manifests, explicitly ignoring unknown/unknown attestations."""
    document = _object(index)
    manifests = document.get('manifests')
    if document.get('schemaVersion') != 2 or document.get('mediaType') not in INDEX_TYPES:
        raise ValueError('expected a schema 2 image index')
    if not isinstance(manifests, list):
        raise ValueError('expected a list of manifest descriptors')  # ruff:ignore[type-check-without-type-error]

    refs: dict[str, str] = {}
    for value in cast('list[object]', manifests):
        descriptor = _object(value)
        platform = _object(descriptor.get('platform'))
        name = f'{platform.get("os")}/{platform.get("architecture")}'
        if name == 'unknown/unknown':
            continue
        if name not in PLATFORMS:
            raise ValueError(f'unexpected platform {name}')
        if name in refs:
            raise ValueError(f'duplicate platform {name}')
        if descriptor.get('mediaType') not in MANIFEST_TYPES:
            raise ValueError(f'{name} descriptor must reference an image manifest')
        digest = descriptor.get('digest')
        if not isinstance(digest, str):
            raise ValueError(f'{name} descriptor lacks a digest')  # ruff:ignore[type-check-without-type-error]
        ref = f'{repository}@{digest}'
        parse_pinned_image(ref)
        refs[name] = ref
    if missing := sorted(set(PLATFORMS) - refs.keys()):
        raise ValueError(f'missing platforms: {", ".join(missing)}')
    return refs


def digests(registry: str, channel: str, tag: str) -> dict[str, dict[str, ImageRefs]]:
    refs: dict[str, dict[str, ImageRefs]] = {platform: {} for platform in PLATFORMS}
    for role in DOCKERFILES:
        repository = _repository(registry, channel, role)
        for platform, ref in parse_index(_raw_manifest(f'{repository}:{tag}'), repository).items():
            if RELEASE_IMAGE_PATTERN.fullmatch(ref) is None:
                raise ValueError(f'{platform}/{role}: release reference violates the E05 contract')
            refs[platform][role] = {'pushed': ref, 'release': ref}
    return refs


def validate_digests(document: object) -> tuple[dict[tuple[str, str], str], list[str]]:
    refs: dict[tuple[str, str], str] = {}
    seen: dict[str, str] = {}
    data = _object(document)
    errors = [f'unexpected platform {extra}' for extra in sorted(data.keys() - set(PLATFORMS))]
    for platform in PLATFORMS:
        try:
            roles = _object(data.get(platform))
        except ValueError:
            errors.append(f'{platform}: expected an object of role references')
            continue
        errors.extend(f'{platform}: unexpected role {extra}' for extra in sorted(roles.keys() - DOCKERFILES.keys()))
        for role in DOCKERFILES:
            name = f'{platform}/{role}'
            try:
                pair = _object(roles.get(role))
                ref = pair.get('pushed')
                if not isinstance(ref, str):
                    raise ValueError('expected a digest-pinned pushed reference')  # ruff:ignore[type-check-without-type-error]
                pushed = parse_pinned_image(ref)
            except ValueError as error:
                errors.append(f'{name}: {error}')
                continue
            refs[platform, role] = ref
            release = pair.get('release')
            if not isinstance(release, str) or RELEASE_IMAGE_PATTERN.fullmatch(release) is None:
                errors.append(f'{name}: release reference violates the E05 contract')
            elif release != ref:
                errors.append(f'{name}: pushed and release references must be identical')
            if pushed.repository.rsplit('/', 1)[-1] != role:
                errors.append(f'{name}: pushed repository must end in /{role}')

            digest = pushed.digest
            if digest in seen:
                errors.append(f'{name}: digest {digest} is also used by {seen[digest]}')
            else:
                seen[digest] = name
    return refs, errors


def validate_inspect(document: object, platform: str, role: str, version: str) -> list[str]:
    info = _object(document)
    config = _object(info.get('Config'))
    labels_value = config.get('Labels')
    labels = _object(labels_value) if labels_value is not None else {}
    actual_platform = f'{info.get("Os")}/{info.get("Architecture")}'
    errors: list[str] = []
    if actual_platform != platform:
        errors.append(f'platform is {actual_platform}, expected {platform}')
    user = config.get('User')
    if user not in ('10001', '10001:10001'):
        errors.append(f'image user is {user!r}, expected UID 10001')
    if config.get('Volumes'):
        errors.append('image declares volumes')
    for label, expected in {
        'org.qarness.role': role,
        'org.qarness.protocol': PROTOCOL,
        'org.qarness.worker_protocol': PROTOCOL,
        'org.opencontainers.image.source': SOURCE,
        'org.opencontainers.image.version': version,
    }.items():
        if labels.get(label) != expected:
            errors.append(f'{label} is {labels.get(label)!r}, expected {expected!r}')
    revision = labels.get('org.opencontainers.image.revision')
    if not isinstance(revision, str) or REVISION.fullmatch(revision) is None:
        errors.append('org.opencontainers.image.revision must be a full Git SHA')
    return errors


def _check_image(ref: str, platform: str, role: str, version: str, *, pull: bool) -> list[str]:
    errors: list[str] = []
    if pull:
        try:
            manifest = _raw_manifest(ref)
            if (
                manifest.get('schemaVersion') != 2
                or manifest.get('mediaType') not in MANIFEST_TYPES
                or not isinstance(manifest.get('config'), dict)
                or not isinstance(manifest.get('layers'), list)
            ):
                raise ValueError('digest must reference a platform image manifest')
            _docker('pull', '--platform', platform, ref)
        except (ValueError, OSError) as error:
            return [str(error)]

    try:
        info: object = json.loads(_docker('image', 'inspect', '--format', '{{json .}}', ref))
        errors.extend(validate_inspect(info, platform, role, version))
    except (ValueError, OSError) as error:
        errors.append(str(error))

    try:
        daemon = role == 'daemon'
        output = _docker(
            'run',
            '--rm',
            '--pull=never',
            '--platform',
            platform,
            '--network',
            'none',
            '--read-only',
            '--cap-drop',
            'ALL',
            '--security-opt',
            'no-new-privileges',
            *(('--tmpfs', '/tmp') if daemon else ()),
            ref,
            '--version' if daemon else 'identify',
        ).splitlines()
        expected = (
            f'qarness-runner {version}'
            if daemon
            else {
                'role': role,
                'worker_protocol': PROTOCOL,
            }
        )
        if len(output) != 1 or (output[0] if daemon else json.loads(output[0])) != expected:
            errors.append(f'unexpected entrypoint output {output!r}, expected {expected!r}')
    except (ValueError, OSError) as error:
        errors.append(str(error))
    return errors


def check(path: Path, platform: str | None = None, *, pull: bool = True) -> int:
    refs, errors = validate_digests(json.loads(path.read_text(encoding='utf-8')))
    version = _version()
    for (target, role), ref in refs.items():
        if platform is not None and target != platform:
            continue
        failures = _check_image(ref, target, role, version, pull=pull)
        name = f'{target}/{role}'
        if failures:
            errors.extend(f'{name}: {failure}' for failure in failures)
        else:
            print(f'OK {name}')
    for error in errors:
        print(f'error: {error}', file=sys.stderr)
    return int(bool(errors))


def build_check(revision: str) -> int:
    """Build and verify each role on the local Engine without a registry push."""
    platform = _docker('version', '--format', '{{.Server.Os}}/{{.Server.Arch}}').strip()
    version = _version()
    errors: list[str] = []
    for role, dockerfile in DOCKERFILES.items():
        ref = f'qarness-ci-{role}:{revision}'
        _docker(
            'buildx',
            'build',
            '--load',
            '--platform',
            platform,
            '--file',
            str(dockerfile),
            '--tag',
            ref,
            '--build-arg',
            f'REVISION={revision}',
            '--build-arg',
            f'VERSION={version}',
            '.',
            capture=False,
        )
        failures = _check_image(ref, platform, role, version, pull=False)
        if failures:
            errors.extend(f'{platform}/{role}: {failure}' for failure in failures)
        else:
            print(f'OK {platform}/{role}')
    for error in errors:
        print(f'error: {error}', file=sys.stderr)
    return int(bool(errors))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    build_check_parser = commands.add_parser('build-check', help='Build and verify images on the local Engine')
    build_check_parser.add_argument('--revision', required=True, type=_revision)
    prepare_parser = commands.add_parser('prepare', help='Build local multi-platform OCI layouts')
    prepare_parser.add_argument('--layouts', type=Path, required=True)
    prepare_parser.add_argument('--revision', required=True, type=_revision)
    build_parser = commands.add_parser('build', help='Assemble and export prepared OCI layouts')
    build_parser.add_argument('--layouts', type=Path, required=True)
    digests_parser = commands.add_parser(
        'digests', help='Print pushed and GHCR release references for each platform manifest'
    )
    for target in (build_parser, digests_parser):
        target.add_argument('--registry', choices=(REGISTRY,), default=REGISTRY)
        target.add_argument('--channel', required=True, choices=('test',))
    build_parser.add_argument('--revision', required=True, type=_revision)
    build_parser.add_argument('--push', action='store_true', help='Export images to the registry')
    digests_parser.add_argument('--tag', required=True)
    check_parser = commands.add_parser('check', help='Pull and verify images using their pushed references')
    check_parser.add_argument('--digests', type=Path, required=True)
    check_parser.add_argument('--platform', choices=PLATFORMS)
    check_parser.add_argument('--local', action='store_true', help='Check already pulled images')
    args = parser.parse_args()

    try:
        if args.command == 'build-check':
            return build_check(args.revision)
        if args.command == 'prepare':
            prepare(args.layouts, args.revision)
        elif args.command == 'build':
            build(args.registry, args.channel, args.revision, args.layouts, push=args.push)
        elif args.command == 'digests':
            print(json.dumps(digests(args.registry, args.channel, args.tag), indent=2))
        else:
            return check(args.digests, args.platform, pull=not args.local)
    except (ValueError, OSError) as error:
        print(f'error: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
