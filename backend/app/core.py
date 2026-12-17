from datetime import datetime
from fastapi import HTTPException
from sqlalchemy import exists, or_, select
from sqlalchemy.orm import Session
from .models import Notification, Participant, Task, TaskEvent, User, now
from .schemas import TASK_TYPES


def user_public(user: User | None):
    if not user:
        return None
    return {'id': user.id, 'username': '' if user.deleted_at else user.username,
            'full_name': f'{user.full_name} (удалён)' if user.deleted_at else user.full_name,
            'is_admin': user.is_admin, 'is_active': user.is_active,
            'telegram_connected': user.messenger_provider == 'telegram' and user.messenger_user_id is not None,
            'is_deleted': user.deleted_at is not None}


def can_view(db: Session, task: Task, user: User) -> bool:
    if user.is_admin or task.visibility == 'public':
        return True
    return db.scalar(select(exists().where(Participant.task_id == task.id, Participant.user_id == user.id)))


def get_task(db: Session, task_id: int, user: User) -> Task:
    task = db.get(Task, task_id)
    if not task or not can_view(db, task, user):
        raise HTTPException(404, 'Поручение не найдено')
    return task


def get_active_user(db: Session, user_id: int | None) -> User | None:
    if user_id is None:
        return None
    user = db.get(User, user_id)
    if not user or not user.is_active or user.deleted_at:
        raise HTTPException(422, 'Пользователь не найден или отключён')
    return user


def participant(db: Session, task: Task, user_id: int, assigned: bool = False):
    p = db.scalar(select(Participant).where(Participant.task_id == task.id, Participant.user_id == user_id))
    if not p:
        p = Participant(task_id=task.id, user_id=user_id)
        db.add(p)
    if assigned:
        p.last_assigned_at = now()
        p.last_seen_at = None
    return p


def event(db: Session, task: Task, actor: User | None, kind: str, details: dict | None = None):
    db.add(TaskEvent(task_id=task.id, actor_id=actor.id if actor else None, kind=kind, details=details or {}))


def notify(db: Session, task: Task, user_id: int, kind: str):
    db.add(Notification(task_id=task.id, user_id=user_id, kind=kind))


def validate_type(value: str):
    if value not in TASK_TYPES:
        raise HTTPException(422, 'Неизвестный тип поручения')


def validate_visibility(value: str):
    if value not in {'public', 'private'}:
        raise HTTPException(422, 'Неизвестный режим доступа')


def iso(value: datetime | None):
    return value.isoformat() if value else None


def task_public(db: Session, task: Task, user: User):
    p = db.scalar(select(Participant).where(Participant.task_id == task.id, Participant.user_id == user.id))
    unread = bool(p and p.last_assigned_at and (not p.last_seen_at or p.last_seen_at < p.last_assigned_at) and user.id in {task.executor_id, task.reviewer_id})
    return {
        'id': task.id, 'title': task.title, 'description': task.description, 'type': task.type,
        'status': task.status, 'visibility': task.visibility,
        'author': user_public(task.author), 'executor': user_public(task.executor), 'reviewer': user_public(task.reviewer),
        'created_at': iso(task.created_at), 'due_at': iso(task.due_at), 'completed_at': iso(task.completed_at),
        'cancel_reason': task.cancel_reason, 'overdue': task.status not in {'done', 'cancelled'} and task.due_at < now(),
        'unread': unread,
    }


def visible_tasks_query(user: User):
    query = select(Task)
    if not user.is_admin:
        query = query.where(or_(Task.visibility == 'public', exists().where(Participant.task_id == Task.id, Participant.user_id == user.id)))
    return query
