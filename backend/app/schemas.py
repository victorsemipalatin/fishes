from datetime import datetime
from typing import Literal
from pydantic import BaseModel, Field, field_validator


TASK_TYPES = {'urgent', 'recurring', 'optional', 'important'}
STATUSES = {'new', 'read', 'in_progress', 'review', 'done', 'cancelled'}


def aware(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError('Укажите часовой пояс')
    return value


class LoginIn(BaseModel):
    username: str
    password: str


class UserIn(BaseModel):
    username: str = Field(min_length=3, max_length=80, pattern=r'^[\p{L}\p{N}_.-]+$')
    full_name: str = Field(min_length=1, max_length=160)
    password: str = Field(min_length=10)
    is_admin: bool = False


class UserPatch(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=160)
    password: str | None = Field(default=None, min_length=10)
    is_admin: bool | None = None
    is_active: bool | None = None


class TaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=250)
    description: str = ''
    type: str
    executor_id: int
    reviewer_id: int | None = None
    due_at: datetime
    visibility: str = 'public'

    _due_aware = field_validator('due_at')(aware)

    @field_validator('title')
    @classmethod
    def nonblank_title(cls, value):
        if not value.strip():
            raise ValueError('Название не может быть пустым')
        return value.strip()


class TaskPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=250)
    description: str | None = None
    type: str | None = None
    executor_id: int | None = None
    reviewer_id: int | None = None
    due_at: datetime | None = None
    visibility: str | None = None
    status: Literal['in_progress', 'review', 'done', 'cancelled'] | None = None
    cancel_reason: str | None = Field(default=None, max_length=2000)

    @field_validator('due_at')
    @classmethod
    def check_due(cls, value):
        if value is None:
            raise ValueError('Плановая дата обязательна')
        return aware(value)

    @field_validator('title', 'type', 'visibility')
    @classmethod
    def nonblank_required(cls, value):
        if value is None or not value.strip():
            raise ValueError('Поле не может быть пустым')
        return value.strip()


class CommentIn(BaseModel):
    body: str = Field(min_length=1, max_length=20000)

    @field_validator('body')
    @classmethod
    def nonblank_body(cls, value):
        if not value.strip():
            raise ValueError('Комментарий не может быть пустым')
        return value.strip()


class DeadlineIn(BaseModel):
    proposed_due_at: datetime
    reason: str = Field(min_length=1, max_length=2000)

    _proposed_aware = field_validator('proposed_due_at')(aware)


class DecisionIn(BaseModel):
    status: Literal['approved', 'rejected']
