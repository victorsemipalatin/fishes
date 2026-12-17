from datetime import timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.auth import admin_user
from app.core import user_public
from app.db import Base
from app.main import app, delete_user
from app.models import AuthSession, MessengerLink, Notification, Task, TaskComment, User, now


def database():
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    with engine.connect() as connection:
        connection.exec_driver_sql("ATTACH DATABASE ':memory:' AS app")
        connection.exec_driver_sql('PRAGMA foreign_keys=ON')
        Base.metadata.create_all(connection)
    return engine


def test_admin_deletes_user_access_but_preserves_completed_task_history():
    route = next(route for route in app.routes if route.path == '/api/users/{user_id}' and 'DELETE' in route.methods)
    assert any(dependency.call is admin_user for dependency in route.dependant.dependencies)
    with Session(database(), expire_on_commit=False) as db:
        admin = User(username='admin', full_name='Администратор', password_hash='test', is_admin=True)
        member = User(username='member', full_name='Сотрудник', password_hash='test', messenger_provider='telegram', messenger_user_id='123456')
        db.add_all([admin, member])
        db.flush()
        task = Task(title='Завершённое поручение', type='important', status='done',
                    author_id=admin.id, executor_id=member.id, due_at=now() + timedelta(days=1))
        db.add(task)
        db.flush()
        db.add_all([
            TaskComment(task_id=task.id, author_id=member.id, body='Выполнено'),
            AuthSession(user_id=member.id, token_hash='token', csrf_token='csrf', expires_at=now() + timedelta(days=1)),
            MessengerLink(user_id=member.id, provider='telegram', token_hash='link', expires_at=now() + timedelta(days=1)),
            Notification(task_id=task.id, user_id=member.id, kind='assigned'),
        ])
        db.commit()

        with pytest.raises(HTTPException) as forbidden:
            admin_user(member)
        assert forbidden.value.status_code == 403
        with pytest.raises(HTTPException) as self_delete:
            delete_user(admin.id, admin, db)
        assert self_delete.value.status_code == 422

        assert delete_user(member.id, admin, db) is None
        db.refresh(member)
        assert member.deleted_at and not member.is_active and member.messenger_user_id is None and member.messenger_provider is None
        assert member.username.startswith(f'deleted_{member.id}_')
        assert user_public(member)['full_name'] == 'Сотрудник (удалён)'
        assert db.get(Task, task.id).executor_id == member.id
        assert db.scalar(select(func.count()).select_from(TaskComment)) == 1
        for model in (AuthSession, MessengerLink, Notification):
            assert db.scalar(select(func.count()).select_from(model)) == 0
        with pytest.raises(HTTPException) as already_deleted:
            delete_user(member.id, admin, db)
        assert already_deleted.value.status_code == 404


def test_user_with_active_task_cannot_be_deleted():
    with Session(database(), expire_on_commit=False) as db:
        admin = User(username='admin', full_name='Администратор', password_hash='test', is_admin=True)
        member = User(username='member', full_name='Сотрудник', password_hash='test')
        db.add_all([admin, member])
        db.flush()
        db.add(Task(title='В работе', type='important', status='in_progress',
                    author_id=admin.id, executor_id=member.id, due_at=now() + timedelta(days=1)))
        db.commit()
        with pytest.raises(HTTPException) as conflict:
            delete_user(member.id, admin, db)
        assert conflict.value.status_code == 409
        db.refresh(member)
        assert member.deleted_at is None and member.is_active


def test_user_without_history_is_removed_from_database():
    with Session(database(), expire_on_commit=False) as db:
        admin = User(username='admin', full_name='Администратор', password_hash='test', is_admin=True)
        member = User(username='member', full_name='Сотрудник', password_hash='test', messenger_provider='telegram', messenger_user_id='123456')
        db.add_all([admin, member])
        db.flush()
        member_id = member.id
        db.add_all([
            AuthSession(user_id=member_id, token_hash='token', csrf_token='csrf', expires_at=now() + timedelta(days=1)),
            MessengerLink(user_id=member_id, provider='telegram', token_hash='link', expires_at=now() + timedelta(days=1)),
        ])
        db.commit()

        assert delete_user(member_id, admin, db) is None
        assert db.get(User, member_id) is None
        assert db.scalar(select(func.count()).select_from(AuthSession)) == 0
        assert db.scalar(select(func.count()).select_from(MessengerLink)) == 0

        db.add(User(username='member', full_name='Новый сотрудник', password_hash='test'))
        db.commit()
