from uuid import uuid4

import pytest

from sqlalchemy import Column, MetaData, Table, Uuid, create_engine, select
from sqlalchemy.pool import NullPool

from backend.app.user.domain.rbac import effective_permissions
from backend.common.authorization import HumanActor, project_condition, require_permission, require_project_found
from backend.common.errors import RequestError

pytestmark = pytest.mark.unit


def test_individual_allow_and_deny() -> None:
    """개별 허용을 더하고 역할이 허용한 권한도 개별 거부하면 뺀다."""
    assert effective_permissions(frozenset({'read', 'write'}), {'write': 'deny', 'invite': 'allow'}) == {
        'read',
        'invite',
    }


def test_project_condition_filters_before_access_check() -> None:
    """SQL 범위 밖의 결과는 404이고 범위 안의 권한 부족은 403이다."""
    first, second = uuid4(), uuid4()
    metadata = MetaData()
    project = Table('project', metadata, Column('id', Uuid(), primary_key=True))
    actor = HumanActor(uuid4(), uuid4(), 'owner@example.com', frozenset({'user'}), frozenset({'read'}))
    admin = HumanActor(uuid4(), uuid4(), 'admin@example.com', frozenset({'admin'}), frozenset())
    engine = create_engine('sqlite://', poolclass=NullPool)
    with engine.begin() as db:
        metadata.create_all(db)
        db.execute(project.insert(), [{'id': first}, {'id': second}])
        assert set(db.scalars(select(project.c.id).where(project_condition(admin, project.c.id)))) == {first, second}
        assert list(db.scalars(select(project.c.id).where(project_condition(actor, project.c.id)))) == []
        scoped = select(project.c.id).where(project_condition(actor, project.c.id, [first]))
        for hidden in (second, uuid4()):
            with pytest.raises(RequestError) as exc:
                require_project_found(db.scalar(scoped.where(project.c.id == hidden)))
            assert exc.value.status == 404
        assert require_project_found(db.scalar(scoped.where(project.c.id == first))) == first
        require_permission(actor, 'read')
        with pytest.raises(RequestError) as exc:
            require_permission(actor, 'write')
        assert exc.value.status == 403
