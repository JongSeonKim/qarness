import logging

from dataclasses import replace
from hashlib import sha256
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import pytest

from deploy import preview
from deploy import preview_target as target
from tests.fixtures.preview_deploy import BUCKET, OUTSIDE_BUCKET, git
from tests.fixtures.preview_postgres import INSTALLER_PASSWORD, ROOT_PASSWORD

if TYPE_CHECKING:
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
    )
    oid = await deployment.scalar(f"SELECT '{SCHEMA}'::regnamespace::oid")
    assert await deployment.call() == 0
    assert await deployment.scalar(f"SELECT '{SCHEMA}'::regnamespace::oid") == oid
    assert await deployment.scalar(COMMENT_QUERY) == deployment.target.schema_comment('initializing')
    assert deployment.security.writes == 0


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
    assert await deployment.scalar(COMMENT_QUERY) == deployment.target.schema_comment('initializing')
    assert (
        await deployment.scalar(DIGEST_QUERY) == sha256((deployment.repo / preview.BASELINE).read_bytes()).hexdigest()
    )
    assert deployment.security.writes == 1

    await deployment.accept()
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
        f'{deployment.target.origin} {new} initializing',
        f'{deployment.target.origin} {old} image_replaced',
    ]
    assert output.err == 'deploy: failed\n'
    for credential in deployment.security.items.values():
        assert credential not in output.out + output.err + caplog.text


@pytest.mark.parametrize(
    'failure',
    ['fly', 'machine_channel', 'bucket', 'schema', 'db_id', 'marker', 'database', 'app_login'],
)
async def test_preview_refuses_unverified_targets(
    preview_deployment: PreviewDeployment,
    failure: str,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stop before any writes when an identity, the DB lock or the specified Fly CLI cannot be verified."""
    deployment = preview_deployment
    assert await deployment.call() == 0
    await deployment.accept()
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
    await deployment.accept()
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
    await deployment.accept()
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
    assert await deployment.scalar(COMMENT_QUERY) == deployment.target.schema_comment('initializing')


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
    await deployment.accept()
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
    assert await deployment.scalar(COMMENT_QUERY) == deployment.target.schema_comment('initializing')
    captured = capsys.readouterr()
    assert len(captured.err.splitlines()) == 1
    assert secret not in captured.out + captured.err + caplog.text


async def test_preview_refuses_cross_schema_cascade(preview_deployment: PreviewDeployment) -> None:
    """Reject external dependencies before deleting evidence or dropping dependent objects."""
    deployment = preview_deployment
    assert await deployment.call() == 0
    await deployment.accept()
    await deployment.add_owner_data()
    await deployment.sql(f'CREATE VIEW public.outside_preview AS SELECT code FROM {SCHEMA}.role')
    deployment.writes.clear()
    assert await deployment.call('--reset') == 1
    assert await deployment.owner_data() == ('owner-fixture', True)
    assert await deployment.scalar("SELECT to_regclass('public.outside_preview') IS NOT NULL") is True
    assert deployment.writes == []
    await deployment.sql('DROP VIEW public.outside_preview')
    assert await deployment.call() == 0
