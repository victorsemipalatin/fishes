"""Отдельный процесс доставки. Остальной код знает лишь об очереди Notification.

Для другого мессенджера достаточно реализовать MessengerAdapter и обработчик
привязки/подтверждения, не меняя модель поручений и API.
"""
import logging
import re
import time
from datetime import timedelta
from typing import Protocol
from urllib.parse import urlsplit
import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session
from .auth import token_hash
from .core import event, participant
from .db import SessionLocal
from .models import MessengerLink, Notification, Task, User, now
from .settings import settings


log = logging.getLogger(__name__)
LINK_CODE = re.compile(r'^[2-9A-HJ-NP-Z]{10}$')
LINK_HELP = 'Для подключения откройте профиль на сайте, получите код и отправьте сюда команду /connect КОД.'


def safe_error(exc: Exception) -> str:
    message = str(exc)
    if settings.telegram_bot_token:
        message = message.replace(settings.telegram_bot_token, '[redacted]')
    return message[:500]


class MessengerAdapter(Protocol):
    def send_assignment(self, chat_id: int, task: Task, kind: str) -> None: ...


class TelegramAdapter:
    def __init__(self, token: str, timeout: float = 35):
        self.client = httpx.Client(base_url=f'https://api.telegram.org/bot{token}/', timeout=timeout)

    def api(self, method: str, payload: dict):
        response = self.client.post(method, json=payload)
        try:
            body = response.json()
        except ValueError:
            response.raise_for_status()
            raise RuntimeError('Telegram API вернул ответ без JSON')
        if not body.get('ok'):
            raise RuntimeError(f"Telegram {method}: {body.get('description', 'ошибка без описания')}")
        response.raise_for_status()
        return body['result']

    def send_assignment(self, chat_id: int, task: Task, kind: str) -> None:
        labels = {
            'assigned': 'Вам назначено поручение',
            'reviewer_assigned': 'Вы назначены проверяющим',
            'review_requested': 'Поручение ожидает проверки',
            'returned': 'Поручение возвращено на доработку',
            'reopened': 'Поручение возобновлено',
            'deadline_requested': 'Поступил запрос на перенос срока',
            'deadline_decided': 'Автор рассмотрел запрос на перенос срока',
        }
        url = f'{settings.app_base_url.rstrip("/")}/tasks/{task.id}'
        buttons = [[{'text': 'Ознакомился', 'callback_data': f'seen:{task.id}'}]]
        if urlsplit(url).hostname not in {None, 'localhost', '127.0.0.1', '::1'}:
            buttons.append([{'text': 'Открыть поручение', 'url': url}])
        self.api('sendMessage', {
            'chat_id': chat_id,
            'text': f'{labels.get(kind, "Изменение поручения")} №{task.id}: {task.title}\nПлановый срок: {task.due_at:%d.%m.%Y %H:%M %Z}',
            'reply_markup': {'inline_keyboard': buttons},
        })

    def answer(self, callback_id: str, text: str):
        self.api('answerCallbackQuery', {'callback_query_id': callback_id, 'text': text})

    def text(self, chat_id: int, value: str):
        self.api('sendMessage', {'chat_id': chat_id, 'text': value})

    def updates(self, offset: int):
        return self.api('getUpdates', {'offset': offset, 'timeout': 20, 'allowed_updates': ['message', 'callback_query']})


def send_pending(adapter: MessengerAdapter):
    with SessionLocal() as db:
        rows = db.scalars(select(Notification).where(Notification.status == 'pending', Notification.next_attempt_at <= now()).order_by(Notification.id).limit(50)).all()
        for item in rows:
            user = db.get(User, item.user_id)
            task = db.get(Task, item.task_id)
            if not user or not task or user.messenger_provider != 'telegram' or not user.messenger_user_id:
                continue
            try:
                adapter.send_assignment(int(user.messenger_user_id), task, item.kind)
                item.status = 'sent'
                item.sent_at = now()
                item.last_error = None
            except Exception as exc:
                item.attempts += 1
                item.last_error = safe_error(exc)
                item.next_attempt_at = now() + timedelta(seconds=min(300, 2 ** min(item.attempts, 8)))
                log.error('Ошибка доставки уведомления %s: %s', item.id, item.last_error)
            db.commit()


