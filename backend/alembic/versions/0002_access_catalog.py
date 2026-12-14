"""프로젝트·할당·초대·SUT·지침·카탈로그

Revision ID: 0002
Revises: 0001
"""

from typing import TYPE_CHECKING, Any

import sqlalchemy as sa

from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

if TYPE_CHECKING:
    from sqlalchemy.schema import SchemaItem

revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def _id() -> sa.Column[Any]:
    return sa.Column('id', sa.Uuid(), server_default=sa.func.gen_random_uuid(), nullable=False)


def _access() -> None:
    op.create_table(
        'project',
        _id(),
        sa.Column('project_key', sa.Text(), nullable=False),
        sa.Column('name', sa.Text(), nullable=False),
        sa.Column('retired_at', sa.DateTime(timezone=True)),
        sa.Column('sut_targets_version', sa.Integer(), server_default='0', nullable=False),
        sa.PrimaryKeyConstraint('id', name='pk_project'),
        sa.UniqueConstraint('project_key', name='uq_project_project_key'),
        sa.CheckConstraint("project_key ~ '^[A-Z][A-Z0-9]{1,11}$'", name='ck_project_project_key'),
        sa.CheckConstraint('sut_targets_version >= 0', name='ck_project_sut_targets_version'),
    )
    op.create_table(
        'account_project',
        sa.Column('account_id', sa.Uuid(), nullable=False),
        sa.Column('project_id', sa.Uuid(), nullable=False),
        sa.PrimaryKeyConstraint('account_id', 'project_id', name='pk_account_project'),
        sa.ForeignKeyConstraint(
            ['account_id'], ['account.id'], name='fk_account_project_account_id_account', ondelete='CASCADE'
        ),
        sa.ForeignKeyConstraint(['project_id'], ['project.id'], name='fk_account_project_project_id_project'),
    )
    op.create_table(
        'invite',
        _id(),
        sa.Column('email_norm', sa.Text(), nullable=False),
        sa.Column('digest', sa.LargeBinary(), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('consumed_at', sa.DateTime(timezone=True)),
        sa.Column('revoked_at', sa.DateTime(timezone=True)),
        sa.PrimaryKeyConstraint('id', name='pk_invite'),
        sa.UniqueConstraint('digest', name='uq_invite_digest'),
        sa.CheckConstraint('octet_length(digest) = 32', name='ck_invite_digest'),
        sa.CheckConstraint('consumed_at IS NULL OR revoked_at IS NULL', name='ck_invite_terminal_state'),
    )
    op.create_table(
        'invite_project',
        sa.Column('invite_id', sa.Uuid(), nullable=False),
        sa.Column('project_id', sa.Uuid(), nullable=False),
        sa.PrimaryKeyConstraint('invite_id', 'project_id', name='pk_invite_project'),
        sa.ForeignKeyConstraint(
            ['invite_id'], ['invite.id'], name='fk_invite_project_invite_id_invite', ondelete='CASCADE'
        ),
        sa.ForeignKeyConstraint(['project_id'], ['project.id'], name='fk_invite_project_project_id_project'),
    )


def _baselines() -> None:
    op.create_table(
        'sut_target',
        sa.Column('project_id', sa.Uuid(), nullable=False),
        sa.Column('name', sa.Text(), nullable=False),
        sa.Column('url', sa.Text(), nullable=False),
        sa.Column('test_account_ref', sa.Text()),
        sa.PrimaryKeyConstraint('project_id', 'name', name='pk_sut_target'),
        sa.ForeignKeyConstraint(['project_id'], ['project.id'], name='fk_sut_target_project_id_project'),
    )
    op.create_table(
        'guide',
        sa.Column('role', sa.Text(), nullable=False),
        sa.Column('revision', sa.Integer(), autoincrement=False, nullable=False),
        sa.Column('body_hash', sa.Text(), nullable=False),
        sa.Column('body', sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint('role', 'revision', name='pk_guide'),
        sa.CheckConstraint("role IN ('tc', 'review', 'author')", name='ck_guide_role'),
        sa.CheckConstraint('revision > 0', name='ck_guide_revision'),
    )
    op.create_table(
        'evidence_rule',
        sa.Column('revision', sa.Integer(), autoincrement=False, nullable=False),
        sa.Column('body_hash', sa.Text(), nullable=False),
        sa.Column('body', sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint('revision', name='pk_evidence_rule'),
        sa.CheckConstraint('revision > 0', name='ck_evidence_rule_revision'),
    )


def _catalog_entity(entity: str, *extra: SchemaItem) -> None:
    revision_table = f'{entity}_revision'
    owner_id = f'{entity}_id'
    op.create_table(
        entity,
        _id(),
        sa.Column('project_id', sa.Uuid(), nullable=False),
        sa.Column('key', sa.Text(), nullable=False),
        sa.Column('head_revision', sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint('id', name=f'pk_{entity}'),
        sa.ForeignKeyConstraint(['project_id'], ['project.id'], name=f'fk_{entity}_project_id_project'),
        sa.UniqueConstraint('project_id', 'key', name=f'uq_{entity}_project_id_key'),
        *extra,
    )
    op.create_table(
        revision_table,
        sa.Column(owner_id, sa.Uuid(), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('body', JSONB(), nullable=False),
        sa.PrimaryKeyConstraint(owner_id, 'revision', name=f'pk_{revision_table}'),
        sa.ForeignKeyConstraint([owner_id], [f'{entity}.id'], name=f'fk_{revision_table}_{owner_id}_{entity}'),
        sa.CheckConstraint('revision > 0', name=f'ck_{revision_table}_revision'),
    )
    op.create_foreign_key(
        f'fk_{entity}_id_head_revision_{revision_table}',
        entity,
        revision_table,
        ['id', 'head_revision'],
        [owner_id, 'revision'],
        deferrable=True,
        initially='DEFERRED',
    )


def upgrade() -> None:
    _access()
    _baselines()
    _catalog_entity(
        'tc',
        sa.Column('last_step_no', sa.Integer(), server_default='0', nullable=False),
        sa.CheckConstraint('last_step_no >= 0', name='ck_tc_last_step_no'),
    )
    _catalog_entity('tool')
    op.create_table(
        'tc_revision_step',
        sa.Column('tc_id', sa.Uuid(), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('step_no', sa.Integer(), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('body', JSONB(), nullable=False),
        sa.PrimaryKeyConstraint('tc_id', 'revision', 'step_no', name='pk_tc_revision_step'),
        sa.ForeignKeyConstraint(
            ['tc_id', 'revision'],
            ['tc_revision.tc_id', 'tc_revision.revision'],
            name='fk_tc_revision_step_tc_id_revision_tc_revision',
        ),
        sa.UniqueConstraint('tc_id', 'revision', 'position', name='uq_tc_revision_step_tc_id_revision_position'),
        sa.CheckConstraint('step_no > 0 AND position >= 0', name='ck_tc_revision_step_number'),
    )
    op.create_table(
        'tc_revision_tool',
        sa.Column('tc_id', sa.Uuid(), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('tool_id', sa.Uuid(), nullable=False),
        sa.Column('tool_revision', sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint('tc_id', 'revision', 'tool_id', 'tool_revision', name='pk_tc_revision_tool'),
        sa.ForeignKeyConstraint(
            ['tc_id', 'revision'],
            ['tc_revision.tc_id', 'tc_revision.revision'],
            name='fk_tc_revision_tool_tc_id_revision_tc_revision',
        ),
        sa.ForeignKeyConstraint(
            ['tool_id', 'tool_revision'],
            ['tool_revision.tool_id', 'tool_revision.revision'],
            name='fk_tc_revision_tool_tool_id_tool_revision_tool_revision',
        ),
    )


def downgrade() -> None:
    op.drop_table('tc_revision_tool')
    op.drop_table('tc_revision_step')
    for entity in ('tool', 'tc'):
        op.drop_constraint(f'fk_{entity}_id_head_revision_{entity}_revision', entity, type_='foreignkey')
        op.drop_table(f'{entity}_revision')
        op.drop_table(entity)
    for table in ('evidence_rule', 'guide', 'sut_target', 'invite_project', 'invite', 'account_project', 'project'):
        op.drop_table(table)
