from datetime import datetime, timezone
from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from .db import Base


def now():
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = 'users'
    __table_args__ = (
        CheckConstraint('(messenger_provider IS NULL) = (messenger_user_id IS NULL)', name='ck_users_messenger_identity'),
        UniqueConstraint('messenger_provider', 'messenger_user_id', name='uq_users_messenger_identity'),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(160))
    password_hash: Mapped[str] = mapped_column(Text)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    messenger_provider: Mapped[str | None] = mapped_column(String(32))
    messenger_user_id: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuthSession(Base):
    __tablename__ = 'auth_sessions'
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('app.users.id', ondelete='CASCADE'))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    csrf_token: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Task(Base):
    __tablename__ = 'tasks'
    __table_args__ = (
        CheckConstraint("type IN ('urgent', 'recurring', 'optional', 'important')", name='ck_tasks_type'),
        CheckConstraint("status IN ('new', 'read', 'in_progress', 'review', 'done', 'cancelled')", name='ck_tasks_status'),
        CheckConstraint("visibility IN ('public', 'private')", name='ck_tasks_visibility'),
        Index('ix_tasks_due_id', 'due_at', 'id'),
        Index('ix_tasks_executor_due', 'executor_id', 'due_at'),
        Index('ix_tasks_reviewer_due', 'reviewer_id', 'due_at'),
        Index('ix_tasks_status_due', 'status', 'due_at'),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(250))
    description: Mapped[str] = mapped_column(Text, default='')
    type: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(30), default='new')
    visibility: Mapped[str] = mapped_column(String(20), default='public')
    author_id: Mapped[int] = mapped_column(ForeignKey('app.users.id'))
    executor_id: Mapped[int] = mapped_column(ForeignKey('app.users.id'))
    reviewer_id: Mapped[int | None] = mapped_column(ForeignKey('app.users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_reason: Mapped[str | None] = mapped_column(Text)
    author: Mapped[User] = relationship(foreign_keys=[author_id])
    executor: Mapped[User] = relationship(foreign_keys=[executor_id])
    reviewer: Mapped[User | None] = relationship(foreign_keys=[reviewer_id])


class Participant(Base):
    __tablename__ = 'task_participants'
    __table_args__ = (UniqueConstraint('task_id', 'user_id'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey('app.tasks.id', ondelete='CASCADE'), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('app.users.id'), index=True)
    last_assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TaskEvent(Base):
    __tablename__ = 'task_events'
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey('app.tasks.id', ondelete='CASCADE'), index=True)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey('app.users.id'))
    kind: Mapped[str] = mapped_column(String(40))
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    actor: Mapped[User | None] = relationship()


class TaskComment(Base):
    __tablename__ = 'task_comments'
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey('app.tasks.id', ondelete='CASCADE'), index=True)
    author_id: Mapped[int] = mapped_column(ForeignKey('app.users.id'))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    author: Mapped[User] = relationship()


class TaskFile(Base):
    __tablename__ = 'task_files'
    __table_args__ = (CheckConstraint('size >= 0', name='ck_task_files_size'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey('app.tasks.id', ondelete='CASCADE'), index=True)
    uploaded_by: Mapped[int] = mapped_column(ForeignKey('app.users.id'))
    filename: Mapped[str] = mapped_column(String(255))
    storage_key: Mapped[str] = mapped_column(String(64), unique=True)
    mime_type: Mapped[str] = mapped_column(String(200))
    size: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    uploader: Mapped[User] = relationship()


class CommentFile(Base):
    __tablename__ = 'comment_files'
    __table_args__ = (CheckConstraint('size >= 0', name='ck_comment_files_size'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    comment_id: Mapped[int] = mapped_column(ForeignKey('app.task_comments.id', ondelete='CASCADE'), index=True)
    uploaded_by: Mapped[int] = mapped_column(ForeignKey('app.users.id'))
    filename: Mapped[str] = mapped_column(String(255))
    storage_key: Mapped[str] = mapped_column(String(64), unique=True)
    mime_type: Mapped[str] = mapped_column(String(200))
    size: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    uploader: Mapped[User] = relationship()


class DeadlineRequest(Base):
    __tablename__ = 'deadline_requests'
    __table_args__ = (CheckConstraint("status IN ('pending', 'approved', 'rejected')", name='ck_deadline_requests_status'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey('app.tasks.id', ondelete='CASCADE'), index=True)
    requester_id: Mapped[int] = mapped_column(ForeignKey('app.users.id'))
    proposed_due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default='pending')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    requester: Mapped[User] = relationship(foreign_keys=[requester_id])


class MessengerLink(Base):
    __tablename__ = 'messenger_links'
    __table_args__ = (UniqueConstraint('user_id', 'provider', name='uq_messenger_links_user_provider'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('app.users.id', ondelete='CASCADE'))
    provider: Mapped[str] = mapped_column(String(32))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Notification(Base):
    __tablename__ = 'notifications'
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'sent')", name='ck_notifications_status'),
        CheckConstraint('attempts >= 0', name='ck_notifications_attempts'),
        Index('ix_notifications_status_id', 'status', 'id'),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('app.users.id'))
    task_id: Mapped[int] = mapped_column(ForeignKey('app.tasks.id'))
    kind: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20), default='pending')
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
