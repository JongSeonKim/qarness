"""볼트의 설계 계약(E05·E01 contract.yaml, contract-tests.yaml)에서 묶음의 스키마와 경로표를 만든다.

볼트는 저장소 밖에 있으므로 `import_vault`(로컬 전용)가 지정한 볼트 커밋의 원본을 `contracts/source/`로
옮기고 원본 해시를 `provenance.json`에 적는다. 묶음 생성(`generate`)과 CI는 이 사본만 읽는다.
"""

import copy
import hashlib
import json
import re
import subprocess

from typing import TYPE_CHECKING, Any, cast

import yaml

from contracts.tooling.common import CONTRACTS_DIR, E01_ID, E05_ID, PROTOCOL, Json, read_json, write_json

if TYPE_CHECKING:
    from pathlib import Path

_BASE = 'Project/initiative-qarness-web-daemon/tickets'
E05_DIR = f'{_BASE}/epic-new-repos-launch-and-sunset/arch-epic-new-repos-launch-and-sunset'
E01_DIR = f'{_BASE}/epic-daemon-connection-readiness/arch-epic-daemon-connection-readiness'
# (볼트 경로, 묶음에서의 쓰임)
SOURCES = [
    (f'{E05_DIR}/contract.yaml', 'e05.schema.json의 Release·Signature와 참조 타입, x-bundle 규칙, x-release'),
    (
        f'{E05_DIR}/contract-tests.yaml',
        'E05 스키마·릴리스·매니페스트·파일 벡터와 묶음·설정 검사',
    ),
    (
        f'{E05_DIR}/arch-epic-new-repos-launch-and-sunset.md',
        '묶음 범위, SHA256SUMS 제외 규칙, GHCR 이름, 게시 절차(해석 근거)',
    ),
    (f'{E01_DIR}/contract.yaml', 'e01.schema.json, http.json(D/* 경로, 헤더, 인증, 오류, 시한, 세션 전이)'),
    (f'{E01_DIR}/contract-tests.yaml', 'E01 스키마·HTTP·상태·전이 벡터'),
    (f'{E01_DIR}/arch-epic-daemon-connection-readiness.md', '서명·난수·세션 규칙(해석 근거)'),
]
_REF = re.compile(r'^#/\$defs/([^/]+)')
_ROUTE = re.compile(r'^(GET|POST|PUT|DELETE) D/(.+)$')
# 콘솔 전용 타입. x-bundle.exclude의 console에 해당해 묶음 스키마에 없으므로 이 타입의 사례는 옮기지 않는다.
CONSOLE_TYPES = frozenset({'ApprovalView', 'ConsoleView', 'InstallOption', 'Health', 'Ready'})


SOURCE_DIR = CONTRACTS_DIR / 'source'
PROVENANCE = SOURCE_DIR / 'provenance.json'
# 저장소에 그대로 옮겨 두는 기계 판독 원본(볼트 경로 → contracts/source 아래 경로).
COPIES = {
    f'{E05_DIR}/contract.yaml': 'e05/contract.yaml',
    f'{E05_DIR}/contract-tests.yaml': 'e05/contract-tests.yaml',
    f'{E01_DIR}/contract.yaml': 'e01/contract.yaml',
    f'{E01_DIR}/contract-tests.yaml': 'e01/contract-tests.yaml',
}


class Source:
    """묶음을 만드는 원본. 저장소의 `contracts/source/` 사본을 읽고, 사본이 원본 기록의 해시와 같은지 확인한다."""

    def __init__(self, directory: Path = SOURCE_DIR) -> None:
        self.directory = directory
        self.provenance = read_json(directory / 'provenance.json')
        hashes = {entry['path']: entry['sha256'] for entry in self.provenance['files']}
        for vault_path, copy_path in COPIES.items():
            if hashlib.sha256(self.raw(vault_path)).hexdigest() != hashes[vault_path]:
                raise ValueError(f'{copy_path}가 provenance.json의 볼트 원본 해시와 다릅니다')

    def raw(self, path: str) -> bytes:
        return (self.directory / COPIES[path]).read_bytes()

    def yaml(self, path: str) -> dict[str, Any]:
        return cast('dict[str, Any]', yaml.safe_load(self.raw(path).decode('utf-8')))


