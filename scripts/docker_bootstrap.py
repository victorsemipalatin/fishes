"""Create the application's schema and first administrator in a Docker volume."""

import os
import secrets
from pathlib import Path

from sqlalchemy import CheckConstraint, select, text
from sqlalchemy.schema import AddConstraint, CreateIndex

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


def migrate_messenger_schema(connection) -> None:
    """Preserve Telegram/MAX links while replacing provider-specific storage."""
    connection.execute(text('ALTER TABLE app.users ADD COLUMN IF NOT EXISTS messenger_provider varchar(32)'))
    connection.execute(text('ALTER TABLE app.users ADD COLUMN IF NOT EXISTS messenger_user_id varchar(128)'))
    id_type = connection.scalar(text("""
        SELECT data_type FROM information_schema.columns
        WHERE table_schema = 'app' AND table_name = 'users' AND column_name = 'messenger_user_id'
    """))
    if id_type in ('integer', 'bigint'):
        connection.execute(text('''
            ALTER TABLE app.users ALTER COLUMN messenger_user_id TYPE varchar(128)
            USING messenger_user_id::varchar(128)
        '''))
    elif id_type != 'character varying':
        raise RuntimeError(f'Неожиданный тип app.users.messenger_user_id: {id_type}')
    connection.execute(text("""
        UPDATE app.users SET messenger_provider = 'max'
        WHERE messenger_user_id IS NOT NULL AND messenger_provider IS NULL
    """))

    telegram_column = connection.scalar(text("""
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'app' AND table_name = 'users' AND column_name = 'telegram_chat_id'
    """))
    if telegram_column:
        conflicting = connection.scalar(text("""
            SELECT count(*) FROM app.users
            WHERE telegram_chat_id IS NOT NULL AND messenger_user_id IS NOT NULL
              AND (messenger_provider <> 'telegram' OR messenger_user_id <> telegram_chat_id::varchar)
        """))
        if conflicting:
            raise RuntimeError('Есть пользователи с двумя разными привязками; автоматический перенос остановлен.')
        duplicate = connection.scalar(text("""
            SELECT count(*) FROM app.users t JOIN app.users u
              ON u.messenger_provider = 'telegram'
             AND u.messenger_user_id = t.telegram_chat_id::varchar
             AND u.id <> t.id
            WHERE t.telegram_chat_id IS NOT NULL
        """))
        if duplicate:
            raise RuntimeError('Telegram ID уже привязан к другому пользователю; автоматический перенос остановлен.')
        connection.execute(text("""
            UPDATE app.users SET messenger_provider = 'telegram',
                messenger_user_id = telegram_chat_id::varchar
            WHERE telegram_chat_id IS NOT NULL
        """))
        connection.execute(text('ALTER TABLE app.users DROP COLUMN telegram_chat_id'))

    connection.execute(text('''
        CREATE UNIQUE INDEX IF NOT EXISTS uq_users_messenger_identity
        ON app.users (messenger_provider, messenger_user_id)
    '''))
    connection.execute(text('ALTER TABLE app.users DROP CONSTRAINT IF EXISTS users_messenger_user_id_key'))
    connection.execute(text('DROP INDEX IF EXISTS app.ix_users_messenger_user_id'))

    connection.execute(text("""
        ALTER TABLE app.messenger_links
        ADD COLUMN IF NOT EXISTS provider varchar(32) NOT NULL DEFAULT 'max'
    """))
    if connection.scalar(text("SELECT to_regclass('app.telegram_links') IS NOT NULL")):
        conflicting_links = connection.scalar(text("""
            SELECT count(*) FROM app.telegram_links t JOIN app.messenger_links m
              ON m.user_id = t.user_id AND m.provider = 'telegram'
             AND m.token_hash <> t.token_hash
        """))
        if conflicting_links:
            raise RuntimeError('Для пользователя найдены разные Telegram-коды; автоматический перенос остановлен.')
        connection.execute(text("""
            INSERT INTO app.messenger_links (user_id, provider, token_hash, expires_at)
            SELECT user_id, 'telegram', token_hash, expires_at FROM app.telegram_links WHERE true
            ON CONFLICT (token_hash) DO NOTHING
        """))
        missing = connection.scalar(text("""
            SELECT count(*) FROM app.telegram_links t
            LEFT JOIN app.messenger_links m ON m.user_id = t.user_id
                AND m.provider = 'telegram' AND m.token_hash = t.token_hash
            WHERE m.id IS NULL
        """))
        if missing:
            raise RuntimeError('Не все коды Telegram перенесены; миграция остановлена.')
        connection.execute(text('DROP TABLE app.telegram_links'))
    connection.execute(text('''
        CREATE UNIQUE INDEX IF NOT EXISTS uq_messenger_links_user_provider
        ON app.messenger_links (user_id, provider)
    '''))


def remove_redundant_decider(connection) -> None:
    if not connection.scalar(text("""
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'app' AND table_name = 'deadline_requests' AND column_name = 'decided_by'
    """)):
        return
    conflicting = connection.scalar(text("""
        SELECT count(*) FROM app.deadline_requests d
        JOIN app.tasks t ON t.id = d.task_id
        WHERE d.decided_by IS NOT NULL AND d.decided_by <> t.author_id
    """))
    if conflicting:
        raise RuntimeError('Найдены решения о переносе срока не от автора поручения; столбец decided_by сохранён.')
    connection.execute(text('ALTER TABLE app.deadline_requests DROP COLUMN decided_by'))


def main() -> None:
    with engine.begin() as connection:
        connection.execute(text('CREATE SCHEMA IF NOT EXISTS app'))
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        migrate_messenger_schema(connection)
        remove_redundant_decider(connection)
        # create_all не меняет существующие таблицы: применяем новые ограничения и индексы отдельно.
        for table in Base.metadata.sorted_tables:
            for constraint in table.constraints:
                if not isinstance(constraint, CheckConstraint):
                    continue
                exists = connection.scalar(text('''
                    SELECT 1 FROM pg_constraint
                    WHERE conrelid = to_regclass(:table_name) AND conname = :constraint_name
                '''), {'table_name': table.fullname, 'constraint_name': constraint.name})
                if not exists:
                    connection.execute(AddConstraint(constraint))
            for index in table.indexes:
                connection.execute(CreateIndex(index, if_not_exists=True))
        connection.execute(text('ALTER TABLE app.users ADD COLUMN IF NOT EXISTS deleted_at timestamptz'))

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
