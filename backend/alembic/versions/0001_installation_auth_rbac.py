"""설치·감사·계정·세션·역할·권한

Revision ID: 0001
Revises:
Create Date: 2026-12-14
"""

from typing import TYPE_CHECKING, Any

import sqlalchemy as sa

from alembic import op
from sqlalchemy.dialects import postgresql

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = '0001'
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _id() -> sa.Column[Any]:
    return sa.Column('id', sa.Uuid(), server_default=sa.func.gen_random_uuid(), nullable=False)


def _now(name: str) -> sa.Column[Any]:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    op.create_table(
        'account',
        _id(),
        sa.Column('kind', sa.Text(), nullable=False),
        sa.Column('owner_id', sa.Uuid(), nullable=True),
        sa.Column('email_norm', sa.Text(), nullable=True),
        sa.Column('password_hash', sa.Text(), nullable=True),
        sa.Column('status', sa.Text(), server_default=sa.text("'active'"), nullable=False),
        sa.Column('session_epoch', sa.Integer(), server_default=sa.text('0'), nullable=False),
        _now('created_at'),
        sa.PrimaryKeyConstraint('id', name='pk_account'),
        sa.ForeignKeyConstraint(['owner_id'], ['account.id'], name='fk_account_owner_id_account'),
        sa.UniqueConstraint('email_norm', name='uq_account_email_norm'),
        sa.UniqueConstraint('owner_id', 'kind', name='uq_account_owner_id_kind'),
        sa.CheckConstraint("kind IN ('human', 'daemon', 'author')", name='ck_account_kind'),
        sa.CheckConstraint("status IN ('active', 'disabled')", name='ck_account_status'),
        sa.CheckConstraint('session_epoch >= 0', name='ck_account_session_epoch'),
        # 사람만 이메일과 암호를 갖는다. 대몬·작성 계정은 소유자 사람에 속하고 암호가 없다.
        sa.CheckConstraint(
            "(kind = 'human' AND email_norm IS NOT NULL AND owner_id IS NULL) OR "
            "(kind <> 'human' AND owner_id IS NOT NULL AND email_norm IS NULL AND password_hash IS NULL)",
            name='ck_account_kind_fields',
        ),
    )

    op.create_table(
        'session',
        _id(),
        sa.Column('account_id', sa.Uuid(), nullable=False),
        sa.Column('digest', sa.LargeBinary(), nullable=False),
        _now('created_at'),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint('id', name='pk_session'),
        sa.ForeignKeyConstraint(
            ['account_id'], ['account.id'], name='fk_session_account_id_account', ondelete='CASCADE'
        ),
        sa.UniqueConstraint('digest', name='uq_session_digest'),
        sa.CheckConstraint('octet_length(digest) = 32', name='ck_session_digest'),
    )
    op.create_index('ix_session_account_id', 'session', ['account_id'])

    op.create_table(
        'role',
        sa.Column('code', sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint('code', name='pk_role'),
    )
    op.create_table(
        'permission',
        sa.Column('code', sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint('code', name='pk_permission'),
    )
    op.create_table(
        'role_permission',
        sa.Column('role_code', sa.Text(), nullable=False),
        sa.Column('permission_code', sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint('role_code', 'permission_code', name='pk_role_permission'),
        sa.ForeignKeyConstraint(['role_code'], ['role.code'], name='fk_role_permission_role_code_role'),
        sa.ForeignKeyConstraint(
            ['permission_code'], ['permission.code'], name='fk_role_permission_permission_code_permission'
        ),
    )
    op.create_table(
        'account_role',
        sa.Column('account_id', sa.Uuid(), nullable=False),
        sa.Column('role_code', sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint('account_id', 'role_code', name='pk_account_role'),
        sa.ForeignKeyConstraint(
            ['account_id'], ['account.id'], name='fk_account_role_account_id_account', ondelete='CASCADE'
        ),
        sa.ForeignKeyConstraint(['role_code'], ['role.code'], name='fk_account_role_role_code_role'),
    )
    op.create_table(
        'account_permission',
        sa.Column('account_id', sa.Uuid(), nullable=False),
        sa.Column('code', sa.Text(), nullable=False),
        sa.Column('effect', sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint('account_id', 'code', name='pk_account_permission'),
        sa.ForeignKeyConstraint(
            ['account_id'], ['account.id'], name='fk_account_permission_account_id_account', ondelete='CASCADE'
        ),
        sa.ForeignKeyConstraint(['code'], ['permission.code'], name='fk_account_permission_code_permission'),
        sa.CheckConstraint("effect IN ('allow', 'deny')", name='ck_account_permission_effect'),
    )

    op.create_table(
        'installation',
        sa.Column('singleton', sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column('instance_id', sa.Uuid(), nullable=False),
        sa.Column('state', sa.Text(), nullable=False),
        sa.Column('setup_digest', sa.LargeBinary(), nullable=True),
        _now('created_at'),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('admin_id', sa.Uuid(), nullable=True),
        sa.PrimaryKeyConstraint('singleton', name='pk_installation'),
        sa.ForeignKeyConstraint(['admin_id'], ['account.id'], name='fk_installation_admin_id_account'),
        sa.CheckConstraint('singleton', name='ck_installation_singleton'),
        sa.CheckConstraint("state IN ('pending', 'closed')", name='ck_installation_state'),
        sa.CheckConstraint(
            'setup_digest IS NULL OR octet_length(setup_digest) = 32', name='ck_installation_setup_digest'
        ),
        sa.CheckConstraint(
            "state <> 'pending' OR (setup_digest IS NOT NULL AND admin_id IS NULL AND completed_at IS NULL)",
            name='ck_installation_pending',
        ),
        # 설정을 마치면 비밀 digest를 지우고 첫 관리자를 적는다.
        sa.CheckConstraint(
            "state <> 'closed' OR (setup_digest IS NULL AND admin_id IS NOT NULL AND completed_at IS NOT NULL)",
            name='ck_installation_closed',
        ),
    )
    # closed는 되돌릴 수 없다. pending으로 바꾸거나, 행을 지우거나 비워서 다시 만드는 길을 모두 막는다.
    # instance_id는 처음 초기화할 때 고정한다.
    op.execute("""
        CREATE FUNCTION installation_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'TRUNCATE' THEN
                IF EXISTS (SELECT 1 FROM installation WHERE state = 'closed') THEN
                    RAISE EXCEPTION 'installation is closed and cannot be removed' USING ERRCODE = 'restrict_violation';
                END IF;
                RETURN NULL;
            END IF;
            IF TG_OP = 'DELETE' THEN
                IF OLD.state = 'closed' THEN
                    RAISE EXCEPTION 'installation is closed and cannot be removed' USING ERRCODE = 'restrict_violation';
                END IF;
                RETURN OLD;
            END IF;
            IF OLD.state = 'closed' AND NEW.state <> 'closed' THEN
                RAISE EXCEPTION 'installation cannot go from closed to pending' USING ERRCODE = 'restrict_violation';
            END IF;
            IF NEW.instance_id <> OLD.instance_id THEN
                RAISE EXCEPTION 'installation instance_id cannot change' USING ERRCODE = 'restrict_violation';
            END IF;
            RETURN NEW;
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER installation_guard BEFORE UPDATE OR DELETE ON installation
        FOR EACH ROW EXECUTE FUNCTION installation_guard()
    """)
    op.execute("""
        CREATE TRIGGER installation_guard_truncate BEFORE TRUNCATE ON installation
        FOR EACH STATEMENT EXECUTE FUNCTION installation_guard()
    """)

    op.create_table(
        'audit',
        _id(),
        sa.Column('actor_id', sa.Uuid(), nullable=True),
        sa.Column('event', sa.Text(), nullable=False),
        sa.Column('subject_id', sa.Uuid(), nullable=True),
        sa.Column('request_id', sa.Text(), nullable=True),
        _now('at'),
        sa.Column('metadata', postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.PrimaryKeyConstraint('id', name='pk_audit'),
    )
    op.create_index('ix_audit_at', 'audit', ['at'])
    op.create_index('ix_audit_request_id', 'audit', ['request_id'])
    # 감사는 추가 전용이다.
    op.execute("""
        CREATE FUNCTION audit_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'audit is append-only' USING ERRCODE = 'restrict_violation';
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER audit_append_only BEFORE UPDATE OR DELETE ON audit
        FOR EACH ROW EXECUTE FUNCTION audit_append_only()
    """)
    op.execute("""
        CREATE TRIGGER audit_append_only_truncate BEFORE TRUNCATE ON audit
        FOR EACH STATEMENT EXECUTE FUNCTION audit_append_only()
    """)


def downgrade() -> None:
    op.drop_table('audit')
    op.execute('DROP FUNCTION audit_append_only()')
    op.drop_table('installation')
    op.execute('DROP FUNCTION installation_guard()')
    op.drop_table('account_permission')
    op.drop_table('account_role')
    op.drop_table('role_permission')
    op.drop_table('permission')
    op.drop_table('role')
    op.drop_table('session')
    op.drop_table('account')
