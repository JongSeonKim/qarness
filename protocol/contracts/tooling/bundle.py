"""Build and verify the E01/E05 daemon contract candidate."""

import argparse
import base64
import json
import os
import re

from hashlib import sha256
from pathlib import Path
from typing import Any, cast

import yaml

from qarness_protocol.canonical import canonical_bytes

VERSION = '1.0.0'
CONTRACTS = Path(__file__).resolve().parents[1]
DEFAULT_BUNDLE = CONTRACTS / 'daemon' / VERSION
SOURCE = CONTRACTS / 'source'
PINNED_CONTRACT = CONTRACTS.parent / 'qarness_protocol' / 'release-contract.json'
SUMS = 'SHA256SUMS'
SCHEMA = 'schema.json'
SOURCE_FILES = {f'{epic}/{name}.yaml' for epic in ('e01', 'e05') for name in ('contract', 'contract-tests')}


def load_sources() -> tuple[dict[str, Any], dict[str, Any]]:
    """Load the four YAML source files only after verifying the recorded bytes."""
    provenance = json.loads((SOURCE / 'SOURCE.json').read_bytes())
    if (
        provenance['repository'] != 'JongSeonKim/qarness-bmad'
        or not re.fullmatch(r'[0-9a-f]{40}', provenance['commit'])
        or provenance['files'].keys() != SOURCE_FILES
    ):
        raise ValueError('invalid planning source record')
    sources: dict[str, Any] = {}
    for name, entry in provenance['files'].items():
        raw = (SOURCE / name).read_bytes()
        if sha256(raw).hexdigest() != entry['sha256']:
            raise ValueError(f'planning source checksum mismatch: {name}')
        sources[name] = yaml.safe_load(raw)
    return provenance, sources


def _references(value: object) -> set[str]:
    if isinstance(value, dict):
        fields = cast('dict[str, object]', value)
        ref = fields.get('$ref')
        if isinstance(ref, str):
            if not ref.startswith('#/$defs/'):
                raise ValueError(f'nonlocal schema reference: {ref}')
            return {ref.split('/')[2]}
        return set().union(*(_references(child) for child in fields.values()))
    if isinstance(value, list):
        return set().union(*(_references(child) for child in cast('list[object]', value)))
    return set()


def _schema(e01: dict[str, Any], e05: dict[str, Any], routes: dict[str, Any]) -> dict[str, Any]:
    defs = e05['$defs'] | e01['$defs']
    required = set(e05['x-bundle']['roots']) | _references(e01['x-headers'])
    for route in routes.values():
        required.update(route[key] for key in ('input', 'output') if key in route)
        required.update(name for name in route.get('responses', {}).values() if name)
    selected: dict[str, Any] = {}
    while required:
        name = required.pop()
        selected[name] = defs[name]
        required.update(_references(defs[name]) - selected.keys())
    return {'$schema': e01['$schema'], '$defs': selected}


def _http(e01: dict[str, Any], e05: dict[str, Any], routes: dict[str, Any]) -> dict[str, Any]:
    runtime = e01['x-runtime']
    auth = {route['auth'] for route in routes.values()} & e01['x-auth'].keys()
    return {
        'protocol': VERSION,
        'prefix': e01['x-prefix']['D'],
        'media_type': 'application/json',
        'charset': 'UTF-8',
        'schema': SCHEMA,
        'required_headers': e01['x-daemon-headers'],
        'headers': e01['x-headers'],
        'auth': {key: e01['x-auth'][key] for key in auth},
        'error_body': e01['x-daemon-error-body'],
        'errors': e01['x-errors'],
        'update_required': e05['x-release']['reject'],
        'timing_seconds': e01['x-timing-seconds'],
        'pairing': runtime['pairing'],
        'daemon_token': runtime['daemon_token'],
        'lease': runtime['lease'],
        'session': {key: runtime[key] for key in ('transition', 'active_conflict')},
        'request_validation': e01['x-request-validation'],
        'routes': [{'route': key, **route} for key, route in routes.items()],
    }


def _manifest_vectors(release: dict[str, Any], vectors: dict[str, Any]) -> list[dict[str, Any]]:
    fixture = vectors['manifest_fixture']
    platform, role = fixture['platform'], fixture['role']
    repository = release['image_repository'].format(channel='test', role=role)
    cases: list[dict[str, Any]] = []
    for i, (ok, media, index, evidence) in enumerate(vectors['manifest_cases'], 1):
        manifest: dict[str, Any] = {'schemaVersion': 2}
        if media is not None:
            manifest['mediaType'] = media
        if index:
            manifest['manifests'] = []
        if not index or evidence is not None:
            layer = 'docker' if media and 'docker.distribution' in media else 'oci'
            manifest['layers'] = [fixture['layers'][layer]]
        config = None
        if evidence is not None:
            manifest['config'] = evidence['descriptor']
            if evidence['blob'] is not None:
                config = base64.b64encode(evidence['blob'].encode()).decode()
        raw = canonical_bytes(manifest)
        cases.append({
            'id': f'manifest-case-{i:02}',
            'accept': ok,
            'role': role,
            'input': {
                'reference': f'{repository}@sha256:{sha256(raw).hexdigest()}',
                'manifest_b64': base64.b64encode(raw).decode(),
                'config_b64': config,
                'linux_platform': platform,
            },
        })
    mismatch = cases[0]['input'] | {'reference': f'{repository}@sha256:{"0" * 64}'}
    return [*cases, {'id': 'manifest-digest-mismatch', 'accept': False, 'role': role, 'input': mismatch}]


