import base64
import hashlib
import hmac
import secrets
from datetime import timedelta
from fastapi import Cookie, Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session
from .db import get_db
from .models import AuthSession, User, now


def hash_password(password: str) -> str:
    if len(password) < 10:
        raise ValueError('Пароль должен содержать не менее 10 символов')
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return 'scrypt$' + base64.b64encode(salt).decode() + '$' + base64.b64encode(digest).decode()


def verify_password(password: str, stored: str) -> bool:
    try:
        _, salt, expected = stored.split('$')
        actual = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=2**14, r=8, p=1)
        return hmac.compare_digest(actual, base64.b64decode(expected))
    except (ValueError, TypeError):
        return False


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def make_session(db: Session, user: User) -> tuple[str, str]:
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(32)
    db.add(AuthSession(user_id=user.id, token_hash=token_hash(token), csrf_token=csrf, expires_at=now() + timedelta(days=14)))
    db.commit()
    return token, csrf


def current_user(
    request: Request,
    db: Session = Depends(get_db),
    session_cookie: str | None = Cookie(default=None, alias='fishes_session'),
    csrf: str | None = Header(default=None, alias='X-CSRF-Token'),
) -> User:
    if not session_cookie:
        raise HTTPException(401, 'Требуется вход')
    session = db.scalar(select(AuthSession).where(AuthSession.token_hash == token_hash(session_cookie)))
    if not session or session.expires_at < now():
        raise HTTPException(401, 'Сеанс истёк')
    user = db.get(User, session.user_id)
    if not user or not user.is_active or user.deleted_at:
        raise HTTPException(401, 'Пользователь недоступен')
    if request.method not in {'GET', 'HEAD', 'OPTIONS'} and not hmac.compare_digest(csrf or '', session.csrf_token):
        raise HTTPException(403, 'Недействительный CSRF-токен')
    request.state.csrf = session.csrf_token
    request.state.auth_session = session
    return user


def admin_user(user: User = Depends(current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(403, 'Требуются права администратора')
    return user