def import_vault(vault_root: Path, commit: str, directory: Path = SOURCE_DIR) -> None:
    """볼트 커밋의 원본을 `contracts/source/`로 옮기고 원본 기록(provenance.json)을 쓴다.

    지정한 커밋의 파일을 `git show`로 읽어 볼트 작업 트리의 미커밋 변경이 섞이지 않게 한다.
    """

    def git(*args: str) -> bytes:
        return subprocess.run(['git', '-C', str(vault_root), *args], check=True, capture_output=True).stdout

    full = git('rev-parse', f'{commit}^{{commit}}').decode().strip()
    files = []
    for path, use in SOURCES:
        data = git('show', f'{full}:{path}')
        files.append({'path': path, 'sha256': hashlib.sha256(data).hexdigest(), 'use': use})
        if path in COPIES:
            (directory / COPIES[path]).parent.mkdir(parents=True, exist_ok=True)
            (directory / COPIES[path]).write_bytes(data)
    provenance = {
        'description': '대몬 계약 묶음을 만든 볼트 설계 계약. 해시는 볼트 커밋에 있는 원본 바이트의 SHA-256이다.',
        'vault_commit': commit,
        'vault_commit_sha': full,
        'files': files,
    }
    write_json(directory / 'provenance.json', provenance)


def _refs(node: Json) -> set[str]:
    found: set[str] = set()
    if isinstance(node, dict):
        for key, value in cast('dict[str, Json]', node).items():
            if key == '$ref' and isinstance(value, str) and (match := _REF.match(value)):
                found.add(match.group(1))
            else:
                found |= _refs(value)
    elif isinstance(node, list):
        for item in cast('list[Json]', node):
            found |= _refs(item)
    return found


def closure(defs: dict[str, Json], roots: set[str]) -> dict[str, Json]:
    """roots와 그 타입이 참조하는 모든 타입. 원본의 순서를 유지한다."""
    seen: set[str] = set()
    pending = [name for name in roots if name in defs]
    while pending:
        name = pending.pop()
        if name not in seen:
            seen.add(name)
            pending += sorted(_refs(defs[name]) - seen)
    return {name: copy.deepcopy(value) for name, value in defs.items() if name in seen}


def _absolute_refs(node: Json, schema_id: str) -> Json:
    if isinstance(node, dict):
        return {
            key: f'{schema_id}{value}'
            if key == '$ref' and isinstance(value, str) and value.startswith('#')
            else _absolute_refs(value, schema_id)
            for key, value in cast('dict[str, Json]', node).items()
        }
    if isinstance(node, list):
        return [_absolute_refs(item, schema_id) for item in cast('list[Json]', node)]
    return node


def device_routes(e05: dict[str, Any], e01: dict[str, Any]) -> list[dict[str, Json]]:
    """E01 x-http의 D/* 행. 콘솔(C/*) 행은 묶음에 넣지 않는다."""
    prefix = e01['x-prefix']['D']
    purposes = e05['x-bundle']['http_json']['route_purpose']
    routes: list[dict[str, Json]] = []
    for name, row in e01['x-http'].items():
        if not (match := _ROUTE.match(name)):
            continue
        route: dict[str, Json] = {'route': name, 'method': match.group(1), 'path': f'{prefix}/{match.group(2)}'}
        route |= {
            key: ({str(status): body for status, body in value.items()} if key == 'responses' else value)
            for key, value in row.items()
        }
        if name in purposes:
            route['purpose'] = purposes[name]
        routes.append(route)
    return routes


def _route_types(routes: list[dict[str, Json]]) -> set[str]:
    names: set[str] = set()
    for route in routes:
        names |= {route[key] for key in ('input', 'output') if key in route}
        names |= {body for body in cast('dict[str, Json]', route.get('responses', {})).values() if body}
    return names


def build_schemas(e05: dict[str, Any], e01: dict[str, Any]) -> tuple[Json, Json]:
    bundle = e05['x-bundle']
    roots = set(bundle['roots'])
    routes = device_routes(e05, e01)
    header_refs = _refs(e01['x-headers'])
    e05_schema = {
        '$schema': e05['$schema'],
        '$id': E05_ID,
        'title': '대몬 계약 1.0.0 · E05 릴리스 명세와 분리 서명',
        'description': '기기 쪽 자료형만 담는다. 서명 대상은 Release의 RFC 8785 정규화 UTF-8 바이트다.',
        'x-protocol': e05['x-protocol'],
        'x-daemon-prefix': e05['x-daemon-prefix'],
        'x-daemon-headers': e05['x-daemon-headers'],
        'x-bundle': e05['x-bundle'],
        'x-release': e05['x-release'],
        '$defs': closure(e05['$defs'], roots),
    }
    e01_schema = {
        '$schema': e01['$schema'],
        '$id': E01_ID,
        'title': '대몬 계약 1.0.0 · E01 기기 메시지',
        'description': 'D/* 경로의 입출력, SignedRequest, SessionProof, AssignmentModel, Observation, 공통 Error와 '
        '이들이 참조하는 타입. 콘솔·설정·작성 타입은 웹 OpenAPI에서 다룬다.',
        'x-protocol': e01['x-protocol'],
        '$defs': closure(e01['$defs'], roots | _route_types(routes) | header_refs),
    }
    return e05_schema, e01_schema


