from datetime import timedelta
from io import BytesIO
from pathlib import Path
import secrets
from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy import String, cast, delete, or_, select
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from .auth import admin_user, current_user, hash_password, make_session, token_hash, verify_password
from .core import event, get_active_user, get_task, iso, notify, participant, task_public, user_public, validate_type, validate_visibility, visible_tasks_query
from .db import get_db
from .models import AuthSession, DeadlineRequest, Notification, Participant, Task, TaskComment, TaskEvent, TaskFile, TelegramLink, User, now
from .schemas import CancelIn, CommentIn, DeadlineIn, DecisionIn, LoginIn, TaskIn, TaskPatch, UserIn, UserPatch
from .settings import settings


app = FastAPI(title='Система поручений', version='0.1.0')
LINK_ALPHABET = '23456789ABCDEFGHJKLMNPQRSTUVWXYZ'


def compact(value):
    if hasattr(value, 'isoformat'):
        return value.isoformat()
    return value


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


@app.post('/api/auth/login')
def login(data: LoginIn, response: Response, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.username == data.username))
    if not user or not user.is_active or not verify_password(data.password, user.password_hash):
        raise HTTPException(401, 'Неверный логин или пароль')
    token, csrf = make_session(db, user)
    response.set_cookie('fishes_session', token, httponly=True, samesite='lax', secure=False, max_age=14 * 86400, path='/')
    return {'user': user_public(user), 'csrf': csrf}


