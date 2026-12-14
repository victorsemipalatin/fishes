from datetime import timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.auth import admin_user
from app.db import Base
from app.main import app, delete_task
from app.models import DeadlineRequest, Notification, Participant, Task, TaskComment, TaskEvent, TaskFile, User, now
from app.settings import settings


def test_only_admin_can_delete_task_with_related_data_and_file(tmp_path, monkeypatch):
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    with engine.connect() as connection:
        connection.exec_driver_sql("ATTACH DATABASE ':memory:' AS app")
        connection.exec_driver_sql('PRAGMA foreign_keys=ON')
        Base.metadata.create_all(connection)

    monkeypatch.setattr(settings, 'data_dir', tmp_path)
    route = next(route for route in app.routes if route.path == '/api/tasks/{task_id}' and 'DELETE' in route.methods)
    assert any(dependency.call is admin_user for dependency in route.dependant.dependencies)

    with Session(engine, expire_on_commit=False) as db:
        admin = User(username='admin', full_name='Администратор', password_hash='test', is_admin=True)
        member = User(username='member', full_name='Участник', password_hash='test')
        db.add_all([admin, member])
        db.flush()
        task = Task(title='Поручение', type='important', author_id=admin.id, executor_id=member.id, due_at=now() + timedelta(days=1))
        db.add(task)
        db.flush()
        task_id = task.id
        db.add_all([
            Participant(task_id=task_id, user_id=member.id),
            TaskEvent(task_id=task_id, actor_id=admin.id, kind='created', details={}),
            TaskComment(task_id=task_id, author_id=member.id, body='Комментарий'),
            TaskFile(task_id=task_id, uploaded_by=admin.id, filename='note.txt', storage_key='test-delete-key', mime_type='text/plain', size=4),
            DeadlineRequest(task_id=task_id, requester_id=member.id, proposed_due_at=now() + timedelta(days=2), reason='Причина'),
            Notification(task_id=task_id, user_id=member.id, kind='assigned'),
        ])
        db.commit()

        attachment = tmp_path / 'attachments' / 'test-delete-key'
        attachment.parent.mkdir()
        attachment.write_bytes(b'test')

        with pytest.raises(HTTPException) as forbidden:
            admin_user(member)
        assert forbidden.value.status_code == 403
        assert db.get(Task, task_id) is not None

        assert delete_task(task_id, admin, db) is None
        for model in (Task, Participant, TaskEvent, TaskComment, TaskFile, DeadlineRequest, Notification):
            assert db.scalar(select(func.count()).select_from(model)) == 0, model.__name__
        assert not attachment.exists()

        with pytest.raises(HTTPException) as missing:
            delete_task(task_id, admin, db)
        assert missing.value.status_code == 404
