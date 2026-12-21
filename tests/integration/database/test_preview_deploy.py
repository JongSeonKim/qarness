import json
import logging

from dataclasses import replace
from email.message import Message
from hashlib import sha256
from io import BytesIO
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, Mock
from urllib.error import HTTPError

import pytest

from deploy import preview, preview_bootstrap
from deploy import preview_target as target
from tests.fixtures.preview_deploy import BUCKET, OUTSIDE_BUCKET, git
from tests.fixtures.preview_postgres import INSTALLER_PASSWORD, ROOT_PASSWORD

if TYPE_CHECKING:
    from urllib.request import Request

    from asyncpg import Connection

    from tests.fixtures.preview_deploy import PreviewDeployment

pytestmark = [pytest.mark.integration, pytest.mark.preview]
SCHEMA = preview.PREVIEW_SCHEMA
DIGEST_QUERY = f"SELECT obj_description('{SCHEMA}.alembic_version'::regclass, 'pg_class')"
COMMENT_QUERY = f"SELECT obj_description('{SCHEMA}'::regnamespace, 'pg_namespace')"


async def test_preview_adopts_prepared_schema(preview_deployment: PreviewDeployment) -> None:
    """Adopt the previous empty preparation only when its identity and saved app login match."""
    deployment = preview_deployment
    password = '5' * 64
    deployment.security.items[target.APP_PASSWORD] = password
    await deployment.sql(
        f"CREATE SCHEMA {SCHEMA}; COMMENT ON SCHEMA {SCHEMA} IS '{deployment.target.prepared_comment}';"
        f"CREATE ROLE {target.PREVIEW_APP_ROLE} LOGIN NOINHERIT PASSWORD '{target.scram_verifier(password)}';"
        f'GRANT USAGE ON SCHEMA {SCHEMA} TO {target.PREVIEW_APP_ROLE};'
        f'ALTER DEFAULT PRIVILEGES IN SCHEMA {SCHEMA} GRANT TRUNCATE ON TABLES TO {target.PREVIEW_APP_ROLE};'
    )
    oid = await deployment.scalar(f"SELECT '{SCHEMA}'::regnamespace::oid")
    assert await deployment.call() == 0
    assert await deployment.scalar(f"SELECT '{SCHEMA}'::regnamespace::oid") == oid
    assert await deployment.scalar(COMMENT_QUERY) == deployment.target.schema_comment('complete')
    assert deployment.security.writes == 0
    assert (
        await deployment.scalar(f"SELECT has_table_privilege('{target.PREVIEW_APP_ROLE}', '{SCHEMA}.role', 'TRUNCATE')")
        is False
    )


