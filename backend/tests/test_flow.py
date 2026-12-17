from datetime import timedelta
from io import BytesIO
from uuid import uuid4
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import select
from app.auth import hash_password
from app.db import SessionLocal
from app.main import app
from app.models import Notification, Task, User, now
from app.telegram import TelegramAdapter, handle_private_message, handle_seen, send_pending
from app.settings import settings


def make_user(name):
    with SessionLocal() as db:
        user = User(username=f'{name}_{uuid4().hex[:8]}', full_name=name, password_hash=hash_password('test-password-123'))
        db.add(user)
        db.commit()
        return user


def signed_client(user):
    client = TestClient(app)
    response = client.post('/api/sessions', json={'username': user.username, 'password': 'test-password-123'})
    assert response.status_code == 201, response.text
    client.headers['X-CSRF-Token'] = response.json()['csrf']
    return client


def ok(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def test_full_task_flow():
    author, first, second, reviewer, outsider = [make_user(n) for n in ('Автор', 'Первый', 'Второй', 'Проверяющий', 'Посторонний')]
    a, e1, e2, r, x = [signed_client(u) for u in (author, first, second, reviewer, outsider)]
    due = (now() + timedelta(days=3)).isoformat()
    task = ok(a.post('/api/tasks', json={'title': 'Проверить систему', 'description': 'Тест', 'type': 'important', 'executor_id': first.id, 'reviewer_id': reviewer.id, 'due_at': due, 'visibility': 'private'}), 201)
    tid = task['id']
    assert task['status'] == 'new'
    assert tid in {item['id'] for item in ok(e1.get('/api/tasks?assigned_to_me=true'))}
    assert tid in {item['id'] for item in ok(r.get('/api/tasks?assigned_to_me=true'))}
    assert tid not in {item['id'] for item in ok(a.get('/api/tasks?assigned_to_me=true'))}
    assert x.get(f'/api/tasks/{tid}').status_code == 404
    assert all(t['id'] != tid for t in ok(x.get('/api/tasks')))
    assert ok(e1.get(f'/api/tasks/{tid}'))['unread']
    assert ok(e1.put(f'/api/tasks/{tid}/read-receipts/me'))['user_id'] == first.id
    assert ok(e1.get(f'/api/tasks/{tid}'))['status'] == 'read'
    assert ok(e1.patch(f'/api/tasks/{tid}', json={'status': 'in_progress'}))['status'] == 'in_progress'
    ok(e1.post(f'/api/tasks/{tid}/comments', json={'body': 'Приступил к работе'}), 201)
    ok(a.post(f'/api/tasks/{tid}/files', files={'upload': ('note.txt', b'hello', 'text/plain')}), 201)
    request = ok(e1.post(f'/api/tasks/{tid}/deadline-requests', json={'proposed_due_at': (now()+timedelta(days=5)).isoformat(), 'reason': 'Нужны дополнительные данные'}), 201)
    assert ok(a.patch(f'/api/tasks/{tid}/deadline-requests/{request["id"]}', json={'status': 'approved'}))['status'] == 'approved'
    assert ok(a.patch(f'/api/tasks/{tid}', json={'executor_id': second.id}))['status'] == 'in_progress'
    assert ok(e1.get(f'/api/tasks/{tid}'))['status'] == 'in_progress'  # бывший участник сохраняет доступ
    assert ok(e2.get(f'/api/tasks/{tid}'))['unread']
    ok(e2.put(f'/api/tasks/{tid}/read-receipts/me'))
    assert ok(e2.patch(f'/api/tasks/{tid}', json={'status': 'review'}))['status'] == 'review'
    assert ok(r.patch(f'/api/tasks/{tid}', json={'status': 'in_progress'}))['status'] == 'in_progress'
    assert ok(e2.patch(f'/api/tasks/{tid}', json={'status': 'review'}))['status'] == 'review'
    done = ok(r.patch(f'/api/tasks/{tid}', json={'status': 'done'}))
    assert done['status'] == 'done' and done['completed_at']
    reopened = ok(a.patch(f'/api/tasks/{tid}', json={'status': 'in_progress'}))
    assert reopened['status'] == 'in_progress' and reopened['completed_at'] is None
    assert ok(a.patch(f'/api/tasks/{tid}', json={'status': 'cancelled', 'cancel_reason': ''}))['status'] == 'cancelled'
    detail = ok(a.get(f'/api/tasks/{tid}'))
    assert len(detail['comments']) == 1 and len(detail['files']) == 1 and len(detail['history']) >= 10
    file_id = detail['files'][0]['id']
    assert a.get(f'/api/tasks/{tid}/files/{file_id}').status_code == 200
    export = a.get('/api/tasks.xlsx?type=important')
    assert export.status_code == 200 and export.content[:2] == b'PK'
    sheet = load_workbook(BytesIO(export.content), read_only=True).active
    exported_task = next(row for row in sheet.iter_rows(min_row=2, values_only=True) if row[0] == tid)
    assert exported_task[2:4] == ('Важный', 'Отменена')
    assert exported_task[7] == 'Закрытый доступ'
    with SessionLocal() as db:
        notifications = db.scalars(select(Notification).where(Notification.task_id == tid)).all()
        assert any(n.user_id == second.id and n.kind == 'assigned' for n in notifications)


def test_admin_creates_cyrillic_login():
    with SessionLocal() as db:
        admin = User(username=f'admin_{uuid4().hex[:8]}', full_name='Администратор', password_hash=hash_password('test-password-123'), is_admin=True)
        db.add(admin)
        db.commit()
        db.refresh(admin)
    client = signed_client(admin)
    username = f'Иван_{uuid4().hex[:8]}'
    created = ok(client.post('/api/users', json={'username': username, 'full_name': 'Иван', 'password': 'test-password-123'}), 201)
    assert created['username'] == username
    login = TestClient(app).post('/api/sessions', json={'username': username, 'password': 'test-password-123'})
    assert login.status_code == 201


def test_telegram_queue_and_read_button(monkeypatch):
    class FakeTelegram:
        def __init__(self):
            self.sent = []
            self.answers = []
            self.texts = []

        def send_assignment(self, chat_id, task, kind):
            self.sent.append((chat_id, task.id, kind))

        def answer(self, callback_id, value):
            self.answers.append((callback_id, value))

        def text(self, chat_id, value):
            self.texts.append((chat_id, value))

    author, executor = [make_user(n) for n in ('АвторТГ', 'ИсполнительТГ')]
    a = signed_client(author)
    e = signed_client(executor)
    monkeypatch.setattr(settings, 'telegram_bot_token', 'test-token')
    monkeypatch.setattr(settings, 'telegram_bot_username', 'test_bot')
    monkeypatch.setattr('app.main.telegram_bot_ready', lambda: True)
    task = ok(a.post('/api/tasks', json={'title': 'Задача для Telegram', 'type': 'urgent', 'executor_id': executor.id, 'due_at': (now()+timedelta(days=1)).isoformat()}), 201)
    tid = task['id']
    monkeypatch.setattr(settings, 'app_base_url', 'http://localhost:5173')
    real_adapter = TelegramAdapter.__new__(TelegramAdapter)
    payloads = []
    real_adapter.api = lambda method, payload: payloads.append((method, payload))
    with SessionLocal() as db:
        real_adapter.send_assignment(5_412_118_400, db.get(Task, tid), 'assigned')
    assert payloads[0][0] == 'sendMessage'
    assert payloads[0][1]['reply_markup']['inline_keyboard'] == [[{'text': 'Ознакомился', 'callback_data': f'seen:{tid}'}]]
    adapter = FakeTelegram()
    send_pending(adapter)
    assert not adapter.sent  # без подключения задача ждёт в очереди
    first = ok(e.post('/api/messenger-links'), 201)
    assert len(first['code']) == 10 and first['bot_url'] == 'https://t.me/test_bot'
    assert ok(e.get(f"/api/messenger-links/{first['id']}"))['status'] == 'pending'
    assert a.get(f"/api/messenger-links/{first['id']}").status_code == 404
    second = ok(e.post('/api/messenger-links'), 201)
    assert ok(e.get(f"/api/messenger-links/{first['id']}"))['status'] == 'replaced'
    chat_id = 5_412_118_400  # реальные Telegram ID могут превышать предел INTEGER
    handle_private_message(adapter, chat_id, '/start')
    assert 'код' in adapter.texts[-1][1].lower()
    handle_private_message(adapter, chat_id, f"/connect {first['code']}")
    assert 'неверен' in adapter.texts[-1][1].lower()
    handle_private_message(adapter, chat_id, f"/connect {second['code'].lower()}")
    assert adapter.texts[-1][0] == chat_id
    assert 'аккаунт' in adapter.texts[-1][1].lower()
    assert 'подключён' in adapter.texts[-1][1].lower()
    assert ok(e.get(f"/api/messenger-links/{second['id']}"))['status'] == 'connected'
    assert ok(e.get('/api/sessions/current'))['user']['telegram_connected']
    handle_private_message(adapter, 987654321, f"/connect {second['code']}")
    assert 'неверен' in adapter.texts[-1][1].lower()
    send_pending(adapter)
    assert (chat_id, tid, 'assigned') in adapter.sent
    handle_seen(adapter, {'id':'callback-1', 'from':{'id':chat_id}, 'data':f'seen:{tid}'})
    with SessionLocal() as db:
        assert db.get(Task, tid).status == 'read'
    assert adapter.answers[-1][0] == 'callback-1'