def bundle_files() -> dict[str, bytes]:
    provenance, sources = load_sources()
    device, release = (sources[f'{epic}/contract.yaml'] for epic in ('e01', 'e05'))
    e01, e05 = (sources[f'{epic}/contract-tests.yaml'] for epic in ('e01', 'e05'))
    spec = release['x-bundle']
    expected_source = {
        'repository': 'JongSeonKim/qarness',
        'package': 'qarness_protocol',
        'directory': f'protocol/contracts/daemon/{VERSION}/',
        'consumers': ['controller', 'daemon'],
    }
    if spec['source'] != expected_source or {
        device['x-protocol'],
        release['x-protocol'],
        e01['protocol'],
        e05['protocol'],
    } != {VERSION}:
        raise ValueError('unexpected E05 bundle source or protocol version')
    routes = {key: value for key, value in device['x-http'].items() if ' D/' in key}
    schema = _schema(device, release, routes)
    http = _http(device, release, routes)
    vectors = {
        'schema': [case for case in [*e01['cases'], *e05['cases']] if case[0] in schema['$defs']],
        'canonical': [e05['fixtures']['release'], e01['fixtures']['heartbeat']],
        'release': {
            'cases': e05['release_trust'],
            'allowlist': release['x-release']['allowlist'],
            'verification': spec['verification']['candidate_digest'],
        },
        'manifest': _manifest_vectors(release['x-release'], e05),
        'release-files': {'names': release['x-release']['artifact']['files_exactly'], 'cases': e05['release_files']},
        'http': e01['release_headers'],
        'state': {
            key: value
            for key, value in e01.items()
            if key not in ('protocol', 'fixtures', 'cases', 'release_headers', 'transitions')
        },
        'transition': e01['transitions'],
    }
    if set(vectors) != set(spec['vector_kinds']) or set(http) != set(spec['http_json']['required_blocks']):
        raise ValueError('bundle members differ from E05')
    if spec['checksums']['unlisted_exactly'] != [SUMS]:
        raise ValueError('unexpected checksum exclusions')
    fixtures = {
        'release': e05['fixtures'],
        'device': {
            key: value
            for key, value in e01['fixtures'].items()
            if key
            not in (
                'approval',
                'previous',
                'connected',
                'conflict',
                'pending',
                'claimable',
                'issued',
                'webLogin',
                'card',
            )
        },
    }
    files = {
        spec['checksums']['source_record']: {**provenance, 'bundle': expected_source},
        SCHEMA: schema,
        'http.json': http,
        spec['vector_fixtures']: fixtures,
        **{f'vectors/{kind}.json': value for kind, value in vectors.items()},
    }
    # YAML allows numeric HTTP status keys. In JSON these are strings.
    return {name: canonical_bytes(json.loads(json.dumps(value))) + b'\n' for name, value in files.items()}


def checksums(files: dict[str, bytes]) -> bytes:
    return b''.join(
        sha256(files[name]).hexdigest().encode('ascii') + b'  ' + name.encode('utf-8') + b'\n'
        for name in sorted(files, key=lambda value: value.encode('utf-8'))
    )


def build(directory: Path) -> str:
    files = bundle_files()
    sums = checksums(files)
    directory.mkdir(parents=True)
    for name, data in files.items():
        target = directory / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    (directory / SUMS).write_bytes(sums)
    return sha256(sums).hexdigest()


def verify(directory: Path, expected_sha256: str | None = None) -> str:
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError('candidate must be a bundle directory')
    files: dict[str, bytes] = {}
    for path in directory.rglob('*'):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise ValueError('candidate contains a nonregular entry')
        if path.is_file():
            files[path.relative_to(directory).as_posix()] = path.read_bytes()
    sums = files.pop(SUMS, None)
    if sums is None or sums != checksums(files):
        raise ValueError('candidate files do not match SHA256SUMS')
    digest = sha256(sums).hexdigest()
    if expected_sha256 is not None and digest != expected_sha256:
        raise ValueError('candidate contract_sha256 differs from the same-run build')
    if files != bundle_files():
        raise ValueError('candidate contents differ from the pinned E01/E05 source')
    return digest


def _runtime_contract(directory: Path, digest: str) -> bytes:
    return (
        canonical_bytes({
            'protocol': VERSION,
            'contract_sha256': digest,
            'schema': json.loads((directory / SCHEMA).read_bytes()),
        })
        + b'\n'
    )


def adopt(directory: Path) -> str:
    """Record the verified candidate as runtime wheel data outside the bundle."""
    digest = verify(directory)
    PINNED_CONTRACT.write_bytes(_runtime_contract(directory, digest))
    return digest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('build', 'verify', 'adopt'))
    parser.add_argument('directory', nargs='?', type=Path, default=DEFAULT_BUNDLE)
    parser.add_argument('--github-output', action='store_true')
    args = parser.parse_args()
    try:
        match args.action:
            case 'build':
                digest = build(args.directory)
            case 'adopt':
                digest = adopt(args.directory)
            case _:
                digest = verify(args.directory, os.environ.get('EXPECTED_CONTRACT_SHA256'))
                if PINNED_CONTRACT.read_bytes() != _runtime_contract(args.directory, digest):
                    raise ValueError('runtime release contract differs from the verified candidate; run adopt')
    except (OSError, ValueError) as error:
        parser.exit(1, f'contract bundle: {error}\n')
    if args.github_output:
        with Path(os.environ['GITHUB_OUTPUT']).open('a', encoding='utf-8') as output:
            print(f'source_sha={os.environ["GITHUB_SHA"]}', file=output)
            print(f'contract_sha256={digest}', file=output)
    print(digest)


if __name__ == '__main__':
    main()
