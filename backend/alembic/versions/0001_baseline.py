"""Initial controller schema and built-in seed data."""

from hashlib import sha256

import sqlalchemy as sa

from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0001'
down_revision: str | None = None
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        'account',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('kind', sa.Text(), nullable=False),
        sa.Column('owner_id', sa.Uuid(), nullable=True),
        sa.Column('email_norm', sa.Text(), nullable=True),
        sa.Column('password_hash', sa.Text(), nullable=True),
        sa.Column('status', sa.Text(), nullable=True),
        sa.Column('must_change_password', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('temporary_password_expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('temporary_password_used_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            'must_change_password = (temporary_password_expires_at IS NOT NULL) AND '
            '(temporary_password_used_at IS NULL OR temporary_password_expires_at IS NOT NULL)',
            name='ck_account_temporary_password',
        ),
        sa.Column('session_epoch', sa.Integer(), server_default='1', nullable=False),
        sa.CheckConstraint(
            "(kind = 'human' AND owner_id IS NULL AND email_norm IS NOT NULL AND password_hash IS NOT NULL)"
            " OR (kind <> 'human' AND owner_id IS NOT NULL AND email_norm IS NULL AND password_hash IS NULL)",
            name='ck_account_credentials',
        ),
        sa.CheckConstraint("kind IN ('human', 'daemon', 'author')", name='ck_account_kind'),
        sa.CheckConstraint(
            "(kind = 'author' AND status IS NULL)"
            " OR (kind <> 'author' AND status IS NOT NULL AND status IN ('active', 'disabled'))",
            name='ck_account_status',
        ),
        sa.CheckConstraint('session_epoch >= 1', name='ck_account_session_epoch'),
        sa.ForeignKeyConstraint(['owner_id'], ['account.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('email_norm'),
        sa.UniqueConstraint('owner_id', 'kind'),
    )
    op.create_table(
        'author_key',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('account_id', sa.Uuid(), nullable=False),
        sa.Column('digest', sa.LargeBinary(32), nullable=False),
        sa.Column('issued_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint('octet_length(digest) = 32', name='ck_author_key_digest_length'),
        sa.ForeignKeyConstraint(['account_id'], ['account.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('digest'),
    )
    op.create_index(
        'uq_author_key_active_account',
        'author_key',
        ['account_id'],
        unique=True,
        postgresql_where=sa.text('revoked_at IS NULL'),
    )
    op.create_table(
        'audit',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('actor_id', sa.Uuid(), nullable=True),
        sa.Column('event', sa.Text(), nullable=False),
        sa.Column('source', sa.Text(), nullable=False),
        sa.Column('subject_type', sa.Text(), nullable=True),
        sa.Column('subject_id', sa.Uuid(), nullable=True),
        sa.Column('project_id', sa.Uuid(), nullable=True),
        sa.Column('request_id', sa.Uuid(), nullable=False),
        sa.Column('outcome', sa.Text(), nullable=False),
        sa.Column('reason_code', sa.Text(), nullable=True),
        sa.Column('at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('metadata', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        'uq_audit_install_guide_request',
        'audit',
        ['event', 'request_id'],
        unique=True,
        postgresql_where=sa.text("event = 'install_guide_url_changed'"),
    )
    op.create_index('ix_audit_at_id', 'audit', ['at', 'id'])
    op.create_index('ix_audit_request_at_id', 'audit', ['request_id', 'at', 'id'])
    op.create_index('ix_audit_project_at_id', 'audit', ['project_id', 'at', 'id'])
    op.create_index('ix_audit_actor_at_id', 'audit', ['actor_id', 'at', 'id'])
    op.create_index('ix_audit_subject_at_id', 'audit', ['subject_type', 'subject_id', 'at', 'id'])
    op.create_table(
        'evidence_rule',
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('body_hash', sa.Text(), nullable=False),
        sa.Column('body', sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint('revision'),
    )
    op.create_table(
        'guide',
        sa.Column('role', sa.Text(), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('body_hash', sa.Text(), nullable=False),
        sa.Column('body', sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint('role', 'revision'),
    )
    op.create_table(
        'instance',
        sa.Column('singleton', sa.Boolean(), nullable=False),
        sa.Column('instance_id', sa.Text(), nullable=False),
        sa.CheckConstraint('singleton', name='ck_instance_singleton'),
        sa.PrimaryKeyConstraint('singleton'),
    )
    op.create_table('permission', sa.Column('code', sa.Text(), nullable=False), sa.PrimaryKeyConstraint('code'))
    op.create_table('role', sa.Column('code', sa.Text(), nullable=False), sa.PrimaryKeyConstraint('code'))
    op.create_table(
        'account_permission',
        sa.Column('account_id', sa.Uuid(), nullable=False),
        sa.Column('code', sa.Text(), nullable=False),
        sa.Column('effect', sa.Text(), nullable=False),
        sa.CheckConstraint("effect IN ('allow', 'deny')", name='ck_account_permission_effect'),
        sa.ForeignKeyConstraint(['account_id'], ['account.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['code'], ['permission.code']),
        sa.PrimaryKeyConstraint('account_id', 'code'),
    )
    op.create_table(
        'account_role',
        sa.Column('account_id', sa.Uuid(), nullable=False),
        sa.Column('role', sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(['account_id'], ['account.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['role'], ['role.code']),
        sa.PrimaryKeyConstraint('account_id', 'role'),
    )
    op.create_table(
        'agent_profile',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('owner_id', sa.Uuid(), nullable=False),
        sa.Column('kind', sa.Text(), nullable=False),
        sa.Column('name', sa.Text(), nullable=False),
        sa.Column('name_key', sa.Text(), nullable=True),
        sa.Column('revision', sa.Integer(), server_default='0', nullable=False),
        sa.Column('provider', sa.Text(), nullable=True),
        sa.Column('model', sa.Text(), nullable=True),
        sa.Column('effort', sa.Text(), nullable=True),
        sa.Column('memo', sa.Text(), server_default='', nullable=False),
        sa.Column('archived_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("kind IN ('tc_default', 'review_default', 'custom')", name='ck_agent_profile_kind'),
        sa.CheckConstraint('revision >= 0', name='ck_agent_profile_revision'),
        sa.CheckConstraint(
            "(revision = 0 AND kind <> 'custom' AND provider IS NULL AND model IS NULL AND effort IS NULL)"
            ' OR (revision >= 1 AND provider IS NOT NULL AND model IS NOT NULL)',
            name='ck_agent_profile_value',
        ),
        sa.CheckConstraint("provider IN ('claude', 'codex')", name='ck_agent_profile_provider'),
        sa.CheckConstraint("effort IN ('low', 'medium', 'high', 'xhigh')", name='ck_agent_profile_effort'),
        sa.CheckConstraint("kind <> 'custom' OR name_key IS NOT NULL", name='ck_agent_profile_name_key'),
        sa.CheckConstraint("kind = 'custom' OR archived_at IS NULL", name='ck_agent_profile_builtin_kept'),
        sa.ForeignKeyConstraint(['owner_id'], ['account.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        'uq_agent_profile_builtin',
        'agent_profile',
        ['owner_id', 'kind'],
        unique=True,
        postgresql_where=sa.text("kind <> 'custom'"),
    )
    op.create_index(
        'uq_agent_profile_custom_name',
        'agent_profile',
        ['owner_id', 'name_key'],
        unique=True,
        postgresql_where=sa.text("kind = 'custom' AND archived_at IS NULL"),
    )
    op.create_table(
        'provider_policy',
        sa.Column('owner_id', sa.Uuid(), nullable=False),
        sa.Column('provider', sa.Text(), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('enabled', sa.Boolean(), nullable=False),
        sa.CheckConstraint("provider IN ('claude', 'codex')", name='ck_provider_policy_provider'),
        sa.CheckConstraint('revision >= 0', name='ck_provider_policy_revision'),
        sa.CheckConstraint('revision > 0 OR enabled', name='ck_provider_policy_unsaved_enabled'),
        sa.ForeignKeyConstraint(['owner_id'], ['account.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('owner_id', 'provider'),
    )
    op.create_table(
        'role_permission',
        sa.Column('role', sa.Text(), nullable=False),
        sa.Column('code', sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(['code'], ['permission.code']),
        sa.ForeignKeyConstraint(['role'], ['role.code']),
        sa.PrimaryKeyConstraint('role', 'code'),
    )

    op.create_table(
        'project',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('project_key', sa.Text(), nullable=False),
        sa.Column('name', sa.Text(), nullable=False),
        sa.Column('retired_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("project_key ~ '^[A-Z][A-Z0-9]{1,11}$'", name='ck_project_key'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('project_key'),
    )
    op.create_table(
        'account_project',
        sa.Column('account_id', sa.Uuid(), nullable=False),
        sa.Column('project_id', sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(['account_id'], ['account.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['project_id'], ['project.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('account_id', 'project_id'),
    )
    op.create_index('ix_account_project_project_id', 'account_project', ['project_id'])
    op.create_table(
        'session',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('account_id', sa.Uuid(), nullable=False),
        sa.Column('digest', sa.Text(), nullable=False),
        sa.Column('epoch', sa.Integer(), nullable=False),
        sa.Column('scope', sa.Text(), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("scope IN ('full', 'password_change')", name='ck_session_scope'),
        sa.CheckConstraint('epoch >= 1', name='ck_session_epoch'),
        sa.ForeignKeyConstraint(['account_id'], ['account.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('digest'),
    )
    op.create_index('ix_session_account_id', 'session', ['account_id'])
    op.create_table(
        'login_failure',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('email_key', sa.Text(), nullable=False),
        sa.Column('ip_key', sa.Text(), nullable=False),
        sa.Column('at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_login_failure_at', 'login_failure', ['at'])
    op.create_index('ix_login_failure_email_at', 'login_failure', ['email_key', 'at'])
    op.create_index('ix_login_failure_ip_at', 'login_failure', ['ip_key', 'at'])
    op.create_table(
        'daemon_owner',
        sa.Column('owner_id', sa.Uuid(), nullable=False),
        sa.Column('last_epoch', sa.Integer(), server_default='0', nullable=False),
        sa.Column('view_version', sa.Integer(), server_default='1', nullable=False),
        sa.Column('setup_completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('view_digest', sa.LargeBinary(32), nullable=True),
        sa.Column('view_due_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('announced_connection', sa.Text(), server_default='none', nullable=False),
        sa.Column('announced_session_id', sa.Text(), nullable=True),
        sa.CheckConstraint(
            "announced_connection IN ('none', 'connected', 'unconfirmed', 'offline', 'update_required', "
            "'reconnect_required', 'disconnected')",
            name='ck_daemon_owner_announced_connection',
        ),
        sa.CheckConstraint(
            "announced_connection <> 'none' OR announced_session_id IS NULL",
            name='ck_daemon_owner_announced_session',
        ),
        sa.CheckConstraint('octet_length(view_digest) = 32', name='ck_daemon_owner_view_digest_length'),
        sa.CheckConstraint('last_epoch >= 0', name='ck_daemon_owner_last_epoch'),
        sa.CheckConstraint('view_version >= 1', name='ck_daemon_owner_view_version'),
        sa.ForeignKeyConstraint(['owner_id'], ['account.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('owner_id'),
    )
    op.create_table(
        'daemon_pairing',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('intent', sa.Text(), nullable=False),
        sa.Column('login_method', sa.Text(), nullable=False),
        sa.Column('device_id', sa.Text(), nullable=False),
        sa.Column('device_name', sa.Text(), nullable=False),
        sa.Column('os', sa.Text(), nullable=False),
        sa.Column('arch', sa.Text(), nullable=False),
        sa.Column('checked_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('owner_id', sa.Uuid(), nullable=True),
        sa.Column('state', sa.Text(), nullable=False),
        sa.Column('approved_epoch', sa.Integer(), nullable=True),
        sa.Column('approved_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('exchanged_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('fail_reason', sa.Text(), nullable=True),
        sa.Column('epoch', sa.Integer(), nullable=True),
        sa.Column('resume_owner_id', sa.Uuid(), nullable=True),
        sa.Column('resume_epoch', sa.Integer(), nullable=True),
        sa.Column('device_proven', sa.Boolean(), server_default=sa.text('false'), nullable=False),
        sa.Column('redirect_uri', sa.Text(), nullable=True),
        sa.Column('state_value', sa.Text(), nullable=True),
        sa.Column('code_challenge', sa.Text(), nullable=True),
        sa.Column('code_hash', sa.LargeBinary(32), nullable=True),
        sa.Column('code_expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('device_code_hash', sa.LargeBinary(32), nullable=True),
        sa.Column('user_code_hash', sa.LargeBinary(32), nullable=True),
        sa.Column('last_poll_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('poll_interval', sa.Integer(), server_default='5', nullable=False),
        sa.CheckConstraint("intent IN ('register', 'replace', 'resume')", name='ck_daemon_pairing_intent'),
        sa.CheckConstraint("login_method IN ('browser', 'device_code')", name='ck_daemon_pairing_login_method'),
        sa.CheckConstraint(
            "state IN ('prepared', 'bound', 'approved', 'completed', 'canceled', 'failed')",
            name='ck_daemon_pairing_state',
        ),
        sa.CheckConstraint(
            "(state = 'failed' AND fail_reason IN ('expired', 'changed'))"
            " OR (state <> 'failed' AND fail_reason IS NULL)",
            name='ck_daemon_pairing_fail_reason',
        ),
        sa.CheckConstraint('approved_epoch IS NULL OR approved_epoch >= 0', name='ck_daemon_pairing_approved_epoch'),
        sa.CheckConstraint('epoch IS NULL OR epoch >= 1', name='ck_daemon_pairing_epoch'),
        sa.CheckConstraint('resume_epoch IS NULL OR resume_epoch >= 1', name='ck_daemon_pairing_resume_epoch'),
        sa.CheckConstraint(
            '(resume_owner_id IS NULL AND resume_epoch IS NULL)'
            " OR (intent = 'resume' AND resume_owner_id IS NOT NULL AND resume_epoch IS NOT NULL)",
            name='ck_daemon_pairing_resume_reference',
        ),
        sa.CheckConstraint('poll_interval >= 5', name='ck_daemon_pairing_poll_interval'),
        sa.CheckConstraint(
            'code_hash IS NULL OR octet_length(code_hash) = 32', name='ck_daemon_pairing_code_hash_length'
        ),
        sa.CheckConstraint(
            'device_code_hash IS NULL OR octet_length(device_code_hash) = 32',
            name='ck_daemon_pairing_device_code_hash_length',
        ),
        sa.CheckConstraint(
            'user_code_hash IS NULL OR octet_length(user_code_hash) = 32',
            name='ck_daemon_pairing_user_code_hash_length',
        ),
        sa.ForeignKeyConstraint(['owner_id'], ['account.id']),
        sa.ForeignKeyConstraint(['resume_owner_id'], ['account.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        'uq_daemon_pairing_code_hash',
        'daemon_pairing',
        ['code_hash'],
        unique=True,
        postgresql_where=sa.text('code_hash IS NOT NULL'),
    )
    op.create_index(
        'uq_daemon_pairing_device_code_hash',
        'daemon_pairing',
        ['device_code_hash'],
        unique=True,
        postgresql_where=sa.text('device_code_hash IS NOT NULL'),
    )
    op.create_index(
        'uq_daemon_pairing_user_code_hash',
        'daemon_pairing',
        ['user_code_hash'],
        unique=True,
        postgresql_where=sa.text('user_code_hash IS NOT NULL'),
    )
    op.create_index('ix_daemon_pairing_expires_at', 'daemon_pairing', ['expires_at'])
    op.create_table(
        'daemon_registration',
        sa.Column('owner_id', sa.Uuid(), nullable=False),
        sa.Column('epoch', sa.Integer(), nullable=False),
        sa.Column('device_id', sa.Text(), nullable=False),
        sa.Column('device_name', sa.Text(), nullable=False),
        sa.Column('os', sa.Text(), nullable=False),
        sa.Column('arch', sa.Text(), nullable=False),
        sa.Column('approved_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('credential_hash', sa.LargeBinary(32), nullable=False),
        sa.Column('credential_expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('first_hello_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('update_reason', sa.Text(), nullable=True),
        sa.Column('retired_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('retire_reason', sa.Text(), nullable=True),
        sa.CheckConstraint('epoch >= 1', name='ck_daemon_registration_epoch'),
        sa.CheckConstraint(
            "update_reason IS NULL OR update_reason IN ('protocol', 'capability')",
            name='ck_daemon_registration_update_reason',
        ),
        sa.CheckConstraint('octet_length(credential_hash) = 32', name='ck_daemon_registration_credential_hash_length'),
        sa.CheckConstraint(
            '(retired_at IS NULL AND retire_reason IS NULL) OR (retired_at IS NOT NULL AND retire_reason IS NOT NULL)',
            name='ck_daemon_registration_retire',
        ),
        sa.ForeignKeyConstraint(['owner_id'], ['account.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('owner_id', 'epoch'),
        sa.UniqueConstraint('credential_hash'),
    )
    op.create_index(
        'uq_daemon_registration_active_owner',
        'daemon_registration',
        ['owner_id'],
        unique=True,
        postgresql_where=sa.text('retired_at IS NULL'),
    )
    op.create_table(
        'daemon_session',
        sa.Column('owner_id', sa.Uuid(), nullable=False),
        sa.Column('epoch', sa.Integer(), nullable=False),
        sa.Column('session_id', sa.Text(), nullable=False),
        sa.Column('daemon_version', sa.Text(), nullable=False),
        sa.Column('capabilities', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('compatible', sa.Boolean(), nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('reconciled_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ['owner_id', 'epoch'], ['daemon_registration.owner_id', 'daemon_registration.epoch'], ondelete='CASCADE'
        ),
        sa.PrimaryKeyConstraint('owner_id', 'epoch'),
        sa.UniqueConstraint('session_id'),
    )
    op.create_table(
        'daemon_observation',
        sa.Column('owner_id', sa.Uuid(), nullable=False),
        sa.Column('epoch', sa.Integer(), nullable=False),
        sa.Column('heartbeat_seq', sa.BigInteger(), nullable=False),
        sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('observed_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('isolation', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('isolation_observed_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('providers', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('capacity', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.CheckConstraint('heartbeat_seq >= 0', name='ck_daemon_observation_seq'),
        sa.ForeignKeyConstraint(
            ['owner_id', 'epoch'], ['daemon_registration.owner_id', 'daemon_registration.epoch'], ondelete='CASCADE'
        ),
        sa.PrimaryKeyConstraint('owner_id', 'epoch'),
    )
    op.create_table(
        'project_deletion',
        sa.Column('project_id', sa.Uuid(), nullable=False),
        sa.Column('project_key', sa.Text(), nullable=False),
        sa.Column('name', sa.Text(), nullable=False),
        sa.Column('deleted_user_id', sa.Uuid(), nullable=False),
        sa.Column('deleted_time', sa.DateTime(timezone=True), nullable=False),
        sa.Column('counts', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('evidence_bytes', sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(
            ['deleted_user_id'],
            ['account.id'],
        ),
        sa.PrimaryKeyConstraint('project_id'),
        sa.UniqueConstraint('project_key'),
    )
    op.create_table(
        'sut_target',
        sa.Column('project_id', sa.Uuid(), nullable=False),
        sa.Column('name', sa.Text(), nullable=False),
        sa.Column('url', sa.Text(), nullable=False),
        sa.Column('kind', sa.Text(), nullable=False),
        sa.Column('test_account_ref', sa.Uuid(), nullable=True),
        sa.Column('test_account_name', sa.Text(), nullable=True),
        sa.CheckConstraint(
            "(kind = 'none' AND test_account_ref IS NULL AND test_account_name IS NULL) OR "
            "(kind IN ('account', 'api_key') AND test_account_ref IS NOT NULL AND test_account_name IS NOT NULL)",
            name='ck_sut_target_account',
        ),
        sa.CheckConstraint("name ~ '^[a-z][a-z0-9_]*$'", name='ck_sut_target_name'),
        sa.ForeignKeyConstraint(
            ['project_id'],
            ['project.id'],
        ),
        sa.PrimaryKeyConstraint('project_id', 'name'),
    )
    op.create_table(
        'tc',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('project_id', sa.Uuid(), nullable=False),
        sa.Column('key', sa.Text(), nullable=False),
        sa.Column('head_revision', sa.Integer(), nullable=False),
        sa.Column('last_step_no', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ['project_id'],
            ['project.id'],
        ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('project_id', 'id'),
        sa.UniqueConstraint('project_id', 'key'),
    )
    op.create_table(
        'tool',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('project_id', sa.Uuid(), nullable=False),
        sa.Column('key', sa.Text(), nullable=False),
        sa.Column('head_revision', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ['project_id'],
            ['project.id'],
        ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('project_id', 'id'),
        sa.UniqueConstraint('project_id', 'key'),
    )
    op.create_table(
        'tc_revision',
        sa.Column('tc_id', sa.Uuid(), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('name', sa.Text(), nullable=False),
        sa.Column('outline_markdown', sa.Text(), nullable=False),
        sa.Column('exclusive_run', sa.Boolean(), nullable=False),
        sa.Column('created_by', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(
            ['created_by'],
            ['account.id'],
        ),
        sa.ForeignKeyConstraint(
            ['tc_id'],
            ['tc.id'],
        ),
        sa.PrimaryKeyConstraint('tc_id', 'revision'),
    )
    op.create_table(
        'tool_revision',
        sa.Column('tool_id', sa.Uuid(), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('name', sa.Text(), nullable=False),
        sa.Column('purpose', sa.Text(), nullable=False),
        sa.Column('requires_browser_session', sa.Boolean(), nullable=False),
        sa.Column('body_markdown', sa.Text(), nullable=False),
        sa.Column('created_by', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(
            ['created_by'],
            ['account.id'],
        ),
        sa.ForeignKeyConstraint(
            ['tool_id'],
            ['tool.id'],
        ),
        sa.PrimaryKeyConstraint('tool_id', 'revision'),
    )
    op.create_table(
        'tc_revision_step',
        sa.Column('tc_id', sa.Uuid(), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('step_no', sa.Integer(), nullable=False),
        sa.Column('title', sa.Text(), nullable=False),
        sa.Column('body_markdown', sa.Text(), nullable=False),
        sa.CheckConstraint('position > 0 AND step_no > 0', name='ck_tc_revision_step_position'),
        sa.ForeignKeyConstraint(
            ['tc_id', 'revision'],
            ['tc_revision.tc_id', 'tc_revision.revision'],
        ),
        sa.PrimaryKeyConstraint('tc_id', 'revision', 'position'),
        sa.UniqueConstraint('tc_id', 'revision', 'step_no'),
    )
    op.create_table(
        'tc_revision_tool',
        sa.Column('tc_id', sa.Uuid(), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('tool_id', sa.Uuid(), nullable=False),
        sa.Column('tool_revision', sa.Integer(), nullable=False),
        sa.Column('project_id', sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ['project_id', 'tc_id'],
            ['tc.project_id', 'tc.id'],
        ),
        sa.ForeignKeyConstraint(
            ['project_id', 'tool_id'],
            ['tool.project_id', 'tool.id'],
        ),
        sa.ForeignKeyConstraint(
            ['tc_id', 'revision'],
            ['tc_revision.tc_id', 'tc_revision.revision'],
        ),
        sa.ForeignKeyConstraint(['tool_id', 'tool_revision'], ['tool_revision.tool_id', 'tool_revision.revision']),
        sa.PrimaryKeyConstraint('tc_id', 'revision', 'tool_id'),
    )
    op.create_table(
        'tc_category',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('project_id', sa.Uuid(), nullable=False),
        sa.Column('name', sa.Text(), nullable=False),
        sa.Column('name_key', sa.Text(), nullable=False),
        sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint('char_length(name) BETWEEN 1 AND 50', name='ck_tc_category_name'),
        sa.CheckConstraint("name_key <> ''", name='ck_tc_category_name_key'),
        sa.ForeignKeyConstraint(
            ['project_id'],
            ['project.id'],
        ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('project_id', 'id'),
    )
    op.create_index(
        'uq_tc_category_active_name',
        'tc_category',
        ['project_id', 'name_key'],
        unique=True,
        postgresql_where=sa.text('deleted_at IS NULL'),
    )
    op.create_table(
        'tc_revision_category',
        sa.Column('project_id', sa.Uuid(), nullable=False),
        sa.Column('tc_id', sa.Uuid(), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('category_id', sa.Uuid(), nullable=False),
        sa.Column('category_name_at_save', sa.Text(), nullable=False),
        sa.CheckConstraint('char_length(category_name_at_save) BETWEEN 1 AND 50', name='ck_tc_revision_category_name'),
        sa.ForeignKeyConstraint(
            ['project_id', 'category_id'],
            ['tc_category.project_id', 'tc_category.id'],
        ),
        sa.ForeignKeyConstraint(
            ['project_id', 'tc_id'],
            ['tc.project_id', 'tc.id'],
        ),
        sa.ForeignKeyConstraint(
            ['tc_id', 'revision'],
            ['tc_revision.tc_id', 'tc_revision.revision'],
        ),
        sa.PrimaryKeyConstraint('tc_id', 'revision', 'category_id'),
    )
    op.create_index(
        'ix_tc_revision_category_usage', 'tc_revision_category', ['project_id', 'category_id', 'tc_id', 'revision']
    )
    op.add_column('project', sa.Column('sut_targets_version', sa.Integer(), server_default='0', nullable=False))
    op.add_column('project', sa.Column('last_tc_no', sa.Integer(), server_default='0', nullable=False))
    op.create_table(
        'proposal',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('project_id', sa.Uuid(), sa.ForeignKey('project.id', ondelete='CASCADE'), nullable=False),
        sa.Column('proposal_key', sa.Text(), nullable=False),
        sa.Column('author_id', sa.Uuid(), sa.ForeignKey('account.id'), nullable=False),
        sa.Column('submitter_kind', sa.Text(), nullable=False),
        sa.Column('origin_round_id', sa.Uuid(), nullable=True),
        sa.Column('review_attempt_id', sa.Uuid(), nullable=True),
        sa.Column('entity', sa.Text(), nullable=False),
        sa.Column('operation', sa.Text(), nullable=False),
        sa.Column('target_id', sa.Uuid(), nullable=True),
        sa.Column('target_key', sa.Text(), nullable=True),
        sa.Column('base_revision', sa.Integer(), nullable=True),
        sa.Column('replacement', postgresql.JSONB(), nullable=False),
        sa.Column('reason', sa.Text(), nullable=False),
        sa.Column('submitted_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('state', sa.Text(), nullable=False),
        sa.UniqueConstraint('project_id', 'proposal_key'),
        sa.UniqueConstraint('review_attempt_id', 'entity', 'target_id', name='uq_proposal_review_target'),
        sa.CheckConstraint(
            "(submitter_kind = 'review_agent') = (review_attempt_id IS NOT NULL) "
            "AND (submitter_kind <> 'review_agent' OR operation = 'update')",
            name='ck_proposal_review',
        ),
        sa.CheckConstraint("entity IN ('tc', 'tool')", name='ck_proposal_entity'),
        sa.CheckConstraint("state IN ('pending', 'approved', 'rejected')", name='ck_proposal_state'),
        sa.CheckConstraint(
            "(operation = 'create' AND target_id IS NULL AND target_key IS NULL AND base_revision IS NULL) OR "
            "(operation = 'update' AND target_id IS NOT NULL AND target_key IS NOT NULL "
            'AND base_revision IS NOT NULL AND base_revision >= 1)',
            name='ck_proposal_target',
        ),
        sa.CheckConstraint(
            "(submitter_kind = 'author_agent' AND origin_round_id IS NULL) OR "
            "(submitter_kind = 'review_agent' AND origin_round_id IS NOT NULL)",
            name='ck_proposal_origin',
        ),
    )
    op.create_table(
        'proposal_decision',
        sa.Column('proposal_id', sa.Uuid(), sa.ForeignKey('proposal.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('actor_id', sa.Uuid(), sa.ForeignKey('account.id'), nullable=False),
        sa.Column('decided_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('rejection_reason', sa.Text(), nullable=True),
        sa.Column('applied_id', sa.Uuid(), nullable=True),
        sa.Column('applied_key', sa.Text(), nullable=True),
        sa.Column('applied_revision', sa.Integer(), nullable=True),
        sa.CheckConstraint(
            '(rejection_reason IS NULL AND applied_id IS NOT NULL AND applied_key IS NOT NULL '
            'AND applied_revision IS NOT NULL AND applied_revision >= 1) OR '
            '(rejection_reason IS NOT NULL AND char_length(rejection_reason) BETWEEN 1 AND 1000 '
            'AND applied_id IS NULL AND applied_key IS NULL AND applied_revision IS NULL)',
            name='ck_proposal_decision_result',
        ),
    )

    op.execute("""
    CREATE TABLE qa_round (
      id uuid PRIMARY KEY, project_id uuid NOT NULL REFERENCES project(id), no integer NOT NULL,
      name text, created_by uuid NOT NULL REFERENCES account(id), created_at timestamptz NOT NULL,
      last_activity_at timestamptz NOT NULL, version integer NOT NULL, assignee_version integer NOT NULL,
      sut_urls jsonb NOT NULL, account_snapshot_ref jsonb NOT NULL, sut_version text NOT NULL, status text NOT NULL,
      UNIQUE(project_id,no), UNIQUE(project_id,id),
      CONSTRAINT ck_round_numbers CHECK(no > 0 AND version > 0 AND assignee_version > 0),
      CONSTRAINT ck_round_sut CHECK(sut_version ~ '[^[:space:]]' AND
          jsonb_typeof(sut_urls)='object' AND sut_urls <> '{}'::jsonb),
      CONSTRAINT ck_round_status CHECK(status IN ('in_progress','finalized'))
    );
    """)
    op.execute("""
    CREATE TABLE round_case (
      id uuid PRIMARY KEY, project_id uuid NOT NULL, round_id uuid NOT NULL, tc_id uuid NOT NULL,
      UNIQUE(round_id,tc_id), CONSTRAINT uq_round_case_round UNIQUE(id,round_id),
      FOREIGN KEY(project_id,round_id) REFERENCES qa_round(project_id,id),
      FOREIGN KEY(project_id,tc_id) REFERENCES tc(project_id,id)
    );
    """)
    op.execute("""
    CREATE INDEX ix_round_case_project_tc ON round_case(project_id,tc_id);
    """)
    op.execute("""
    CREATE TABLE round_assignee (
      round_id uuid REFERENCES qa_round(id), user_id uuid REFERENCES account(id),
      assigned_at timestamptz NOT NULL, assigned_by uuid NOT NULL REFERENCES account(id), PRIMARY KEY(round_id,user_id)
    );
    """)
    op.execute("""
    CREATE INDEX ix_round_assignee_user ON round_assignee(user_id,round_id);
    """)
    op.execute("""
    CREATE TABLE stream_head (
      scope text, id uuid, seq bigint DEFAULT 0 NOT NULL, PRIMARY KEY(scope,id),
      CONSTRAINT ck_stream_scope CHECK(scope IN ('project','self') AND seq >= 0)
    );
    """)
    op.execute("""
    CREATE TABLE change (
      scope text, id uuid, seq bigint, type text NOT NULL, entity_id uuid NOT NULL, version bigint NOT NULL,
      generation integer, impact text, at timestamptz NOT NULL, PRIMARY KEY(scope,id,seq),
      FOREIGN KEY(scope,id) REFERENCES stream_head(scope,id),
      CONSTRAINT ck_change_generation_kind CHECK(
        (type IN ('daemon.readiness_changed', 'daemon.profiles_changed')) = (generation IS NOT NULL)
      ),
      CONSTRAINT ck_change_generation CHECK(generation >= 1),
      CONSTRAINT ck_change_impact_kind CHECK((type = 'workload.changed') = (impact IS NOT NULL)),
      CONSTRAINT ck_change_impact CHECK(impact IN ('summary', 'detail'))
    );
    """)
    op.execute("""
    CREATE INDEX ix_change_at ON change(at);
    """)
    op.execute("""
    CREATE TABLE workload_head (
      owner_id uuid PRIMARY KEY REFERENCES account(id) ON DELETE CASCADE, version bigint DEFAULT 0 NOT NULL,
      order_revision bigint DEFAULT 0 NOT NULL,
      CONSTRAINT ck_workload_head CHECK(version >= 0 AND order_revision >= 0)
    );
    """)
    op.execute("""
    CREATE FUNCTION preserve_round() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF (OLD.id,OLD.project_id,OLD.no,OLD.created_by,OLD.created_at,
          OLD.sut_urls,OLD.sut_version,OLD.account_snapshot_ref)
          IS DISTINCT FROM
         (NEW.id,NEW.project_id,NEW.no,NEW.created_by,NEW.created_at,
          NEW.sut_urls,NEW.sut_version,NEW.account_snapshot_ref) THEN
        RAISE EXCEPTION 'immutable round' USING ERRCODE='23514';
      END IF;
      RETURN NEW;
    END $$;
    """)
    op.execute("""
    CREATE TRIGGER preserve_round BEFORE UPDATE ON qa_round FOR EACH ROW EXECUTE FUNCTION preserve_round();
    """)
    op.execute("""
    CREATE FUNCTION require_assignee() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE target uuid;
    BEGIN
      IF TG_OP='INSERT' THEN target := NEW.id; ELSE target := OLD.round_id; END IF;
      PERFORM 1 FROM qa_round WHERE id=target FOR NO KEY UPDATE;
      IF FOUND AND NOT EXISTS (SELECT FROM round_assignee WHERE round_id=target) THEN
        RAISE EXCEPTION 'missing assignee' USING ERRCODE='23514';
      END IF;
      RETURN NULL;
    END $$;
    """)
    op.execute("""
    CREATE CONSTRAINT TRIGGER initial_assignee AFTER INSERT ON qa_round DEFERRABLE INITIALLY DEFERRED
      FOR EACH ROW EXECUTE FUNCTION require_assignee();
    """)
    op.execute("""
    CREATE CONSTRAINT TRIGGER remaining_assignee AFTER UPDATE OR DELETE ON round_assignee DEFERRABLE INITIALLY DEFERRED
      FOR EACH ROW EXECUTE FUNCTION require_assignee();
    """)
    op.execute("""
    CREATE TABLE round_profile (
      round_id uuid REFERENCES qa_round(id), owner_id uuid REFERENCES account(id), role text,
      profile_id uuid NOT NULL REFERENCES agent_profile(id), PRIMARY KEY(round_id,owner_id,role),
      CONSTRAINT ck_round_profile_role CHECK(role IN ('tc','review'))
    );
    """)
    op.execute("""
    CREATE TABLE snapshot (
      id uuid PRIMARY KEY, case_id uuid NOT NULL UNIQUE REFERENCES round_case(id), tc_revision integer NOT NULL,
      case_key text NOT NULL, title text NOT NULL, overview text NOT NULL, steps jsonb NOT NULL,
      tools jsonb NOT NULL, exclusive_run boolean NOT NULL, digest bytea NOT NULL,
      CONSTRAINT ck_snapshot_digest CHECK(octet_length(digest) = 32)
    );
    """)
    op.execute("""
    CREATE TABLE run (
      id uuid PRIMARY KEY, case_id uuid NOT NULL REFERENCES round_case(id),
      snapshot_id uuid NOT NULL REFERENCES snapshot(id), attempt integer NOT NULL, run_tag text NOT NULL UNIQUE,
      requester_id uuid NOT NULL REFERENCES account(id), status text NOT NULL, version integer NOT NULL,
      verdict text, reason text, ended_at timestamptz, UNIQUE(case_id,attempt),
      CONSTRAINT uq_run_case UNIQUE(id,case_id),
      CONSTRAINT ck_run_numbers CHECK(attempt > 0 AND version > 0),
      CONSTRAINT ck_run_tag CHECK(run_tag ~ '^[a-z0-9]{8}$'),
      CONSTRAINT ck_run_status CHECK(status IN ('waiting','running','recorded','aborted')),
      CONSTRAINT ck_run_verdict CHECK(verdict IN ('PASS','FAIL','BLOCKED','INCONCLUSIVE'))
    );
    """)
    op.execute("""
    CREATE UNIQUE INDEX uq_run_open ON run(case_id) WHERE status IN ('waiting','running');
    """)
    op.execute("""
    CREATE TABLE inbox_item (
      id uuid PRIMARY KEY, project_id uuid NOT NULL REFERENCES project(id),
      recipient_id uuid NOT NULL REFERENCES account(id), kind text NOT NULL, subject_id uuid NOT NULL,
      notice_code text, round_id uuid, run_id uuid REFERENCES run(id),
      grade text NOT NULL, updated_at timestamptz NOT NULL, resolved_at timestamptz, withdrawn_at timestamptz,
      FOREIGN KEY(project_id,round_id) REFERENCES qa_round(project_id,id),
      CONSTRAINT ck_inbox_item_kind CHECK(
        kind IN ('judgment', 'proposal', 'execution_failed', 'review_failed', 'wait_stalled', 'notice')
      ),
      CONSTRAINT ck_inbox_item_target CHECK(
        CASE WHEN kind = 'notice' THEN notice_code IS NOT NULL AND round_id IS NOT NULL
        ELSE num_nonnulls(notice_code, round_id, run_id) = 0 END
      ),
      CONSTRAINT ck_inbox_item_notice_code CHECK(notice_code ~ '^[a-z][a-z0-9_]{0,63}$'),
      CONSTRAINT ck_inbox_item_grade CHECK(
        CASE WHEN kind = 'notice' THEN grade IN ('warning', 'info') ELSE grade = 'action_required' END
      )
    );
    """)
    op.execute("""
    CREATE UNIQUE INDEX uq_inbox_item_open ON inbox_item(recipient_id,project_id,kind,subject_id)
      WHERE resolved_at IS NULL AND withdrawn_at IS NULL;
    """)
    op.execute("""
    CREATE INDEX ix_inbox_item_listing ON inbox_item(project_id,recipient_id,updated_at,id);
    """)
    op.execute("""
    CREATE TABLE inbox_state (
      item_id uuid REFERENCES inbox_item(id), recipient_id uuid REFERENCES account(id), read_at timestamptz,
      snoozed_at timestamptz, completed_at timestamptz, PRIMARY KEY(item_id,recipient_id)
    );
    """)
    op.execute("""
    CREATE TABLE run_step (
      run_id uuid REFERENCES run(id), step_id text, result jsonb, criteria_version integer NOT NULL,
      PRIMARY KEY(run_id,step_id)
    );
    """)
    op.execute("""
    CREATE TABLE run_profile (
      run_id uuid REFERENCES run(id), role text, owner_id uuid NOT NULL REFERENCES account(id), snapshot jsonb,
      PRIMARY KEY(run_id,role),
      CONSTRAINT ck_run_profile_role CHECK(role IN ('tc','review')),
      CONSTRAINT ck_run_profile_tc CHECK(role <> 'tc' OR snapshot IS NOT NULL)
    );
    """)
    op.execute("""
    CREATE TABLE review_attempt (
      id uuid PRIMARY KEY, run_id uuid NOT NULL, case_id uuid NOT NULL, round_id uuid NOT NULL, no integer NOT NULL,
      requester_id uuid NOT NULL REFERENCES account(id), seal_hash bytea NOT NULL,
      state text NOT NULL, end_reason text, created_at timestamptz NOT NULL, ended_at timestamptz,
      UNIQUE(run_id,no), UNIQUE(id,run_id), UNIQUE(id,round_id),
      FOREIGN KEY(run_id,case_id) REFERENCES run(id,case_id),
      FOREIGN KEY(case_id,round_id) REFERENCES round_case(id,round_id),
      CONSTRAINT ck_review_attempt_no CHECK(no > 0),
      CONSTRAINT ck_review_attempt_state CHECK(state IN ('waiting','running','completed','failed','ended')),
      CONSTRAINT ck_review_attempt_end CHECK(
        (end_reason IS NOT NULL) = (state IN ('failed','ended'))
        AND (ended_at IS NOT NULL) = (state IN ('completed','failed','ended'))),
      CONSTRAINT ck_review_attempt_reason CHECK(
        CASE state
          WHEN 'ended' THEN end_reason IN ('review_held','round_finalized','device_replaced')
          WHEN 'failed' THEN end_reason IN (
            'start_rejected','not_permitted','grant_lost','config_mismatch','spawn_failed','login_required',
            'model_mismatch','timeout','output_invalid','evidence_unread','outcome_unknown','worker_error')
          ELSE end_reason IS NULL END)
    );
    """)
    op.create_foreign_key(
        'fk_proposal_origin_round',
        'proposal',
        'qa_round',
        ['project_id', 'origin_round_id'],
        [
            'project_id',
            'id',
        ],
    )
    op.create_foreign_key(
        'fk_proposal_review_round',
        'proposal',
        'review_attempt',
        ['review_attempt_id', 'origin_round_id'],
        ['id', 'round_id'],
    )
    op.execute("""
    CREATE UNIQUE INDEX uq_review_attempt_open ON review_attempt(run_id) WHERE state IN ('waiting','running');
    """)
    op.execute("""
    CREATE TABLE job (
      id uuid PRIMARY KEY, run_id uuid NOT NULL REFERENCES run(id), review_attempt_id uuid UNIQUE,
      owner_id uuid NOT NULL REFERENCES account(id),
      role text NOT NULL, spec jsonb, spec_fingerprint text,
      queue_no integer NOT NULL, queued_at timestamptz NOT NULL, state text NOT NULL, wait_reason text,
      UNIQUE(owner_id,queue_no),
      FOREIGN KEY(review_attempt_id,run_id) REFERENCES review_attempt(id,run_id),
      CONSTRAINT ck_job_role CHECK(role IN ('tc','review')),
      CONSTRAINT ck_job_review CHECK((role = 'review') = (review_attempt_id IS NOT NULL)),
      CONSTRAINT ck_job_spec CHECK(
        (spec IS NULL) = (spec_fingerprint IS NULL) AND (role = 'review' OR spec IS NOT NULL)),
      CONSTRAINT ck_job_fingerprint CHECK(spec_fingerprint ~ '^[0-9a-f]{64}$'),
      CONSTRAINT ck_job_wait_reason CHECK(wait_reason IN (
        'person_limit','exclusive','slot','connection','login','cleanup','not_ready','isolation_not_ready',
        'isolation_unknown','profile_required','provider_disabled','provider_not_installed','role_unsupported',
        'model_unavailable','effort_unsupported'))
    );
    """)
    op.execute("""
    CREATE UNIQUE INDEX uq_job_tc ON job(run_id) WHERE role = 'tc';
    """)
    op.execute("""
    CREATE INDEX ix_job_owner ON job(owner_id,state,queue_no);
    """)
    op.execute("""
    CREATE TABLE assignment (
      job_id uuid REFERENCES job(id), no integer, device_id text NOT NULL, generation integer NOT NULL,
      device_name text NOT NULL, os text NOT NULL, arch text NOT NULL, profile_id uuid NOT NULL,
      revision integer NOT NULL, provider text NOT NULL, requested_model text NOT NULL, reasoning_effort text,
      start_request_id text, start_decision text, start_reason text,
      last_seq bigint, last_progress_hash bytea, daemon_state text, wait_reason text,
      result_seq bigint, result_hash bytea, result jsonb, result_at timestamptz,
      closed_at timestamptz, closed_by text, PRIMARY KEY(job_id,no),
      CONSTRAINT ck_assignment_numbers CHECK(no > 0 AND generation > 0),
      CONSTRAINT ck_assignment_closed_by CHECK(closed_by IS NULL OR closed_by IN ('result','server')),
      CONSTRAINT ck_assignment_start CHECK(
        (start_decision IS NULL AND start_request_id IS NULL AND start_reason IS NULL) OR
        (start_request_id IS NOT NULL AND start_decision = 'granted' AND start_reason IS NULL) OR
        (start_request_id IS NOT NULL AND start_decision = 'denied' AND start_reason IS NOT NULL)
      )
    );
    """)
    op.execute("""
    CREATE UNIQUE INDEX uq_assignment_open ON assignment(job_id) WHERE closed_at IS NULL;
    """)
    op.execute("""
    CREATE TABLE occupancy (
      job_id uuid, assignment_no integer, owner_id uuid NOT NULL REFERENCES account(id), exclusive boolean NOT NULL,
      reserved_at timestamptz NOT NULL, released_at timestamptz, PRIMARY KEY(job_id,assignment_no),
      FOREIGN KEY(job_id,assignment_no) REFERENCES assignment(job_id,no)
    );
    """)
    op.execute("""
    CREATE INDEX ix_occupancy_held ON occupancy(owner_id) WHERE released_at IS NULL;
    """)
    op.execute("""
    CREATE TABLE launch (
      id uuid PRIMARY KEY, job_id uuid NOT NULL UNIQUE, assignment_no integer NOT NULL,
      approved_at timestamptz NOT NULL, started_at timestamptz, cli_version text,
      exit_state text, exit_confirmed_at timestamptz,
      FOREIGN KEY(job_id,assignment_no) REFERENCES assignment(job_id,no),
      CONSTRAINT ck_launch_exit_state CHECK(exit_state IS NULL OR exit_state IN ('confirmed','unconfirmed')),
      CONSTRAINT ck_launch_exit CHECK(
        (exit_state IS NULL AND exit_confirmed_at IS NULL) OR
        (exit_state IS NOT NULL AND exit_state = 'unconfirmed' AND exit_confirmed_at IS NULL) OR
        (exit_state IS NOT NULL AND exit_state = 'confirmed' AND exit_confirmed_at IS NOT NULL))
    );
    """)
    op.execute("""
    CREATE TABLE model_observation (
      launch_id uuid PRIMARY KEY REFERENCES launch(id), cli_version text, applied_revision integer,
      observed_model text, source text NOT NULL,
      CONSTRAINT ck_model_observation_source CHECK(
        (source = 'provider_event' AND observed_model IS NOT NULL) OR
        (source = 'unknown' AND observed_model IS NULL))
    );
    """)
    op.execute("""
    CREATE TABLE artifact (
      job_id uuid, assignment_no integer, artifact_id text, step_id text NOT NULL, state text NOT NULL,
      upload_id text, upload_round integer, size bigint, reason text,
      PRIMARY KEY(job_id,assignment_no,artifact_id),
      FOREIGN KEY(job_id,assignment_no) REFERENCES assignment(job_id,no),
      CONSTRAINT ck_artifact_state CHECK(state IN ('declared','uploading','registered','quarantined','missing')),
      CONSTRAINT ck_artifact_upload CHECK(
        (upload_id IS NULL) = (upload_round IS NULL) AND (upload_round IS NULL OR upload_round > 0)),
      CONSTRAINT ck_artifact_settled CHECK(
        (state IN ('quarantined','missing') AND size IS NULL AND reason IS NOT NULL
          AND reason ~ '^[a-z][a-z0-9_]{0,63}$') OR
        (state = 'registered' AND size IS NOT NULL AND size > 0 AND reason IS NULL) OR
        (state IN ('declared','uploading') AND reason IS NULL AND (size IS NULL OR size >= 0)))
    );
    """)
    op.execute("""
    CREATE TABLE evidence (
      id uuid PRIMARY KEY, run_id uuid NOT NULL, step_id text NOT NULL, artifact_id text NOT NULL,
      object_key text NOT NULL UNIQUE, bytes bigint NOT NULL, sha256 bytea NOT NULL,
      registered_at timestamptz NOT NULL,
      FOREIGN KEY(run_id,step_id) REFERENCES run_step(run_id,step_id),
      UNIQUE(run_id,artifact_id), CONSTRAINT uq_evidence_run UNIQUE(id,run_id),
      CONSTRAINT ck_evidence_hash CHECK(octet_length(sha256) = 32),
      CONSTRAINT ck_evidence_bytes CHECK(bytes > 0)
    );
    """)
    op.execute("""
    CREATE TABLE review_profile (
      review_attempt_id uuid PRIMARY KEY REFERENCES review_attempt(id),
      owner_id uuid NOT NULL REFERENCES account(id), snapshot jsonb NOT NULL, bound_at timestamptz NOT NULL
    );
    """)
    op.execute("""
    CREATE TABLE review_result (
      review_attempt_id uuid PRIMARY KEY REFERENCES review_attempt(id),
      result text NOT NULL, summary text NOT NULL, steps jsonb NOT NULL,
      suggested_cause text, cause_rationale text, proposal_outcomes jsonb NOT NULL,
      CONSTRAINT ck_review_result CHECK(
        result IN ('confirmed','insufficient_evidence','verdict_mismatch','missing_procedure')),
      CONSTRAINT ck_review_result_summary CHECK(summary ~ '[^[:space:]]'),
      CONSTRAINT ck_review_result_steps CHECK(jsonb_typeof(steps) = 'array'),
      CONSTRAINT ck_review_result_outcomes CHECK(jsonb_typeof(proposal_outcomes) = 'array'),
      CONSTRAINT ck_review_result_cause CHECK(
        (suggested_cause IS NULL) = (cause_rationale IS NULL)
        AND (suggested_cause IS NULL OR suggested_cause IN ('tc_defect','tool_env','agent_run'))
        AND (cause_rationale IS NULL OR cause_rationale ~ '[^[:space:]]'))
    );
    """)
    op.execute("""
    CREATE TABLE review_evidence (
      review_attempt_id uuid, evidence_id uuid, run_id uuid NOT NULL,
      sent_at timestamptz NOT NULL, read_source text, PRIMARY KEY(review_attempt_id,evidence_id),
      FOREIGN KEY(review_attempt_id,run_id) REFERENCES review_attempt(id,run_id),
      FOREIGN KEY(evidence_id,run_id) REFERENCES evidence(id,run_id),
      CONSTRAINT ck_review_evidence_source CHECK(read_source IN ('provider_event','tool_result'))
    );
    """)
    op.execute("""
    CREATE TABLE seal (
      launch_id uuid PRIMARY KEY REFERENCES launch(id), manifest_hash bytea NOT NULL, items jsonb NOT NULL,
      sealed_at timestamptz NOT NULL,
      CONSTRAINT ck_seal_hash CHECK(octet_length(manifest_hash) = 32)
    );
    """)
    op.execute("""
    CREATE TABLE closure (
      run_id uuid PRIMARY KEY REFERENCES run(id), actor_id uuid REFERENCES account(id), at timestamptz NOT NULL,
      cause text NOT NULL, reason text, preserved_count integer, retry_open_at timestamptz,
      CONSTRAINT ck_closure_cause CHECK(cause IN (
        'start_rejected','not_permitted','grant_lost','config_mismatch','spawn_failed','login_required',
        'model_mismatch','timeout','output_invalid','outcome_unknown','worker_error','human_stop',
        'waiting_cancelled','device_replaced','cleanup')),
      CONSTRAINT ck_closure_preserved_count CHECK(preserved_count >= 0),
      CONSTRAINT ck_closure_cleanup CHECK(
        (cause = 'cleanup') = (preserved_count IS NOT NULL) AND (cause = 'cleanup' OR retry_open_at IS NULL))
    );
    """)
    op.execute("""
    CREATE TABLE stop (
      run_id uuid PRIMARY KEY REFERENCES run(id), actor_id uuid NOT NULL REFERENCES account(id),
      reason text, requested_at timestamptz NOT NULL, received_at timestamptz,
      CONSTRAINT ck_stop_reason CHECK(reason ~ '[^[:space:]]')
    );
    """)
    op.execute("""
    CREATE TABLE dispatch_turn (
      owner_id uuid PRIMARY KEY REFERENCES account(id), role text NOT NULL,
      CONSTRAINT ck_dispatch_turn_role CHECK(role IN ('tc','review'))
    );
    """)
    op.create_table(
        'request_replay',
        sa.Column('owner_id', sa.Uuid(), sa.ForeignKey('account.id'), primary_key=True),
        sa.Column('operation', sa.Text(), primary_key=True),
        sa.Column('key_digest', sa.LargeBinary(32), primary_key=True),
        sa.Column('body_digest', sa.LargeBinary(32), nullable=False),
        sa.Column('proposal_id', sa.Uuid(), sa.ForeignKey('proposal.id', ondelete='CASCADE'), nullable=True),
        sa.Column('round_id', sa.Uuid(), sa.ForeignKey('qa_round.id'), nullable=True),
        sa.Column('result', postgresql.JSONB(), nullable=True),
        sa.CheckConstraint(
            '(proposal_id IS NOT NULL AND round_id IS NULL AND result IS NULL) OR '
            "(proposal_id IS NULL AND jsonb_typeof(result) = 'object' AND result IS NOT NULL)",
            name='ck_replay_result',
        ),
        sa.CheckConstraint(
            'octet_length(key_digest) = 32 AND octet_length(body_digest) = 32', name='ck_replay_digests'
        ),
    )
    op.create_index(
        'uq_round_replay',
        'request_replay',
        ['owner_id', 'key_digest'],
        unique=True,
        postgresql_where=sa.text('round_id IS NOT NULL'),
    )
    op.create_index(
        'uq_settings_replay',
        'request_replay',
        ['owner_id', 'key_digest'],
        unique=True,
        postgresql_where=sa.text('proposal_id IS NULL AND round_id IS NULL'),
    )
    op.execute("""
    CREATE TABLE request_item (
      id uuid PRIMARY KEY, owner_id uuid NOT NULL, operation text NOT NULL, key_digest bytea NOT NULL,
      item_key uuid NOT NULL, tc_id uuid NOT NULL, position integer NOT NULL, hash bytea NOT NULL,
      result jsonb NOT NULL, UNIQUE(owner_id,operation,item_key),
      FOREIGN KEY(owner_id,operation,key_digest) REFERENCES request_replay(owner_id,operation,key_digest)
        ON DELETE CASCADE,
      CONSTRAINT ck_request_item_hash CHECK(octet_length(hash) = 32)
    );
    """)
    op.execute("""
    CREATE INDEX ix_request_item_parent ON request_item(owner_id,operation,key_digest);
    """)
    seed_instance()


def downgrade() -> None:
    for table in (
        'daemon_observation',
        'daemon_session',
        'daemon_registration',
        'daemon_pairing',
        'daemon_owner',
        'provider_policy',
    ):
        op.drop_table(table)
    op.drop_table('request_item')
    op.drop_table('request_replay')
    for table in (
        'proposal_decision',
        'proposal',
        'review_evidence',
        'review_result',
        'review_profile',
        'seal',
        'evidence',
        'artifact',
        'model_observation',
        'closure',
        'stop',
        'launch',
        'dispatch_turn',
        'occupancy',
        'assignment',
        'job',
        'review_attempt',
        'run_profile',
        'run_step',
        'inbox_state',
        'inbox_item',
        'run',
        'snapshot',
    ):
        op.drop_table(table)
    for table in (
        'workload_head',
        'change',
        'stream_head',
        'round_profile',
        'round_assignee',
        'round_case',
        'qa_round',
    ):
        op.drop_table(table)
    op.execute('DROP FUNCTION require_assignee()')
    op.execute('DROP FUNCTION preserve_round()')
    op.drop_column('project', 'last_tc_no')
    op.drop_column('project', 'sut_targets_version')
    op.drop_table('tc_revision_category')
    op.drop_table('tc_category')
    op.drop_table('tc_revision_tool')
    op.drop_table('tc_revision_step')
    op.drop_table('tool_revision')
    op.drop_table('tc_revision')
    op.drop_table('tool')
    op.drop_table('tc')
    op.drop_table('sut_target')
    op.drop_table('project_deletion')
    op.drop_table('login_failure')
    op.drop_table('session')
    op.drop_table('account_project')
    op.drop_table('project')
    op.drop_table('role_permission')
    op.drop_table('agent_profile')
    op.drop_table('account_role')
    op.drop_table('account_permission')
    op.drop_table('role')
    op.drop_table('permission')
    op.drop_table('instance')
    op.drop_table('guide')
    op.drop_table('evidence_rule')
    op.drop_index('ix_audit_at_id', table_name='audit')
    op.drop_table('audit')
    op.drop_table('author_key')
    op.drop_table('account')


# E05 at qarness-bmad 2d4b7e1. Guide rules adapted from qarness-legacy
# 10eed96d backend/app/guide/content/{runner,orchestrator,author,evidence-kind}.md.
def seed_instance() -> None:
    # Importing settings reads the deployment environment, which revision checks run without.
    from backend.core.conf import settings

    op.bulk_insert(
        sa.table('instance', sa.column('singleton', sa.Boolean), sa.column('instance_id', sa.Text)),
        [{'singleton': True, 'instance_id': settings.INSTANCE_ID}],
    )
    roles = ('admin', 'user', 'agent')
    qa_permissions = ('console.qa.read', 'console.qa.write')
    permissions = (*qa_permissions, 'console.project.manage', 'console.user.manage', 'console.system.read')
    op.bulk_insert(sa.table('role', sa.column('code', sa.Text)), [{'code': role} for role in roles])
    op.bulk_insert(sa.table('permission', sa.column('code', sa.Text)), [{'code': code} for code in permissions])
    op.bulk_insert(
        sa.table('role_permission', sa.column('role', sa.Text), sa.column('code', sa.Text)),
        [
            {'role': role, 'code': code}
            for role, codes in [('admin', permissions), ('user', qa_permissions)]
            for code in codes
        ],
    )

    guides = {
        'execution': """# 실행 지침

- 실행에 고정된 SUT와 TC를 확인하고, 각 단계를 순서대로 한 번 수행한다.
- 예상 결과를 직접 관찰하고 관찰 내용과 요구된 증거를 해당 단계에 남긴다.
- 실행 전에 기대 결과가 이미 성립하거나 결과를 관찰할 수 없으면 판정을 확정하지 않는다.
- SUT에 접근할 수 없으면 차단 사유를 남기고 중단한다. 주소를 추측하거나 다른 실행의 데이터를 사용하지 않는다.
""",
        'review': """# 검토 지침

- 실행 당시 TC의 각 단계를 실행 결과와 대조하고 첨부 증거의 내용을 직접 열어 확인한다.
- 기대 결과, 수행 절차와 증거 요구를 단계마다 검토한다. 결과를 뒷받침하는 증거와 열지 못한 증거의 사유를 기록한다.
- 증거가 불충분하거나 누락되면 확인을 보류한다. 절차 누락이나 판정 불일치는 단계와 근거를 적는다.
""",
        'author': """# 작성 지침

- 프로젝트 범위에서 지침과 기존 TC·Tool의 기준 리비전을 먼저 읽는다.
- TC에는 검증 목적, 사전 조건, 실행 단계별 기대 결과와 필요한 증거를 적는다.
- 기존 리비전과 단계의 대응을 보존하고, 수정 사유와 함께 변경을 제안한다.
- TC 분류는 `tc_category_list`로 같은 프로젝트의 목록을 읽고 `replacement.categoryIds`에 ID로 지정한다.
  원하는 분류가 없으면 만들지 말고 관리자에게 요청한다.
- 비밀값을 제안, 명령, 출력이나 증거에 기록하지 않는다. 변경 결정은 사람이 내린다.
""",
    }
    op.bulk_insert(
        sa.table(
            'guide',
            sa.column('role', sa.Text),
            sa.column('revision', sa.Integer),
            sa.column('body_hash', sa.Text),
            sa.column('body', sa.Text),
        ),
        [
            {'role': role, 'revision': 1, 'body_hash': sha256(body.encode()).hexdigest(), 'body': body}
            for role, body in guides.items()
        ],
    )
    evidence = """# 증거 기준

- `state`는 새 요청으로 읽은 저장 상태다. 조작이 있으면 조작 후에 다시 읽고, 새 요청이 있었음을 증거에 남긴다.
- `response`는 조작 요청의 상태 코드와 응답 본문이다.
- `presence`는 스크린샷 등의 화면 관찰이다. 관찰 내용을 적은 문장만으로 분류하지 않는다.
- 단계 결과를 실제로 뒷받침하는 증거의 종류만 기록한다.
  저장 상태의 변경이나 변경 방지는 `state` 또는 `response`로 확인한다.
- 실행과 검토의 판단을 각각 기록하고, 증거에서 자격 증명과 개인 정보를 지운다.
"""
    op.bulk_insert(
        sa.table(
            'evidence_rule',
            sa.column('revision', sa.Integer),
            sa.column('body_hash', sa.Text),
            sa.column('body', sa.Text),
        ),
        [{'revision': 1, 'body_hash': sha256(evidence.encode()).hexdigest(), 'body': evidence}],
    )
