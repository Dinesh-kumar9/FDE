"""Accounts, guest access and login sessions."""
import hashlib
import hmac
import secrets
from datetime import timedelta

from fastapi import Cookie, Depends, HTTPException, Response
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .config import settings
from .db import LoginSession, SessionLocal, User, now

COOKIE = "session"
SESSION_DAYS = 30


def get_db():
    with SessionLocal() as db:
        yield db


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}${_scrypt(password, salt).hex()}"


def check_password(password: str, stored: str | None) -> bool:
    # Hash even when there is no account, so timing does not reveal who exists.
    salt_hex, _, digest_hex = (stored or "00$00").partition("$")
    digest = _scrypt(password, bytes.fromhex(salt_hex))
    return hmac.compare_digest(digest.hex(), digest_hex)


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def start_session(db: Session, response: Response, user: User) -> None:
    token = secrets.token_urlsafe(32)
    db.execute(delete(LoginSession).where(LoginSession.expires_at < now()))
    db.add(LoginSession(token_hash=_digest(token), user_id=user.id, expires_at=now() + timedelta(days=SESSION_DAYS)))
    db.commit()
    response.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True, samesite="lax",
                        secure=settings.secure_cookies)


def end_session(db: Session, response: Response, token: str | None) -> None:
    if token:
        db.execute(delete(LoginSession).where(LoginSession.token_hash == _digest(token)))
        db.commit()
    response.delete_cookie(COOKIE)


def optional_user(session: str | None = Cookie(default=None), db: Session = Depends(get_db)) -> User | None:
    if not session:
        return None
    return db.scalar(select(User).join(LoginSession, LoginSession.user_id == User.id)
                     .where(LoginSession.token_hash == _digest(session), LoginSession.expires_at > now()))


def current_user(user: User | None = Depends(optional_user)) -> User:
    if user is None:
        raise HTTPException(401, "Please sign in.")
    return user


def admin_user(user: User = Depends(current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(403, "This page is for the Alumnx team.")
    return user


def ensure_admin() -> None:
    """Create or update the dashboard account from the environment."""
    if not settings.admin_password:
        return
    with SessionLocal() as db:
        admin = db.scalar(select(User).where(User.username == settings.admin_username))
        if admin is None:
            db.add(User(username=settings.admin_username, role="admin",
                        password_hash=hash_password(settings.admin_password)))
        elif admin.role == "admin" and not check_password(settings.admin_password, admin.password_hash):
            admin.password_hash = hash_password(settings.admin_password)
        db.commit()
