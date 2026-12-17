from datetime import timedelta
from io import BytesIO
from pathlib import Path
import logging
import secrets
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy import String, cast, delete, or_, select
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from .auth import admin_user, current_user, hash_password, make_session, token_hash, verify_password
from .core import event, get_active_user, get_task, iso, notify, participant, task_public, user_public, validate_type, validate_visibility, visible_tasks_query
from .db import get_db
from .models import AuthSession, CommentFile, DeadlineRequest, MessengerLink, Notification, Participant, Task, TaskComment, TaskEvent, TaskFile, User, now
from .schemas import CommentIn, DeadlineIn, DecisionIn, LoginIn, TaskIn, TaskPatch, UserIn, UserPatch
from .settings import settings
from .telegram import TelegramAdapter


app = FastAPI(title='Система поручений', version='0.1.0', docs_url='/api/docs', openapi_url='/api/openapi.json')
log = logging.getLogger(__name__)
LINK_ALPHABET = '23456789ABCDEFGHJKLMNPQRSTUVWXYZ'


def telegram_bot_ready() -> bool:
    adapter = TelegramAdapter(settings.telegram_bot_token, timeout=5)
    try:
        adapter.api('getMe', {})
        return True
    except Exception:
        return False
    finally:
        adapter.client.close()
TASK_TYPE_LABELS = {
    'urgent': 'Срочный',
    'recurring': 'Повторяющийся',
    'optional': 'Опциональный',
    'important': 'Важный',
}
TASK_STATUS_LABELS = {
    'new': 'Новая',
    'read': 'Прочитана',
    'in_progress': 'В работе',
    'review': 'На проверке',
    'done': 'Выполнена',
    'cancelled': 'Отменена',
}
TASK_VISIBILITY_LABELS = {'public': 'Открытый доступ', 'private': 'Закрытый доступ'}


def compact(value):
    if hasattr(value, 'isoformat'):
        return value.isoformat()
    return value


def deadline_request_public(item: DeadlineRequest):
    return {'id': item.id, 'requester': user_public(item.requester), 'proposed_due_at': iso(item.proposed_due_at),
            'reason': item.reason, 'status': item.status, 'created_at': iso(item.created_at), 'decided_at': iso(item.decided_at)}


def comment_public(item: TaskComment, files=()):
    return {'id': item.id, 'body': item.body, 'author': user_public(item.author), 'created_at': iso(item.created_at),
            'files': [file_public(file) for file in files]}


def event_public(item: TaskEvent):
    return {'id': item.id, 'kind': item.kind, 'details': item.details, 'actor': user_public(item.actor), 'created_at': iso(item.created_at)}


def file_public(item: TaskFile):
    return {'id': item.id, 'filename': item.filename, 'size': item.size,
            'uploaded_by': user_public(item.uploader), 'created_at': iso(item.created_at)}


def comments_public(db: Session, task_id: int):
    comments = db.scalars(select(TaskComment).where(TaskComment.task_id == task_id).order_by(TaskComment.id)).all()
    if not comments:
        return []
    files = db.scalars(select(CommentFile).where(CommentFile.comment_id.in_([item.id for item in comments])).order_by(CommentFile.id)).all()
    by_comment = {}
    for file in files:
        by_comment.setdefault(file.comment_id, []).append(file)
    return [comment_public(item, by_comment.get(item.id, ())) for item in comments]


def status_change(db, task, user, status):
    previous = task.status
    task.status = status
    event(db, task, user, 'status', {'from': previous, 'to': status})


def list_query(user, status=None, type=None, author_id=None, executor_id=None, reviewer_id=None, q=None, overdue=None, assigned_to_me=False):
    query = visible_tasks_query(user)
    if status:
        query = query.where(Task.status == status)
    if type:
        query = query.where(Task.type == type)
    if author_id:
        query = query.where(Task.author_id == author_id)
    if executor_id:
        query = query.where(Task.executor_id == executor_id)
    if reviewer_id:
        query = query.where(Task.reviewer_id == reviewer_id)
    if assigned_to_me:
        query = query.where(or_(Task.executor_id == user.id, Task.reviewer_id == user.id))
    if q:
        query = query.where(or_(Task.title.ilike(f'%{q}%'), cast(Task.id, String).ilike(f'%{q}%')))
    if overdue:
        query = query.where(Task.due_at < now(), Task.status.not_in(['done', 'cancelled']))
    return query.order_by(Task.due_at.asc(), Task.id.desc())