def handle_connect(adapter: TelegramAdapter, chat_id: int, code: str):
    code = code.strip().upper()
    if not LINK_CODE.fullmatch(code):
        adapter.text(chat_id, 'Неверный формат кода. ' + LINK_HELP)
        return
    with SessionLocal() as db:
        link = db.scalar(select(MessengerLink).where(MessengerLink.provider == 'telegram', MessengerLink.token_hash == token_hash(code)))
        if not link or link.expires_at < now():
            adapter.text(chat_id, 'Код неверен или срок его действия истёк. Создайте новый в профиле на сайте.')
            return
        user = db.get(User, link.user_id)
        if not user or not user.is_active:
            adapter.text(chat_id, 'Учётная запись недоступна.')
            return
        other = db.scalar(select(User).where(User.messenger_provider == 'telegram', User.messenger_user_id == str(chat_id)))
        if other and other.id != user.id:
            other.messenger_provider = None
            other.messenger_user_id = None
            db.flush()
        user.messenger_provider = 'telegram'
        user.messenger_user_id = str(chat_id)
        db.delete(link)
        db.commit()
        adapter.text(chat_id, f'Аккаунт {user.full_name} подключён. Уведомления о поручениях будут приходить сюда.')


def handle_private_message(adapter: TelegramAdapter, chat_id: int, value: str):
    value = value.strip()
    if value.startswith('/connect'):
        parts = value.split(maxsplit=1)
        if len(parts) == 2:
            handle_connect(adapter, chat_id, parts[1])
        else:
            adapter.text(chat_id, LINK_HELP)
    elif LINK_CODE.fullmatch(value.upper()):
        handle_connect(adapter, chat_id, value)
    elif value.startswith('/start') or value.startswith('/help'):
        adapter.text(chat_id, LINK_HELP)
    elif value:
        adapter.text(chat_id, 'Не удалось распознать код. ' + LINK_HELP)


def handle_seen(adapter: TelegramAdapter, callback: dict):
    chat_id = callback['from']['id']
    task_id = int(callback.get('data', '').split(':', 1)[1])
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.messenger_provider == 'telegram', User.messenger_user_id == str(chat_id)))
        task = db.get(Task, task_id)
        if not user or not task or user.id not in {task.executor_id, task.reviewer_id}:
            adapter.answer(callback['id'], 'Поручение недоступно')
            return
        p = participant(db, task, user.id)
        p.last_seen_at = now()
        if user.id == task.executor_id and task.status == 'new':
            task.status = 'read'
            event(db, task, user, 'status', {'from': 'new', 'to': 'read'})
        db.commit()
        adapter.answer(callback['id'], 'Отмечено как прочитанное')


def main():
    if not settings.telegram_bot_token:
        raise SystemExit('TELEGRAM_BOT_TOKEN не задан в .env')
    logging.basicConfig(level=logging.INFO)
    # httpx logs the full Bot API URL, which contains the secret token.
    logging.getLogger('httpx').setLevel(logging.WARNING)
    logging.getLogger('httpcore').setLevel(logging.WARNING)
    adapter = TelegramAdapter(settings.telegram_bot_token)
    offset = 0
    while True:
        try:
            send_pending(adapter)
        except Exception as exc:
            log.error('Ошибка очереди Telegram: %s', safe_error(exc))
        try:
            for update in adapter.updates(offset):
                message = update.get('message')
                callback = update.get('callback_query')
                try:
                    if message and message.get('chat', {}).get('type') == 'private':
                        handle_private_message(adapter, message['chat']['id'], message.get('text', ''))
                    if callback and callback.get('data', '').startswith('seen:'):
                        handle_seen(adapter, callback)
                except Exception as exc:
                    log.error('Ошибка обработки Telegram update %s: %s', update['update_id'], safe_error(exc))
                    try:
                        if message and message.get('chat', {}).get('type') == 'private':
                            adapter.text(message['chat']['id'], 'Не удалось обработать сообщение. Повторите команду через несколько минут.')
                        elif callback:
                            adapter.answer(callback['id'], 'Не удалось обработать запрос. Повторите позже.')
                    except Exception as reply_exc:
                        log.error('Не удалось ответить в Telegram: %s', safe_error(reply_exc))
                offset = update['update_id'] + 1
        except Exception as exc:
            log.error('Ошибка Telegram worker: %s; повтор через 5 секунд', safe_error(exc))
            time.sleep(5)


if __name__ == '__main__':
    main()