def build_http(e05: dict[str, Any], e01: dict[str, Any]) -> Json:
    runtime = e01['x-runtime']
    return {
        'protocol': e01['x-protocol'],
        'prefix': e01['x-prefix']['D'],
        'media_type': 'application/json',
        'charset': 'utf-8',
        'schema': E01_ID,
        'required_headers': e01['x-daemon-headers'],
        'headers': _absolute_refs(e01['x-headers'], E01_ID),
        'auth': {name: value for name, value in e01['x-auth'].items() if name != 'human'},
        'session_proof': {
            'headers': runtime['session_proof_headers'],
            'metadata_keys': runtime['metadata_keys'],
            'metadata_hash': runtime['metadata_hash'],
        },
        'error_body': f'{E01_ID}#/$defs/{e01["x-daemon-error-body"]}',
        'errors': {str(status): codes for status, codes in sorted(e01['x-errors'].items())},
        'update_required': e05['x-release']['reject'],
        'timing_seconds': e01['x-timing-seconds'],
        'request_validation': e01['x-request-validation'],
        'session': {'transition': runtime['transition'], 'active_conflict': runtime['active_conflict']},
        'routes': device_routes(e05, e01),
    }


def source_cases(vault: Source) -> list[tuple[str, str, int, str, bool, Json]]:
    """두 contract-tests.yaml의 자료형 사례: (계약, 스키마 id, 원본 순번, 타입, 기대, 값). 콘솔 타입은 뺀다."""
    cases: list[tuple[str, str, int, str, bool, Json]] = []
    for label, directory, schema_id in (('E05', E05_DIR, E05_ID), ('E01', E01_DIR, E01_ID)):
        tests = vault.yaml(f'{directory}/contract-tests.yaml')
        if tests['protocol'] != PROTOCOL:
            raise ValueError(f'{label} contract-tests.yaml의 protocol이 {PROTOCOL}이 아닙니다')
        for index, (name, ok, value) in enumerate(tests['cases']):
            if name not in CONSOLE_TYPES:
                cases.append((label, schema_id, index, name, ok, value))
    return cases


def source_transitions(vault: Source) -> list[tuple[int, str, str, str | None]]:
    tests = vault.yaml(f'{E01_DIR}/contract-tests.yaml')
    return [(index, state, event, expected) for index, (state, event, expected) in enumerate(tests['transitions'])]