async def test_preview_committed_build_and_replacement(
    preview_deployment: PreviewDeployment, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    """Fetch origin/dev, build only its commit, and preserve data across image-only failures and retries."""
    deployment = preview_deployment
    old = git(deployment.repo, 'rev-parse', 'HEAD')
    new = deployment.next_commit()
    (deployment.repo / 'build-proof.txt').write_text('uncommitted')
    (deployment.repo / 'worktree-only.txt').write_text('untracked')
    assert await deployment.call() == 0
    assert deployment.fly.state()['built'] == {'sha': new, 'tracked': 'next commit', 'untracked': False}
    assert await deployment.scalar(COMMENT_QUERY) == deployment.target.schema_comment('complete')
    assert (
        await deployment.scalar(DIGEST_QUERY) == sha256((deployment.repo / preview.BASELINE).read_bytes()).hexdigest()
    )
    assert deployment.security.writes == 1

    await deployment.add_owner_data()
    deployment.writes.clear()
    deployment.fly.update(fail_deploy=True, events=[])
    assert await deployment.call(old) == 1
    deployment.fly.update(fail_deploy=False)
    assert await deployment.call(old) == 0
    assert deployment.fly.state()['built'] == {'sha': old, 'tracked': 'committed', 'untracked': False}
    assert await deployment.owner_data() == ('owner-fixture', True)
    assert await deployment.scalar(COMMENT_QUERY) == deployment.target.schema_comment('complete')
    assert deployment.security.writes == 1
    assert deployment.writes == []
    assert [entry[0] for entry in deployment.fly.state()['events']] == ['deploy'] * 4
    output = capsys.readouterr()
    assert output.out.splitlines() == [
        f'{deployment.target.origin} {new} initialized',
        f'{deployment.target.origin} {old} image_replaced',
    ]
    assert output.err == 'deploy: failed\n'
    for credential in deployment.security.items.values():
        assert credential not in output.out + output.err + caplog.text


@pytest.mark.parametrize(
    ('failure', 'completed'),
    [
        (name, True)
        for name in ('fly', 'machine_channel', 'bucket', 'schema', 'db_id', 'marker', 'database', 'app_login')
    ]
    + [('db_id', False), ('marker', False)],
)
async def test_preview_refuses_unverified_targets(
    preview_deployment: PreviewDeployment,
    failure: str,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    *,
    completed: bool,
) -> None:
    """Stop before any writes when an identity, the DB lock or the specified Fly CLI cannot be verified."""
    deployment = preview_deployment
    assert await deployment.call() == 0
    if not completed:
        await deployment.sql(f"COMMENT ON SCHEMA {SCHEMA} IS '{deployment.target.schema_comment('initializing')}'")
    await deployment.add_owner_data()
    deployment.writes.clear()
    deployment.fly.update(events=[])
    match failure:
        case 'fly':
            deployment.fly.update(app='different-app')
        case 'machine_channel':
            machines = deployment.fly.state()['machines']
            machines[0]['config']['env']['DEPLOYMENT_CHANNEL'] = 'production'
            deployment.fly.update(machines=machines)
        case 'bucket':
            root = await deployment.server.connect('fixture_root', ROOT_PASSWORD)
            try:
                await root.execute('UPDATE storage.buckets SET public = true')
            finally:
                await root.close()
        case 'schema':
            await deployment.sql(f"COMMENT ON SCHEMA {SCHEMA} IS 'different-target'")
        case 'db_id':
            await deployment.sql(f"UPDATE {SCHEMA}.instance SET instance_id = 'different-instance'")
        case 'marker':
            deployment.s3.put_object(Bucket=BUCKET, Key=target.MARKER, Body=target.INSTANCE_ID.encode() + b'\n')
            deployment.writes.clear()
        case 'database':
            monkeypatch.setattr(preview, 'read_target', lambda _: replace(deployment.target, database='other'))
        case 'app_login':
            deployment.security.items[target.APP_PASSWORD] = 'f' * 64
    comment = await deployment.scalar(COMMENT_QUERY)
    assert await deployment.call('--reset') == 1
    assert await deployment.scalar(COMMENT_QUERY) == comment
    assert await deployment.owner_data() == ('owner-fixture', True)
    assert deployment.fly.state()['events'] == []
    assert deployment.writes == [] and deployment.security.writes == 1
    assert len(capsys.readouterr().err.splitlines()) == 1


async def test_preview_lock_and_explicit_cli(preview_deployment: PreviewDeployment) -> None:
    """Fail without writes when a second process holds the lock or the fixture executable is missing."""
    deployment = preview_deployment
    connection = await deployment.server.connect('postgres', INSTALLER_PASSWORD)
    try:
        async with connection.transaction():
            assert await connection.fetchval(preview.INSTALL_LOCK_SQL)
            assert await deployment.call('--reset') == 1
        assert await connection.fetchval(preview.LOCK_SQL)
        assert await deployment.call('--reset') == 1
    finally:
        await connection.close()
    deployment.fly.executable.unlink()
    assert await deployment.call('--reset') == 1
    assert deployment.fly.state()['events'] == []
    assert deployment.security.writes == 0 and deployment.writes == []
    assert await deployment.scalar(f"SELECT to_regnamespace('{SCHEMA}')") is None


@pytest.mark.parametrize('failure', ['stop', 'recheck'])
async def test_preview_rechecks_after_stop(
    preview_deployment: PreviewDeployment, failure: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Keep the data and completion record when the machine stays live or its identity changes on stop."""
    deployment = preview_deployment
    assert await deployment.call() == 0
    await deployment.add_owner_data()
    deployment.writes.clear()
    deployment.fly.update(leave_running=failure == 'stop', change_on_stop=failure == 'recheck')
    assert await deployment.call('--reset') == 1
    assert await deployment.owner_data() == ('owner-fixture', True)
    assert deployment.writes == []
    assert await deployment.scalar(COMMENT_QUERY) == deployment.target.schema_comment('complete')
    assert capsys.readouterr().err == (
        'stop: target_changed_or_running\n' if failure == 'stop' else 'fly_target: machine_mismatch\n'
    )


@pytest.mark.parametrize('hash_problem', ['missing_comment', 'missing_table'])
async def test_preview_requires_reset_for_unreadable_hash(
    preview_deployment: PreviewDeployment, hash_problem: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Require an explicit reset for an unreadable baseline and preserve unrelated resources."""
    deployment = preview_deployment
    assert await deployment.call() == 0
    await deployment.add_owner_data()
    await deployment.sql('CREATE TABLE public.outside_preview (id int); INSERT INTO public.outside_preview VALUES (7)')
    await deployment.sql(
        f'COMMENT ON TABLE {SCHEMA}.alembic_version IS NULL'
        if hash_problem == 'missing_comment'
        else f'DROP TABLE {SCHEMA}.alembic_version'
    )
    deployment.writes.clear()
    deployment.fly.update(events=[])
    assert await deployment.call() == 1
    assert capsys.readouterr().err == 'database: baseline_digest_unreadable\n'
    assert await deployment.owner_data() == ('owner-fixture', True)
    assert deployment.writes == [] and deployment.fly.state()['events'] == []
    assert await deployment.call('--reset') == 0
    assert await deployment.owner_data() == (None, False)
    assert await deployment.scalar('SELECT id FROM public.outside_preview') == 7
    assert deployment.s3.get_object(Bucket=OUTSIDE_BUCKET, Key='sentinel')['Body'].read() == b'outside'
    assert await deployment.scalar(COMMENT_QUERY) == deployment.target.schema_comment('complete')


@pytest.mark.parametrize('failure', ['clear', 'migrate', 'verify_seed', 'write_marker', 'stage_secrets', 'deploy'])
async def test_preview_resumes_initialization_from_new_commit(
    preview_deployment: PreviewDeployment,
    failure: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Resume each interrupted reset with the new commit and no duplicate data."""
    deployment = preview_deployment
    assert await deployment.call() == 0
    await deployment.add_owner_data()
    new = deployment.next_commit(baseline_changes=True)
    secret = deployment.security.items[target.S3_SECRET]

    def fail(*_args: object) -> None:
        logging.error('Fake SDK leak %s', secret)
        raise RuntimeError(secret)

    with monkeypatch.context() as fault:
        match failure:
            case 'clear':
                fault.setattr(preview, 'clear_bucket', fail)
            case 'migrate':
                fault.setattr(preview, 'migrate', AsyncMock(side_effect=fail))
            case 'verify_seed':
                fault.setattr(preview, 'record_install', AsyncMock(side_effect=fail))
            case 'write_marker':
                fault.setattr(preview, 'write_marker', fail)
            case 'stage_secrets':
                fault.setattr(preview.Fly, 'stage_secrets', fail)
            case 'deploy':
                deployment.fly.update(fail_deploy=True)
        assert await deployment.call(new) == 1

    assert await deployment.scalar(COMMENT_QUERY) == deployment.target.schema_comment('initializing')
    deployment.fly.update(fail_deploy=False)
    latest = deployment.next_commit(baseline_changes=True)
    assert latest != new
    assert await deployment.call() == 0
    assert deployment.fly.state()['built']['sha'] == latest
    assert await deployment.owner_data() == (None, False)
    assert await deployment.scalar(f'SELECT count(*) FROM {SCHEMA}.instance') == 1
    assert (
        await deployment.scalar(DIGEST_QUERY) == sha256((deployment.repo / preview.BASELINE).read_bytes()).hexdigest()
    )
    assert target.read_marker(deployment.s3, deployment.target) == target.INSTANCE_ID.encode()
    assert await deployment.scalar(COMMENT_QUERY) == deployment.target.schema_comment('complete')
    captured = capsys.readouterr()
    assert len(captured.err.splitlines()) == 1
    assert secret not in captured.out + captured.err + caplog.text


async def test_preview_refuses_cross_schema_cascade(preview_deployment: PreviewDeployment) -> None:
    """Reject external dependencies before deleting evidence or dropping dependent objects."""
    deployment = preview_deployment
    assert await deployment.call() == 0
    await deployment.add_owner_data()
    await deployment.sql(f'CREATE VIEW public.outside_preview AS SELECT code FROM {SCHEMA}.role')
    deployment.writes.clear()
    assert await deployment.call('--reset') == 1
    assert await deployment.owner_data() == ('owner-fixture', True)
    assert await deployment.scalar("SELECT to_regclass('public.outside_preview') IS NOT NULL") is True
    assert deployment.writes == []
    await deployment.sql('DROP VIEW public.outside_preview')
    await deployment.sql(f"CREATE FUNCTION {SCHEMA}.preserve_round(int) RETURNS int LANGUAGE sql AS 'SELECT $1'")
    assert await deployment.call('--reset') == 1
    assert await deployment.scalar(f'SELECT {SCHEMA}.preserve_round(7)') == 7
    assert await deployment.owner_data() == ('owner-fixture', True)
    await deployment.sql(f'DROP FUNCTION {SCHEMA}.preserve_round(int)')
    assert await deployment.call() == 0


async def test_preview_requires_verified_database_tls(
    preview_deployment: PreviewDeployment, capsys: pytest.CaptureFixture[str]
) -> None:
    """Reject untrusted CAs and wrong TLS hostnames before writing to any target."""
    deployment = preview_deployment
    for ca, hostname in ((deployment.server.wrong_ca, 'localhost'), (deployment.server.ca, '127.0.0.1')):
        deployment.ca = ca
        deployment.database_host = hostname
        assert await deployment.call() == 1
        assert capsys.readouterr().err == 'database: failed\n'
    assert await deployment.scalar(f"SELECT to_regnamespace('{SCHEMA}')") is None
    assert deployment.fly.state()['events'] == []
    assert deployment.writes == [] and deployment.security.writes == 0


@pytest.mark.parametrize('drift', ['createdb', 'missing_admin_option'])
async def test_preview_refuses_unsafe_app_role(
    preview_deployment: PreviewDeployment, drift: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Treat excess app grants or lost installer authority as target mismatches."""
    deployment = preview_deployment
    assert await deployment.call() == 0
    role = target.PREVIEW_APP_ROLE
    root = await deployment.server.connect('fixture_root', ROOT_PASSWORD)
    try:
        await root.execute(
            f'ALTER ROLE {role} CREATEDB' if drift == 'createdb' else f'REVOKE ADMIN OPTION FOR {role} FROM postgres'
        )
    finally:
        await root.close()
    deployment.fly.update(events=[])
    deployment.writes.clear()
    assert await deployment.call('--reset') == 1
    assert capsys.readouterr().err == 'database: existing_role_mismatch\n'
    assert deployment.fly.state()['events'] == []
    assert deployment.writes == [] and deployment.security.writes == 1


@pytest.mark.parametrize('resource', ['bucket', 'machine'])
async def test_preview_refuses_nonempty_first_install(
    preview_deployment: PreviewDeployment, resource: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """An uncreated schema requires a vacant bucket and Fly app even on reset."""
    deployment = preview_deployment
    if resource == 'bucket':
        deployment.s3.put_object(Bucket=BUCKET, Key='existing-object', Body=b'already in use')
    else:
        deployment.fly.update(
            machines=[
                {
                    'id': 'abcdef',
                    'region': 'nrt',
                    'state': 'stopped',
                    'config': {'env': deployment.target.machine_env, 'services': [{'autostart': False}]},
                }
            ]
        )
    deployment.writes.clear()
    assert await deployment.call('--reset') == 1
    assert capsys.readouterr().err == 'target: first_install_not_empty\n'
    assert await deployment.scalar(f"SELECT to_regnamespace('{SCHEMA}')") is None
    assert deployment.fly.state()['events'] == []
    assert deployment.writes == [] and deployment.security.writes == 0


async def test_preview_resumes_with_only_storage_marker(preview_deployment: PreviewDeployment) -> None:
    """Reinstall an initializing target with a verified marker and no surviving database identity."""
    deployment = preview_deployment
    assert await deployment.call() == 0
    await deployment.sql(f"COMMENT ON SCHEMA {SCHEMA} IS '{deployment.target.schema_comment('initializing')}'")
    await deployment.sql(f'DROP TABLE {SCHEMA}.instance')
    await deployment.add_owner_data()
    assert await deployment.call(deployment.next_commit(baseline_changes=True)) == 0
    assert await deployment.scalar(f'SELECT instance_id FROM {SCHEMA}.instance') == target.INSTANCE_ID
    assert await deployment.owner_data() == (None, False)
    assert target.read_marker(deployment.s3, deployment.target) == target.INSTANCE_ID.encode()


async def test_preview_install_child_checks_parent_lock(preview_deployment: PreviewDeployment) -> None:
    """An install subprocess refuses to migrate once its parent's advisory lock is gone."""
    deployment = preview_deployment
    await deployment.sql(f'CREATE SCHEMA {SCHEMA}')
    (deployment.repo / preview.CA_FILE).write_bytes(deployment.server.ca.read_bytes())
    sha = git(deployment.repo, 'rev-parse', 'HEAD')
    parent = await deployment.server.connect('postgres', INSTALLER_PASSWORD)
    try:
        assert await parent.fetchval(preview.LOCK_SQL)
        assert await parent.fetchval("SELECT pg_advisory_unlock(hashtextextended('qarness-preview', 0))")
        with pytest.raises(RuntimeError):
            await preview.migrate(parent, deployment.repo, deployment.target, INSTALLER_PASSWORD, sha)
        assert await deployment.scalar(f"SELECT to_regclass('{SCHEMA}.instance')") is None
        # The same subprocess and target can install when the declared parent owns the lock.
        assert await parent.fetchval(preview.LOCK_SQL)
        await preview.migrate(parent, deployment.repo, deployment.target, INSTALLER_PASSWORD, sha)
        assert await deployment.scalar(f'SELECT instance_id FROM {SCHEMA}.instance') == target.INSTANCE_ID
    finally:
        await parent.close()


async def test_preview_connection_close_does_not_override_outcome(
    preview_deployment: PreviewDeployment, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Keep the successful result and preserve the original code on failure when database close raises."""
    deployment = preview_deployment
    connect = preview.connect_database

    async def connect_with_failing_close(*args: Any) -> Connection:
        connection = await connect(*args)

        async def close() -> None:
            await connection.close()
            raise OSError('synthetic failure during database close')

        return Mock(wraps=connection, close=close)

    monkeypatch.setattr(preview, 'connect_database', connect_with_failing_close)
    assert await deployment.call() == 0
    assert capsys.readouterr().out.endswith(' initialized\n')
    deployment.fly.update(fail_deploy=True)
    assert await deployment.call() == 1
    captured = capsys.readouterr()
    assert not captured.out and captured.err == 'deploy: failed\n'


@pytest.mark.parametrize(
    ('output', 'reason'),
    [
        ('docker_unavailable', 'local_image: docker_unavailable'),
        ('missing_digest', 'build: image_digest_missing'),
        ('conflicting_digest', 'build: image_digest_conflict'),
        ('summary_digest_only', None),
    ],
)
async def test_preview_prepares_image_before_writing(
    preview_deployment: PreviewDeployment,
    output: str,
    reason: str | None,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Require local Docker before the remote build and an unambiguous digest before writing."""
    deployment = preview_deployment
    if output == 'docker_unavailable':
        docker = Mock(side_effect=[b'unix:///fixture/docker.sock\n', RuntimeError()])
        monkeypatch.setattr(preview_bootstrap, 'command', docker)
        monkeypatch.setattr(preview, 'check_local_docker', preview_bootstrap.check_local_docker)
    else:
        deployment.fly.update(**{output: True})
    if reason is None:
        assert await deployment.call() == 0
        assert capsys.readouterr().out.endswith(' initialized\n')
        assert deployment.fly.state()['machines'][0]['image_ref']['digest'] == deployment.fly.state()['digest']
    else:
        assert await deployment.call() == 1
        captured = capsys.readouterr()
        assert not captured.out and captured.err == reason + '\n'
        events = deployment.fly.state()['events']
        if output == 'docker_unavailable':
            assert events == []
        else:
            assert len(events) == 1 and '--build-only' in events[0]
        assert await deployment.scalar(f"SELECT to_regnamespace('{SCHEMA}')") is None
        assert deployment.writes == [] and deployment.security.writes == 0


@pytest.mark.parametrize(
    ('failure', 'reason', 'paths'),
    [
        ('digest', 'deploy: machine_image_mismatch', []),
        ('sha', 'public: health_mismatch (200)', ['/health']),
        ('ready', 'public: not_ready (200)', ['/health', '/ready']),
        ('login', 'public: admin_credentials_rejected (401)', ['/health', '/ready', '/api/v1/console/login']),
    ],
)
async def test_preview_does_not_complete_unaccepted_image(
    preview_deployment: PreviewDeployment,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    failure: str,
    reason: str,
    paths: list[str],
) -> None:
    """Reject a mismatched machine or public response before writing completion."""
    deployment = preview_deployment
    deployment.fly.update(wrong_machine_digest=failure == 'digest')
    sha = git(deployment.repo, 'rev-parse', 'HEAD')
    requests: list[str] = []

    class Response(BytesIO):
        status = 200

    def open_public(request: Request, *, timeout: float) -> Response:
        assert timeout > 0
        assert request.host == f'{deployment.target.app}.fly.dev'
        assert request.get_header('Origin') == deployment.target.origin
        requests.append(request.selector)
        if request.selector == '/health':
            payload = {'status': 'ok', 'buildCommit': '0' * 40 if failure == 'sha' else sha}
        elif request.selector == '/ready':
            payload = {'state': 'admin_required' if failure == 'ready' else 'ready'}
        else:
            assert request.selector == '/api/v1/console/login' and request.get_method() == 'POST'
            assert isinstance(request.data, bytes)
            if json.loads(request.data) != {
                'email': deployment.security.items[target.ADMIN_EMAIL],
                'password': deployment.security.items[target.ADMIN_PASSWORD],
            }:
                pytest.fail('Login request did not use the synthetic credential pair')
            raise HTTPError(
                request.full_url, 401, 'Unauthorized', Message(), BytesIO(b'{"code":"INVALID_CREDENTIALS"}')
            )
        return Response(json.dumps(payload).encode())

    monkeypatch.setattr(preview, 'accept_public', preview_bootstrap.accept_public)
    monkeypatch.setattr(preview_bootstrap, 'build_opener', lambda *_: Mock(open=open_public))
    # Allow a retry on credential failure if the implementation erroneously treats it as transient.
    monkeypatch.setattr(preview_bootstrap, 'STARTUP_SECONDS', 1 if failure == 'login' else 0)
    assert await deployment.call(sha) == 1
    output = capsys.readouterr()
    assert not output.out and output.err == reason + '\n'
    assert requests == paths
    assert await deployment.scalar(COMMENT_QUERY) == deployment.target.schema_comment('initializing')