@app.post('/api/auth/logout')
def logout(request: Request, response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.delete(request.state.auth_session)
    db.commit()
    response.delete_cookie('fishes_session', path='/')
    return {'ok': True}


@app.get('/api/auth/me')
def me(request: Request, user: User = Depends(current_user)):
    return {'user': user_public(user), 'csrf': request.state.csrf}


@app.get('/api/users')
def users(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return [user_public(item) for item in db.scalars(select(User).order_by(User.full_name)).all() if item.is_active or user.is_admin]


@app.post('/api/users', status_code=201)
def create_user(data: UserIn, admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    item = User(username=data.username, full_name=data.full_name.strip(), password_hash=hash_password(data.password), is_admin=data.is_admin)
    db.add(item)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, 'Логин уже занят')
    return user_public(item)


@app.patch('/api/users/{user_id}')
def edit_user(user_id: int, data: UserPatch, admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    item = db.get(User, user_id)
    if not item:
        raise HTTPException(404, 'Пользователь не найден')
    changes = data.model_dump(exclude_unset=True)
    if item.id == admin.id and changes.get('is_active') is False:
        raise HTTPException(422, 'Нельзя отключить собственную учётную запись')
    for field, value in changes.items():
        setattr(item, 'password_hash' if field == 'password' else field, hash_password(value) if field == 'password' else value)
    db.commit()
    return user_public(item)


@app.get('/api/tasks')
def tasks(status: str | None = None, type: str | None = None, author_id: int | None = None, executor_id: int | None = None, reviewer_id: int | None = None, q: str | None = None, overdue: bool = False, assigned_to_me: bool = False, user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(list_query(user, status, type, author_id, executor_id, reviewer_id, q, overdue, assigned_to_me)).all()
    return [task_public(db, task, user) for task in rows]


@app.get('/api/tasks/export')
def export_tasks(status: str | None = None, type: str | None = None, author_id: int | None = None, executor_id: int | None = None, reviewer_id: int | None = None, q: str | None = None, overdue: bool = False, assigned_to_me: bool = False, user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(list_query(user, status, type, author_id, executor_id, reviewer_id, q, overdue, assigned_to_me)).all()
    wb = Workbook()
    ws = wb.active
    ws.title = 'Поручения'
    ws.append(['№', 'Название', 'Тип', 'Статус', 'Автор', 'Исполнитель', 'Проверяющий', 'Доступ', 'Дата создания', 'Плановая дата', 'Фактическая дата', 'Просрочено'])
    safe = lambda value: "'" + value if isinstance(value, str) and value[:1] in {'=', '+', '-', '@'} else value
    for task in rows:
        ws.append([task.id, safe(task.title), task.type, task.status, safe(task.author.full_name), safe(task.executor.full_name), safe(task.reviewer.full_name) if task.reviewer else '', task.visibility, iso(task.created_at), iso(task.due_at), iso(task.completed_at) or '', 'Да' if task.status not in {'done', 'cancelled'} and task.due_at < now() else 'Нет'])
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
    return StreamingResponse(stream, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', headers={'Content-Disposition': 'attachment; filename="tasks.xlsx"'})


@app.post('/api/tasks', status_code=201)
def create_task(data: TaskIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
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
    return task_public(db, task, user)


@app.get('/api/tasks/{task_id}')
def task_detail(task_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    task = get_task(db, task_id, user)
    result = task_public(db, task, user)
    result['comments'] = [{'id': c.id, 'body': c.body, 'author': user_public(c.author), 'created_at': iso(c.created_at)} for c in db.scalars(select(TaskComment).where(TaskComment.task_id == task_id).order_by(TaskComment.id)).all()]
    result['history'] = [{'id': e.id, 'kind': e.kind, 'details': e.details, 'actor': user_public(e.actor), 'created_at': iso(e.created_at)} for e in db.scalars(select(TaskEvent).where(TaskEvent.task_id == task_id).order_by(TaskEvent.id.desc())).all()]
    result['files'] = [{'id': f.id, 'filename': f.filename, 'size': f.size, 'uploaded_by': user_public(f.uploader), 'created_at': iso(f.created_at)} for f in db.scalars(select(TaskFile).where(TaskFile.task_id == task_id).order_by(TaskFile.id)).all()]
    result['deadline_requests'] = [{'id': r.id, 'requester': user_public(r.requester), 'proposed_due_at': iso(r.proposed_due_at), 'reason': r.reason, 'status': r.status, 'created_at': iso(r.created_at), 'decided_at': iso(r.decided_at)} for r in db.scalars(select(DeadlineRequest).where(DeadlineRequest.task_id == task_id).order_by(DeadlineRequest.id.desc())).all()]
    return result


@app.patch('/api/tasks/{task_id}')
def edit_task(task_id: int, data: TaskPatch, user: User = Depends(current_user), db: Session = Depends(get_db)):
    task = get_task(db, task_id, user)
    changes = data.model_dump(exclude_unset=True)
    if not changes:
        return task_public(db, task, user)
    owner = user.id == task.author_id or user.is_admin
    if not owner and (user.id != task.executor_id or set(changes) != {'executor_id'}):
        raise HTTPException(403, 'Недостаточно прав для изменения поручения')
    if not owner and task.status == 'review':
        raise HTTPException(409, 'Поручение находится у проверяющего')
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


@app.post('/api/tasks/{task_id}/seen')
def mark_seen(task_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    task = get_task(db, task_id, user)
    if user.id not in {task.executor_id, task.reviewer_id}:
        return task_public(db, task, user)
    p = participant(db, task, user.id)
    p.last_seen_at = now()
    if user.id == task.executor_id and task.status == 'new':
        status_change(db, task, user, 'read')
    db.commit()
    return task_public(db, task, user)


@app.post('/api/tasks/{task_id}/start')
def start_task(task_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    task = get_task(db, task_id, user)
    if user.id != task.executor_id or task.status not in {'new', 'read'}:
        raise HTTPException(409, 'Нельзя начать выполнение')
    participant(db, task, user.id).last_seen_at = now()
    status_change(db, task, user, 'in_progress')
    db.commit()
    return task_public(db, task, user)


@app.post('/api/tasks/{task_id}/submit-review')
def submit_review(task_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    task = get_task(db, task_id, user)
    if user.id != task.executor_id or task.status != 'in_progress' or task.reviewer_id is None:
        raise HTTPException(409, 'Нельзя отправить на проверку')
    status_change(db, task, user, 'review')
    participant(db, task, task.reviewer_id, assigned=True)
    notify(db, task, task.reviewer_id, 'review_requested')
    db.commit()
    return task_public(db, task, user)


@app.post('/api/tasks/{task_id}/complete')
def complete_task(task_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    task = get_task(db, task_id, user)
    allowed = (task.status == 'in_progress' and task.reviewer_id is None and user.id == task.executor_id) or (task.status == 'review' and user.id == task.reviewer_id)
    if not allowed:
        raise HTTPException(409, 'Нельзя завершить поручение')
    status_change(db, task, user, 'done')
    task.completed_at = now()
    db.commit()
    return task_public(db, task, user)


@app.post('/api/tasks/{task_id}/return')
def return_task(task_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    task = get_task(db, task_id, user)
    if task.status != 'review' or user.id != task.reviewer_id:
        raise HTTPException(409, 'Нельзя вернуть на доработку')
    status_change(db, task, user, 'in_progress')
    participant(db, task, task.executor_id, assigned=True)
    notify(db, task, task.executor_id, 'returned')
    db.commit()
    return task_public(db, task, user)


@app.post('/api/tasks/{task_id}/cancel')
def cancel_task(task_id: int, data: CancelIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    task = get_task(db, task_id, user)
    if user.id != task.author_id and not user.is_admin:
        raise HTTPException(403, 'Отменить может автор или администратор')
    if task.status in {'cancelled', 'done'}:
        raise HTTPException(409, 'Поручение уже завершено')
    task.cancel_reason = data.reason.strip() or None
    status_change(db, task, user, 'cancelled')
    event(db, task, user, 'cancel_reason', {'reason': task.cancel_reason})
    db.commit()
    return task_public(db, task, user)


@app.post('/api/tasks/{task_id}/reopen')
def reopen_task(task_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    task = get_task(db, task_id, user)
    if user.id != task.author_id or task.status not in {'done', 'cancelled'}:
        raise HTTPException(409, 'Возобновить может автор завершённого поручения')
    task.completed_at = None
    task.cancel_reason = None
    status_change(db, task, user, 'in_progress')
    participant(db, task, task.executor_id, assigned=True)
    notify(db, task, task.executor_id, 'reopened')
    db.commit()
    return task_public(db, task, user)


@app.post('/api/tasks/{task_id}/comments', status_code=201)
def add_comment(task_id: int, data: CommentIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    task = get_task(db, task_id, user)
    comment = TaskComment(task_id=task.id, author_id=user.id, body=data.body.strip())
    db.add(comment)
    event(db, task, user, 'comment', {'body': comment.body})
    db.commit()
    return {'id': comment.id, 'body': comment.body, 'author': user_public(user), 'created_at': iso(comment.created_at)}


@app.post('/api/tasks/{task_id}/deadline-requests', status_code=201)
def request_deadline(task_id: int, data: DeadlineIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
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
    return {'id': item.id, 'status': item.status}


@app.post('/api/tasks/{task_id}/deadline-requests/{request_id}/decision')
def decide_deadline(task_id: int, request_id: int, data: DecisionIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    task = get_task(db, task_id, user)
    item = db.get(DeadlineRequest, request_id)
    if user.id != task.author_id or not item or item.task_id != task.id or item.status != 'pending':
        raise HTTPException(409, 'Запрос недоступен для решения')
    item.status = 'approved' if data.approve else 'rejected'
    item.decided_at = now()
    item.decided_by = user.id
    if data.approve:
        old = task.due_at
        task.due_at = item.proposed_due_at
        event(db, task, user, 'deadline_changed', {'from': iso(old), 'to': iso(task.due_at), 'reason': item.reason})
    event(db, task, user, 'deadline_decided', {'request_id': item.id, 'decision': item.status})
    notify(db, task, item.requester_id, 'deadline_decided')
    db.commit()
    return {'id': item.id, 'status': item.status}


@app.post('/api/tasks/{task_id}/files', status_code=201)
def upload_file(task_id: int, upload: UploadFile = File(...), user: User = Depends(current_user), db: Session = Depends(get_db)):
    task = get_task(db, task_id, user)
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
        item = TaskFile(task_id=task.id, uploaded_by=user.id, filename=filename, storage_key=key, mime_type=upload.content_type or 'application/octet-stream', size=size)
        db.add(item)
        event(db, task, user, 'file_added', {'filename': filename, 'size': size})
        db.commit()
        return {'id': item.id, 'filename': item.filename, 'size': item.size}
    except Exception:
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


@app.post('/api/telegram/link')
def telegram_link(user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not settings.telegram_bot_token or not settings.telegram_bot_username:
        raise HTTPException(503, 'Имя Telegram-бота не настроено')
    code = ''.join(secrets.choice(LINK_ALPHABET) for _ in range(10))
    db.execute(delete(TelegramLink).where(TelegramLink.user_id == user.id))
    link = TelegramLink(user_id=user.id, token_hash=token_hash(code), expires_at=now() + timedelta(minutes=10))
    db.add(link)
    db.commit()
    return {'id': link.id, 'code': code, 'bot_url': f'https://t.me/{settings.telegram_bot_username}', 'expires_in': 600}


@app.get('/api/telegram/link/{link_id}')
def telegram_link_status(link_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    link = db.get(TelegramLink, link_id)
    if link and link.user_id != user.id:
        raise HTTPException(404, 'Код не найден')
    if link:
        return {'status': 'pending' if link.expires_at >= now() else 'expired', 'telegram_connected': user.telegram_chat_id is not None}
    replacement = db.scalar(select(TelegramLink.id).where(TelegramLink.user_id == user.id, TelegramLink.expires_at >= now()))
    if replacement:
        return {'status': 'replaced', 'telegram_connected': user.telegram_chat_id is not None}
    return {'status': 'connected' if user.telegram_chat_id is not None else 'expired', 'telegram_connected': user.telegram_chat_id is not None}