def check_source(source: Source) -> list[str]:  # ruff:ignore[complex-structure] - 아키텍처 문서의 검사 순서
    """두 contract-tests.yaml의 모든 사례와 전이를 원본 계약 전체에 대해 검사한다(콘솔 타입 포함).

    E05 아키텍처 문서의 "1.0.0 계약 시험" 검사와 같은 규칙이다. 묶음 벡터는 기기 쪽 타입만 담으므로,
    콘솔 타입 사례까지 빠짐없이 도는 것은 이 검사가 맡는다. 문제 목록과 요약을 돌려준다.
    """
    from jsonschema import Draft202012Validator as V

    problems: list[str] = []
    e05, e01 = source.yaml(f'{E05_DIR}/contract.yaml'), source.yaml(f'{E01_DIR}/contract.yaml')
    for label, doc, tests in (
        ('E05', e05, source.yaml(f'{E05_DIR}/contract-tests.yaml')),
        ('E01', e01, source.yaml(f'{E01_DIR}/contract-tests.yaml')),
    ):
        V.check_schema(doc)
        defs, routes = doc['$defs'], doc['x-http']
        if not doc['x-protocol'] == tests['protocol'] == PROTOCOL:
            problems.append(f'{label}: protocol 불일치')
        for path, route in routes.items():
            if any(key in route for key in ('input', 'dispatch', 'query')) and 422 not in route['status']:
                problems.append(f'{label} {path}: 입력이 있는데 422가 없습니다')
            if ' D/' in path and 409 not in route['status']:
                problems.append(f'{label} {path}: 기기 경로에 409가 없습니다')
            problems += [
                f'{label} {path}: {route[key]} 타입이 없습니다'
                for key in ('input', 'output')
                if key in route and route[key] not in defs
            ]
        for index, (name, ok, value) in enumerate(tests['cases']):
            validator = V({'$defs': defs, '$ref': f'#/$defs/{name}'}, format_checker=V.FORMAT_CHECKER)
            if validator.is_valid(value) != ok:
                problems.append(f'{label} cases[{index}] {name}: 기대 {ok}')
        for state, event, expected in tests.get('transitions', []):
            if doc['x-runtime']['transition'][state].get(event) != expected:
                problems.append(f'{label} 전이 {state} --{event}--> 기대 {expected}')
    if e05['$defs']['Release']['properties']['linux_platform'] != e01['$defs']['Platform']:
        problems.append('Release.linux_platform과 E01 Platform이 다릅니다')
    if e05['x-release']['image_roles'] != ['daemon', 'tc', 'review']:
        problems.append('x-release.image_roles가 다릅니다')
    allowlist = ['protocol', 'contract_sha256', 'runner_release', 'linux_platform', 'manifest_sha256', 'channel']
    if e05['x-release']['allowlist'] != allowlist:
        problems.append('x-release.allowlist가 다릅니다')
    if not set(e05['x-bundle']['roots']) <= e05['$defs'].keys() | e01['$defs'].keys():
        problems.append('x-bundle.roots에 없는 타입이 있습니다')
    if not set(e01['x-runtime']['session_proof_headers']) <= set(e01['x-auth']['session']):
        problems.append('session_proof_headers가 x-auth.session에 없습니다')
    e05_tests = source.yaml(f'{E05_DIR}/contract-tests.yaml')
    problems += _check_registry(e05, e05_tests)
    problems += _check_setup_cases(e05, e01, e05_tests)
    return problems


def _setup_gate_result(gate: Json, state: str, method: str, path: str) -> tuple[int | str, str | None]:
    public = gate['public_read']
    if method in public['methods'] and (path in public['exact'] or path.startswith(public['prefix'])):
        return 'pass', None

    rule, api = gate[state], gate['api_paths']
    is_api = path == api['exact'] or path.startswith(api['prefix'])
    if state == 'pending':
        if f'{method} {path}' in rule['allow']:
            return 'pass', None
        result = rule['other_api' if is_api else 'other_html']
    elif state == 'unknown':
        result = rule['api' if is_api else 'other']
    else:
        page, submit = rule['setup_html'], rule['setup_api']
        if path == page['path'] or (page['include_descendants'] and path.startswith(page['path'] + '/')):
            result = page
        elif (method, path) == (submit['method'], submit['path']):
            result = submit
        elif path == submit['path'] or path.startswith(submit['path'] + '/'):
            return rule['setup_api_other_methods_or_descendants'], None
        else:
            return 'pass', None
    code = None if method == 'HEAD' and not gate['head_body'] else result.get('code')
    return result['status'], result.get('location', code)


def _check_setup_cases(e05: Json, e01: Json, tests: Json) -> list[str]:
    """웹 전용 설정 사례를 볼트 계약에서 판정한다."""
    from jsonschema import Draft202012Validator as V

    gate = e05['x-setup-gate']
    problems = [
        f'E05 setup_gate[{index}]: {state} {method} {path} 기대 {(status, value)}'
        for index, (state, method, path, status, value) in enumerate(tests['setup_gate'])
        if _setup_gate_result(gate, state, method, path) != (status, value)
    ]
    route = e05['x-http']['POST /api/v1/console/setup']
    for status, code in tests['setup_errors']:
        codes = route['errors'].get(status)
        if (
            status not in route['status']
            or code not in e05['x-errors'].get(status, [])
            or code not in (codes if isinstance(codes, list) else [codes])
        ):
            problems.append(f'E05 setup_errors: {(status, code)}가 설정 경로 또는 오류 목록에 없습니다')
    failure = gate['unknown']['api']
    validator = V({'$defs': e01['$defs'], '$ref': '#/$defs/Error'}, format_checker=V.FORMAT_CHECKER)
    for index, (ok, body) in enumerate(tests['unknown_api_errors']):
        accepted = validator.is_valid(body) and all(body.get(key) == failure[key] for key in ('code', 'retryable'))
        if accepted != ok:
            problems.append(f'E05 unknown_api_errors[{index}]: 기대 {ok}')
    return problems


