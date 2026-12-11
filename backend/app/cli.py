import argparse
import getpass
from sqlalchemy import text, select
from .auth import hash_password
from .db import Base, SessionLocal, engine
from .models import User


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=['init-db', 'create-admin'])
    parser.add_argument('--username')
    parser.add_argument('--name')
    args = parser.parse_args()
    if args.command == 'init-db':
        with engine.begin() as connection:
            connection.execute(text('CREATE SCHEMA IF NOT EXISTS app'))
        Base.metadata.create_all(engine)
        print('Схема и таблицы созданы')
    else:
        username = args.username or input('Логин администратора: ').strip()
        name = args.name or input('Имя администратора: ').strip()
        password = getpass.getpass('Пароль (от 10 символов): ')
        with SessionLocal() as db:
            if db.scalar(select(User).where(User.username == username)):
                raise SystemExit('Такой логин уже существует')
            db.add(User(username=username, full_name=name, password_hash=hash_password(password), is_admin=True))
            db.commit()
        print('Администратор создан')


if __name__ == '__main__':
    main()