@app.get('/api/health')
def health():
    return {'ok': True}


@app.post('/api/sessions', status_code=201)
def login(data: LoginIn, response: Response, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.username == data.username))
    if not user or not user.is_active or user.deleted_at or not verify_password(data.password, user.password_hash):
        raise HTTPException(401, 'Неверный логин или пароль')
    token, csrf = make_session(db, user)
    response.set_cookie('fishes_session', token, httponly=True, samesite='lax', secure=False, max_age=14 * 86400, path='/')
    response.headers['Location'] = '/api/sessions/current'
    return {'user': user_public(user), 'csrf': csrf}


@app.delete('/api/sessions/current', status_code=204)
def logout(request: Request, response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.delete(request.state.auth_session)
    db.commit()
    response.delete_cookie('fishes_session', path='/')


@app.get('/api/sessions/current')
def me(request: Request, user: User = Depends(current_user)):
    return {'user': user_public(user), 'csrf': request.state.csrf}


@app.get('/api/users')
def users(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return [user_public(item) for item in db.scalars(select(User).where(User.deleted_at.is_(None)).order_by(User.full_name)).all() if item.is_active or user.is_admin]


@app.get('/api/users/{user_id}')
def user_detail(user_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    item = db.get(User, user_id)
    if not item or item.deleted_at or (not item.is_active and not user.is_admin):
        raise HTTPException(404, 'Пользователь не найден')
    return user_public(item)


@app.post('/api/users', status_code=201)
def create_user(data: UserIn, response: Response, admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    item = User(username=data.username, full_name=data.full_name.strip(), password_hash=hash_password(data.password), is_admin=data.is_admin)
    db.add(item)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, 'Логин уже занят')
    response.headers['Location'] = f'/api/users/{item.id}'
    return user_public(item)


@app.patch('/api/users/{user_id}')
def edit_user(user_id: int, data: UserPatch, admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    item = db.get(User, user_id)
    if not item or item.deleted_at:
        raise HTTPException(404, 'Пользователь не найден')
    changes = data.model_dump(exclude_unset=True)
    if item.id == admin.id and changes.get('is_active') is False:
        raise HTTPException(422, 'Нельзя отключить собственную учётную запись')
    for field, value in changes.items():
        setattr(item, 'password_hash' if field == 'password' else field, hash_password(value) if field == 'password' else value)
    db.commit()
    return user_public(item)


@app.delete('/api/users/{user_id}', status_code=204)
def delete_user(user_id: int, admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    if user_id == admin.id:
        raise HTTPException(422, 'Нельзя удалить собственную учётную запись')
    item = db.scalar(select(User).where(User.id == user_id).with_for_update())
    if not item or item.deleted_at:
        raise HTTPException(404, 'Пользователь не найден')
    active_tasks = db.scalars(select(Task.id).where(
        or_(Task.author_id == user_id, Task.executor_id == user_id, Task.reviewer_id == user_id),
        Task.status.not_in(['done', 'cancelled']),
    ).order_by(Task.id).limit(4)).all()
    if active_tasks:
        numbers = ', '.join(f'№{task_id}' for task_id in active_tasks)
        raise HTTPException(409, f'Нельзя удалить пользователя: есть незавершённые поручения ({numbers}). Сначала завершите их или назначьте другого исполнителя и проверяющего.')
    # Если история ссылается на пользователя, оставляем её участника без доступа к системе.
    has_history = any(db.scalar(query.limit(1)) is not None for query in (
        select(Task.id).where(or_(Task.author_id == user_id, Task.executor_id == user_id, Task.reviewer_id == user_id)),
        select(Participant.id).where(Participant.user_id == user_id),
        select(TaskEvent.id).where(TaskEvent.actor_id == user_id),
        select(TaskComment.id).where(TaskComment.author_id == user_id),
        select(TaskFile.id).where(TaskFile.uploaded_by == user_id),
        select(CommentFile.id).where(CommentFile.uploaded_by == user_id),
        select(DeadlineRequest.id).where(DeadlineRequest.requester_id == user_id),
    ))
    db.execute(delete(AuthSession).where(AuthSession.user_id == user_id))
    db.execute(delete(MessengerLink).where(MessengerLink.user_id == user_id))
    db.execute(delete(Notification).where(Notification.user_id == user_id))
    if has_history:
        item.deleted_at = now()
        item.is_active = False
        item.is_admin = False
        item.messenger_provider = None
        item.messenger_user_id = None
        item.username = f'deleted_{item.id}_{secrets.token_hex(6)}'
        item.password_hash = hash_password(secrets.token_urlsafe(32))
    else:
        db.delete(item)
    db.commit()


@app.get('/api/tasks')
def tasks(status: str | None = None, type: str | None = None, author_id: int | None = None, executor_id: int | None = None, reviewer_id: int | None = None, q: str | None = None, overdue: bool = False, assigned_to_me: bool = False, user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(list_query(user, status, type, author_id, executor_id, reviewer_id, q, overdue, assigned_to_me)).all()
    return [task_public(db, task, user) for task in rows]


@app.get('/api/tasks.xlsx')
def export_tasks(status: str | None = None, type: str | None = None, author_id: int | None = None, executor_id: int | None = None, reviewer_id: int | None = None, q: str | None = None, overdue: bool = False, assigned_to_me: bool = False, user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(list_query(user, status, type, author_id, executor_id, reviewer_id, q, overdue, assigned_to_me)).all()
    wb = Workbook()
    ws = wb.active
    ws.title = 'Поручения'
    ws.append(['№', 'Название', 'Тип', 'Статус', 'Автор', 'Исполнитель', 'Проверяющий', 'Доступ', 'Дата создания', 'Плановая дата', 'Фактическая дата', 'Просрочено'])
    safe = lambda value: "'" + value if isinstance(value, str) and value[:1] in {'=', '+', '-', '@'} else value
    for task in rows:
        ws.append([task.id, safe(task.title), TASK_TYPE_LABELS[task.type], TASK_STATUS_LABELS[task.status], safe(task.author.full_name), safe(task.executor.full_name), safe(task.reviewer.full_name) if task.reviewer else '', TASK_VISIBILITY_LABELS[task.visibility], iso(task.created_at), iso(task.due_at), iso(task.completed_at) or '', 'Да' if task.status not in {'done', 'cancelled'} and task.due_at < now() else 'Нет'])
    for cell in ws[1]:
        cell.font = Font(color='FFFFFF', bold=True)
        cell.fill = PatternFill('solid', fgColor='164A87')
    for column, width in {'A': 7, 'B': 35, 'C': 18, 'D': 18, 'E': 24, 'F': 24, 'G': 24, 'H': 16, 'I': 27, 'J': 27, 'K': 27, 'L': 14}.items():
        ws.column_dimensions[column].width = width
    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = ws.dimensions
    stream = BytesIO()
    wb.save(stream)
    stream.seek(0)
    return StreamingResponse(stream, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', headers={'Content-Disposition': "attachment; filename=tasks.xlsx; filename*=UTF-8''%D0%9F%D0%BE%D1%80%D1%83%D1%87%D0%B5%D0%BD%D0%B8%D1%8F.xlsx"})


@app.post('/api/tasks', status_code=201)
def create_task(data: TaskIn, response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)):
    validate_type(data.type)
    validate_visibility(data.visibility)
    get_active_user(db, data.executor_id)
    get_active_user(db, data.reviewer_id)
    task = Task(title=data.title.strip(), description=data.description, type=data.type, author_id=user.id, executor_id=data.executor_id, reviewer_id=data.reviewer_id, due_at=data.due_at, visibility=data.visibility)
    db.add(task)
    db.flush()
    participant(db, task, user.id)
    participant(db, task, data.executor_id, assigned=True)
    if data.reviewer_id is not None:
        participant(db, task, data.reviewer_id, assigned=True)
    event(db, task, user, 'created', {'title': task.title})
    notify(db, task, data.executor_id, 'assigned')
    if data.reviewer_id is not None and data.reviewer_id != data.executor_id:
        notify(db, task, data.reviewer_id, 'reviewer_assigned')
    db.commit()
    response.headers['Location'] = f'/api/tasks/{task.id}'
    return task_public(db, task, user)


@app.get('/api/tasks/{task_id}')
def task_detail(task_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    task = get_task(db, task_id, user)
    result = task_public(db, task, user)
    result['comments'] = comments_public(db, task_id)
    result['history'] = [event_public(e) for e in db.scalars(select(TaskEvent).where(TaskEvent.task_id == task_id).order_by(TaskEvent.id.desc())).all()]
    result['files'] = [file_public(f) for f in db.scalars(select(TaskFile).where(TaskFile.task_id == task_id).order_by(TaskFile.id)).all()]
    result['deadline_requests'] = [deadline_request_public(r) for r in db.scalars(select(DeadlineRequest).where(DeadlineRequest.task_id == task_id).order_by(DeadlineRequest.id.desc())).all()]
    return result


@app.delete('/api/tasks/{task_id}', status_code=204)
def delete_task(task_id: int, admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    task = db.scalar(select(Task).where(Task.id == task_id).with_for_update())
    if not task:
        raise HTTPException(404, 'Поручение не найдено')
    storage_keys = db.scalars(select(TaskFile.storage_key).where(TaskFile.task_id == task_id)).all()
    storage_keys += db.scalars(select(CommentFile.storage_key).join(TaskComment, CommentFile.comment_id == TaskComment.id).where(TaskComment.task_id == task_id)).all()
    # Уведомления не имеют ON DELETE CASCADE; остальные дочерние записи удалит PostgreSQL.
    db.execute(delete(Notification).where(Notification.task_id == task_id))
    db.delete(task)
    db.commit()
    for key in storage_keys:
        try:
            (settings.data_dir / 'attachments' / key).unlink(missing_ok=True)
        except OSError:
            log.exception('Не удалось удалить вложение %s поручения %s', key, task_id)


def transition_task(db: Session, task: Task, user: User, status: str, cancel_reason: str | None):
    if status == 'in_progress':
        if task.status in {'new', 'read'} and user.id == task.executor_id:
            participant(db, task, user.id).last_seen_at = now()
        elif task.status == 'review' and user.id == task.reviewer_id:
            participant(db, task, task.executor_id, assigned=True)
            notify(db, task, task.executor_id, 'returned')
        elif task.status in {'done', 'cancelled'} and user.id == task.author_id:
            task.completed_at = None
            task.cancel_reason = None
            participant(db, task, task.executor_id, assigned=True)
            notify(db, task, task.executor_id, 'reopened')
        else:
            raise HTTPException(409, 'Нельзя перевести поручение в работу')
    elif status == 'review':
        if task.status != 'in_progress' or user.id != task.executor_id or task.reviewer_id is None:
            raise HTTPException(409, 'Нельзя отправить на проверку')
        participant(db, task, task.reviewer_id, assigned=True)
        notify(db, task, task.reviewer_id, 'review_requested')
    elif status == 'done':
        allowed = (task.status == 'in_progress' and task.reviewer_id is None and user.id == task.executor_id) or (task.status == 'review' and user.id == task.reviewer_id)
        if not allowed:
            raise HTTPException(409, 'Нельзя завершить поручение')
        task.completed_at = now()
    elif status == 'cancelled':
        if user.id != task.author_id:
            raise HTTPException(403, 'Отменить может только автор поручения')
        if task.status in {'cancelled', 'done'}:
            raise HTTPException(409, 'Поручение уже завершено')
        task.cancel_reason = (cancel_reason or '').strip() or None
        event(db, task, user, 'cancel_reason', {'reason': task.cancel_reason})
    else:
        raise HTTPException(422, 'Неизвестный статус поручения')
    status_change(db, task, user, status)
    db.commit()
    return task_public(db, task, user)


@app.patch('/api/tasks/{task_id}')
def edit_task(task_id: int, data: TaskPatch, user: User = Depends(current_user), db: Session = Depends(get_db)):
    task = get_task(db, task_id, user)
    changes = data.model_dump(exclude_unset=True)
    if not changes:
        return task_public(db, task, user)
    if 'status' in changes:
        status = changes['status']
        if status is None or set(changes) - {'status', 'cancel_reason'} or ('cancel_reason' in changes and status != 'cancelled'):
            raise HTTPException(422, 'Статус изменяется отдельно от остальных полей')
        if status == task.status:
            return task_public(db, task, user)
        return transition_task(db, task, user, status, changes.get('cancel_reason'))
    if 'cancel_reason' in changes:
        raise HTTPException(422, 'Причина отмены указывается при смене статуса')
    if user.id != task.author_id:
        raise HTTPException(403, 'Изменять поручение может только его автор')
    if task.status in {'done', 'cancelled'}:
        raise HTTPException(409, 'Сначала возобновите поручение')
    if changes.get('executor_id') is None and 'executor_id' in changes:
        raise HTTPException(422, 'Исполнитель обязателен')
    if 'type' in changes:
        validate_type(changes['type'])
    if 'visibility' in changes:
        validate_visibility(changes['visibility'])
    for field in ('executor_id', 'reviewer_id'):
        if field in changes:
            get_active_user(db, changes[field])
    changed = {}
    for field, value in changes.items():
        previous = getattr(task, field)
        if previous != value:
            setattr(task, field, value)
            changed[field] = {'from': compact(previous), 'to': compact(value)}
    if 'executor_id' in changed:
        participant(db, task, task.executor_id, assigned=True)
        notify(db, task, task.executor_id, 'assigned')
    if 'reviewer_id' in changed and task.reviewer_id is not None:
        participant(db, task, task.reviewer_id, assigned=True)
        notify(db, task, task.reviewer_id, 'reviewer_assigned')
    if changed:
        event(db, task, user, 'edited', changed)
    db.commit()
    return task_public(db, task, user)


@app.put('/api/tasks/{task_id}/read-receipts/me')
def put_read_receipt(task_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    task = get_task(db, task_id, user)
    if user.id not in {task.executor_id, task.reviewer_id}:
        raise HTTPException(403, 'Отметить прочтение может исполнитель или проверяющий')
    receipt = participant(db, task, user.id)
    if not receipt.last_seen_at or (receipt.last_assigned_at and receipt.last_seen_at < receipt.last_assigned_at):
        receipt.last_seen_at = now()
    if user.id == task.executor_id and task.status == 'new':
        status_change(db, task, user, 'read')
    db.commit()
    return {'task_id': task.id, 'user_id': user.id, 'seen_at': iso(receipt.last_seen_at)}


@app.post('/api/tasks/{task_id}/comments', status_code=201)
def add_comment(task_id: int, data: CommentIn, response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)):
    task = get_task(db, task_id, user)
    comment = TaskComment(task_id=task.id, author_id=user.id, body=data.body.strip())
    db.add(comment)
    event(db, task, user, 'comment', {'body': comment.body})
    db.commit()
    response.headers['Location'] = f'/api/tasks/{task_id}/comments/{comment.id}'
    return comment_public(comment)


@app.post('/api/tasks/{task_id}/comments/with-files', status_code=201)
def add_comment_with_files(task_id: int, response: Response, body: str = Form(default=''),
                           uploads: list[UploadFile] | None = File(default=None),
                           user: User = Depends(current_user), db: Session = Depends(get_db)):
    task = get_task(db, task_id, user)
    body = body.strip()
    uploads = uploads or []
    if not body and not uploads:
        raise HTTPException(422, 'Добавьте текст или файл')
    if len(body) > 20000:
        raise HTTPException(422, 'Комментарий длиннее 20000 символов')
    comment = TaskComment(task_id=task.id, author_id=user.id, body=body)
    db.add(comment)
    db.flush()
    targets = []
    files = []
    try:
        for upload in uploads:
            filename, key, size, target = store_upload(upload)
            targets.append(target)
            item = CommentFile(comment_id=comment.id, uploaded_by=user.id, filename=filename,
                               storage_key=key, mime_type=upload.content_type or 'application/octet-stream', size=size)
            db.add(item)
            files.append(item)
        event(db, task, user, 'comment', {'body': body, 'files': [item.filename for item in files]})
        db.commit()
    except Exception:
        db.rollback()
        for target in targets:
            target.unlink(missing_ok=True)
        raise
    response.headers['Location'] = f'/api/tasks/{task_id}/comments/{comment.id}'
    return comment_public(comment, files)


@app.get('/api/tasks/{task_id}/comments')
def comments(task_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    get_task(db, task_id, user)
    return comments_public(db, task_id)


@app.get('/api/tasks/{task_id}/comments/{comment_id}')
def comment_detail(task_id: int, comment_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    get_task(db, task_id, user)
    comment = db.get(TaskComment, comment_id)
    if not comment or comment.task_id != task_id:
        raise HTTPException(404, 'Комментарий не найден')
    files = db.scalars(select(CommentFile).where(CommentFile.comment_id == comment_id).order_by(CommentFile.id)).all()
    return comment_public(comment, files)


@app.get('/api/tasks/{task_id}/events')
def events(task_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    get_task(db, task_id, user)
    return [event_public(item) for item in db.scalars(select(TaskEvent).where(TaskEvent.task_id == task_id).order_by(TaskEvent.id.desc())).all()]


@app.get('/api/tasks/{task_id}/events/{event_id}')
def event_detail(task_id: int, event_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    get_task(db, task_id, user)
    item = db.get(TaskEvent, event_id)
    if not item or item.task_id != task_id:
        raise HTTPException(404, 'Событие не найдено')
    return event_public(item)


@app.post('/api/tasks/{task_id}/deadline-requests', status_code=201)
def request_deadline(task_id: int, data: DeadlineIn, response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)):
    task = get_task(db, task_id, user)
    if user.id != task.executor_id or task.status not in {'new', 'read', 'in_progress'}:
        raise HTTPException(403, 'Запросить перенос может текущий исполнитель')
    existing = db.scalar(select(DeadlineRequest).where(DeadlineRequest.task_id == task.id, DeadlineRequest.status == 'pending'))
    if existing:
        raise HTTPException(409, 'Запрос на перенос уже ожидает решения')
    item = DeadlineRequest(task_id=task.id, requester_id=user.id, proposed_due_at=data.proposed_due_at, reason=data.reason.strip())
    db.add(item)
    event(db, task, user, 'deadline_requested', {'proposed_due_at': iso(data.proposed_due_at), 'reason': item.reason})
    notify(db, task, task.author_id, 'deadline_requested')
    db.commit()
    response.headers['Location'] = f'/api/tasks/{task_id}/deadline-requests/{item.id}'
    return deadline_request_public(item)


@app.get('/api/tasks/{task_id}/deadline-requests/{request_id}')
def deadline_request_detail(task_id: int, request_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    get_task(db, task_id, user)
    item = db.get(DeadlineRequest, request_id)
    if not item or item.task_id != task_id:
        raise HTTPException(404, 'Запрос не найден')
    return deadline_request_public(item)


@app.get('/api/tasks/{task_id}/deadline-requests')
def deadline_requests(task_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    get_task(db, task_id, user)
    return [deadline_request_public(item) for item in db.scalars(select(DeadlineRequest).where(DeadlineRequest.task_id == task_id).order_by(DeadlineRequest.id.desc())).all()]


@app.patch('/api/tasks/{task_id}/deadline-requests/{request_id}')
def decide_deadline(task_id: int, request_id: int, data: DecisionIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    task = get_task(db, task_id, user)
    item = db.get(DeadlineRequest, request_id)
    if user.id != task.author_id or not item or item.task_id != task.id or item.status != 'pending':
        raise HTTPException(409, 'Запрос недоступен для решения')
    item.status = data.status
    item.decided_at = now()
    if data.status == 'approved':
        old = task.due_at
        task.due_at = item.proposed_due_at
        event(db, task, user, 'deadline_changed', {'from': iso(old), 'to': iso(task.due_at), 'reason': item.reason})
    event(db, task, user, 'deadline_decided', {'request_id': item.id, 'decision': item.status})
    notify(db, task, item.requester_id, 'deadline_decided')
    db.commit()
    return deadline_request_public(item)


def store_upload(upload: UploadFile):
    filename = Path(upload.filename or 'file').name[:255]
    key = secrets.token_hex(24)
    directory = settings.data_dir / 'attachments'
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / key
    size = 0
    try:
        with target.open('wb') as output:
            while chunk := upload.file.read(1024 * 1024):
                size += len(chunk)
                if size > 25 * 1024 * 1024:
                    raise HTTPException(413, 'Файл больше 25 МБ')
                output.write(chunk)
        return filename, key, size, target
    except Exception:
        target.unlink(missing_ok=True)
        raise


@app.post('/api/tasks/{task_id}/files', status_code=201)
def upload_file(task_id: int, response: Response, upload: UploadFile = File(...), user: User = Depends(current_user), db: Session = Depends(get_db)):
    task = get_task(db, task_id, user)
    if user.id != task.author_id:
        raise HTTPException(403, 'Добавлять файлы поручения может только его автор')
    if task.status in {'done', 'cancelled'}:
        raise HTTPException(409, 'Сначала возобновите поручение')
    filename, key, size, target = store_upload(upload)
    try:
        item = TaskFile(task_id=task.id, uploaded_by=user.id, filename=filename, storage_key=key, mime_type=upload.content_type or 'application/octet-stream', size=size)
        db.add(item)
        event(db, task, user, 'file_added', {'filename': filename, 'size': size})
        db.commit()
        response.headers['Location'] = f'/api/tasks/{task_id}/files/{item.id}'
        return file_public(item)
    except Exception:
        db.rollback()
        target.unlink(missing_ok=True)
        raise


@app.get('/api/tasks/{task_id}/files/{file_id}')
def download_file(task_id: int, file_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    get_task(db, task_id, user)
    item = db.get(TaskFile, file_id)
    if not item or item.task_id != task_id:
        raise HTTPException(404, 'Файл не найден')
    target = settings.data_dir / 'attachments' / item.storage_key
    if not target.is_file():
        raise HTTPException(404, 'Файл отсутствует в хранилище')
    return FileResponse(target, media_type=item.mime_type, filename=item.filename)


@app.get('/api/tasks/{task_id}/files')
def files(task_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    get_task(db, task_id, user)
    return [file_public(item) for item in db.scalars(select(TaskFile).where(TaskFile.task_id == task_id).order_by(TaskFile.id)).all()]


@app.get('/api/tasks/{task_id}/comments/{comment_id}/files/{file_id}')
def download_comment_file(task_id: int, comment_id: int, file_id: int,
                          user: User = Depends(current_user), db: Session = Depends(get_db)):
    get_task(db, task_id, user)
    comment = db.get(TaskComment, comment_id)
    if not comment or comment.task_id != task_id:
        raise HTTPException(404, 'Комментарий не найден')
    item = db.get(CommentFile, file_id)
    if not item or item.comment_id != comment_id:
        raise HTTPException(404, 'Файл не найден')
    target = settings.data_dir / 'attachments' / item.storage_key
    if not target.is_file():
        raise HTTPException(404, 'Файл отсутствует в хранилище')
    return FileResponse(target, media_type=item.mime_type, filename=item.filename)


@app.post('/api/messenger-links', status_code=201)
def telegram_link(response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not settings.telegram_bot_token or not settings.telegram_bot_username:
        raise HTTPException(503, 'Имя Telegram-бота не настроено')
    if not telegram_bot_ready():
        raise HTTPException(503, 'Telegram-бот недоступен. Проверьте токен бота в настройках сервера.')
    code = ''.join(secrets.choice(LINK_ALPHABET) for _ in range(10))
    db.execute(delete(MessengerLink).where(MessengerLink.user_id == user.id, MessengerLink.provider == 'telegram'))
    link = MessengerLink(user_id=user.id, provider='telegram', token_hash=token_hash(code), expires_at=now() + timedelta(minutes=10))
    db.add(link)
    db.commit()
    response.headers['Location'] = f'/api/messenger-links/{link.id}'
    return {'id': link.id, 'code': code, 'bot_url': f'https://t.me/{settings.telegram_bot_username}', 'expires_in': 600}


@app.get('/api/messenger-links/{link_id}')
def telegram_link_status(link_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    link = db.get(MessengerLink, link_id)
    if link and (link.user_id != user.id or link.provider != 'telegram'):
        raise HTTPException(404, 'Код не найден')
    if link:
        return {'status': 'pending' if link.expires_at >= now() else 'expired', 'telegram_connected': user.messenger_provider == 'telegram' and user.messenger_user_id is not None}
    replacement = db.scalar(select(MessengerLink.id).where(MessengerLink.user_id == user.id, MessengerLink.provider == 'telegram', MessengerLink.expires_at >= now()))
    if replacement:
        return {'status': 'replaced', 'telegram_connected': user.messenger_provider == 'telegram' and user.messenger_user_id is not None}
    connected = user.messenger_provider == 'telegram' and user.messenger_user_id is not None
    return {'status': 'connected' if connected else 'expired', 'telegram_connected': connected}
