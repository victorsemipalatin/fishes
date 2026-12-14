"""Create the application's schema and first administrator in a Docker volume."""

import os
import secrets
from pathlib import Path

from sqlalchemy import select, text

from app.auth import hash_password
from app.db import Base, SessionLocal, engine
from app.models import User
from app.settings import settings


def write_initial_credentials(path: Path, password: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f'.{path.name}.{secrets.token_hex(8)}.tmp')
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, 'w', encoding='utf-8') as output:
            output.write(f'Логин: admin\nПароль: {password}\n')
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def main() -> None:
    with engine.begin() as connection:
        connection.execute(text('CREATE SCHEMA IF NOT EXISTS app'))
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(text('ALTER TABLE app.users ADD COLUMN IF NOT EXISTS deleted_at timestamptz'))
        chat_id_type = connection.scalar(text("""
            SELECT data_type FROM information_schema.columns
            WHERE table_schema = 'app' AND table_name = 'users'
              AND column_name = 'telegram_chat_id'
        """))
        if chat_id_type == 'integer':
            connection.execute(text('ALTER TABLE app.users ALTER COLUMN telegram_chat_id TYPE bigint'))
            print('Поле Telegram ID расширено до bigint.')
        elif chat_id_type != 'bigint':
            raise RuntimeError(f'Неожиданный тип app.users.telegram_chat_id: {chat_id_type}')

    with SessionLocal() as db:
        if db.scalar(select(User.id).where(User.is_admin.is_(True))):
            print('Схема и таблицы готовы; администратор уже существует.')
            return
        if db.scalar(select(User.id).where(User.username == 'admin')):
            raise RuntimeError('Логин admin занят неадминистративной учётной записью.')

        password = secrets.token_urlsafe(18)
        path = Path(settings.data_dir) / 'initial-admin-password.txt'
        write_initial_credentials(path, password)
        try:
            db.add(User(username='admin', full_name='Администратор',
                        password_hash=hash_password(password), is_admin=True))
            db.commit()
        except Exception:
            db.rollback()
            path.unlink(missing_ok=True)
            raise
        print('Первый администратор создан. Данные для входа: /app/data/initial-admin-password.txt')


if __name__ == '__main__':
    main()