def _check_registry(  # ruff:ignore[complex-structure] - 아키텍처 문서의 검사 순서
    release: dict[str, Any], vectors: dict[str, Any]
) -> list[str]:
    """GHCR 이름, ORAS 파일 구성, 채널·역할 교차, 매니페스트 유형 사례(E05 아키텍처 문서의 같은 검사)."""
    from jsonschema import Draft202012Validator as V

    problems: list[str] = []
    rules = release['x-release']
    artifact, bundle = rules['artifact'], release['x-bundle']['artifact']
    expected = {
        'candidate': bundle['candidate'] == 'ghcr.io/jongseonkim/qarness-web/contract-daemon:1.0.0-rc.N',
        'runner_lock': bundle['runner_lock'] == bundle['candidate'].split(':')[0] + '@sha256:{artifact_sha256}',
        'operator_pull': artifact['operator_pull'] == artifact['repository'] + '@sha256:{artifact_sha256}',
        'allowlist_manifest_sha256': artifact['allowlist_manifest_sha256'] == 'SHA256(raw-bytes-of-release.json)',
        'contract_sha256': release['x-bundle']['contract_sha256'] == 'SHA256(raw-bytes-of-SHA256SUMS)',
        'web_runner_registry_token': artifact['web_runner_registry_token'] is False,
    }
    problems += [f'x-bundle·x-release 규칙 {name}이 다릅니다' for name, ok in expected.items() if not ok]
    for ok, names in vectors['release_files']:
        if (sorted(names) == sorted(artifact['files_exactly'])) != ok:
            problems.append(f'release_files {names}: 기대 {ok}')
    schema = V({'$defs': release['$defs'], '$ref': '#/$defs/Release'})
    base = vectors['fixtures']['release']
    for channel in ('test', 'production'):
        root = 'ghcr.io/jongseonkim/qarness-runner/' + channel
        if artifact['repository'].format(channel=channel) != root + '/release':
            problems.append(f'{channel} 명세 저장소 이름이 다릅니다')
        refs = vectors['fixtures']['images' if channel == 'test' else 'production']
        for role, ref in refs.items():
            repo = rules['image_repository'].format(channel=channel, role=role)
            if not repo == root + '/' + role == ref.split('@')[0]:
                problems.append(f'{channel}/{role} 이미지 저장소 이름이 다릅니다')
            for other in (root + '/tc', root + '/review', root + '/daemon', root + '/release'):
                images = {**refs, role: ref.replace(repo, other)}
                if schema.is_valid({**base, 'channel': channel, 'images': images}) != (other == repo):
                    problems.append(f'{channel}/{role} 자리에 {other}: 스키마 판정이 다릅니다')
    for platform in ('linux/arm64', 'linux/amd64'):
        if (
            artifact['tag'].format(runner_release='r1', arch=artifact['arch'][platform])
            != 'r1-' + platform.split('/')[1]
        ):
            problems.append(f'{platform} 명세 태그 규칙이 다릅니다')
    policy = rules['image_verification']
    if not (policy['reject_index_or_list'] and policy['on_missing_evidence'] == 'reject'):
        problems.append('image_verification이 인덱스·증빙 누락을 거절하지 않습니다')
    for ok, media, index in vectors['manifest_cases']:
        body = manifest_body(media, index=index)
        ref = base['images']['tc'].split('@')[0] + '@sha256:' + hashlib.sha256(json.dumps(body).encode()).hexdigest()
        if not schema.is_valid({**base, 'images': {**base['images'], 'tc': ref}}):
            problems.append(f'manifest_cases {media}: 참조 문자열이 스키마를 통과하지 않습니다')
        if (body['mediaType'] in policy['allowed_manifest_types'] and 'manifests' not in body) != ok:
            problems.append(f'manifest_cases {media} index={index}: 기대 {ok}')
    return problems


def manifest_body(media: str | None, *, index: bool) -> dict[str, Any]:
    """manifest_cases 한 줄의 합성 레지스트리 응답 본문."""
    body: dict[str, Any] = {'schemaVersion': 2, 'mediaType': media}
    body.update({'manifests': []} if index else {'config': {}, 'layers': []})
    return body


def source_counts(source: Source) -> dict[str, int]:
    e05_tests = source.yaml(f'{E05_DIR}/contract-tests.yaml')
    e01_tests = source.yaml(f'{E01_DIR}/contract-tests.yaml')
    return {
        'e05_manifest_cases': len(e05_tests['manifest_cases']),
        'e05_release_files': len(e05_tests['release_files']),
        'e05_cases': len(e05_tests['cases']),
        'e01_cases': len(e01_tests['cases']),
        'e01_transitions': len(e01_tests.get('transitions', [])),
    }
