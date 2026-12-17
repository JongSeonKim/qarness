"""Initial controller schema and built-in seed data."""

from hashlib import sha256

import sqlalchemy as sa

from alembic import op
from sqlalchemy.dialects import postgresql

from backend.core.conf import settings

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
        sa.Column('status', sa.Text(), nullable=False),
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
        sa.CheckConstraint("status IN ('active', 'disabled')", name='ck_account_status'),
        sa.CheckConstraint('session_epoch >= 1', name='ck_account_session_epoch'),
        sa.ForeignKeyConstraint(['owner_id'], ['account.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('email_norm'),
        sa.UniqueConstraint('owner_id', 'kind'),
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
        'installation',
        sa.Column('singleton', sa.Boolean(), nullable=False),
        sa.Column('instance_id', sa.Text(), nullable=False),
        sa.CheckConstraint('singleton', name='ck_installation_singleton'),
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
        sa.Column('revision', sa.Integer(), server_default='0', nullable=False),
        sa.Column('model', sa.Text(), nullable=True),
        sa.CheckConstraint('revision >= 0', name='ck_agent_profile_revision'),
        sa.ForeignKeyConstraint(['owner_id'], ['account.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('owner_id', 'kind'),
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
    seed_installation()


def downgrade() -> None:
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
    op.drop_table('installation')
    op.drop_table('guide')
    op.drop_table('evidence_rule')
    op.drop_index('ix_audit_at_id', table_name='audit')
    op.drop_table('audit')
    op.drop_table('account')


# E05 at qarness-bmad 2d4b7e1. Guide rules adapted from qarness-legacy
# 10eed96d backend/app/guide/content/{runner,orchestrator,author,evidence-kind}.md.
def seed_installation() -> None:
    op.bulk_insert(
        sa.table('installation', sa.column('singleton', sa.Boolean), sa.column('instance_id', sa.Text)),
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
