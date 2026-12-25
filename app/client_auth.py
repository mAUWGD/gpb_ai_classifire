"""Client login and revocable browser sessions."""

import hashlib
import hmac
import secrets
from datetime import timedelta
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Request, Response, Security
from fastapi.security import APIKeyCookie
from pydantic import BaseModel, Field
from sqlalchemy import delete, text
from sqlalchemy.orm import Session

from .config import CLIENT_PASSWORD_HASH, CLIENT_SESSION_SECURE, DEMO_MODE, DEMO_TRUST_CLIENT_HEADER
from .db import engine, get_session
from .errors import ApiError
from .models import ClientSession, utcnow

CLIENT_ID = "CLI-237683"
SESSION_COOKIE = "support_session"
SESSION_SECONDS = 8 * 60 * 60
COOKIE_PATH = "/v1"
router = APIRouter(prefix="/v1/auth", tags=["client auth"])
session_cookie = APIKeyCookie(name=SESSION_COOKIE, scheme_name="ClientSession", auto_error=False)


class LoginIn(BaseModel):
    client_id: str = Field(min_length=1, max_length=32)
    password: str = Field(min_length=1, max_length=256)


def init_client_sessions() -> None:
    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(57304021)"))
        ClientSession.__table__.create(conn, checkfirst=True)


def _password_matches(password: str) -> bool:
    try:
        salt_hex, hash_hex = CLIENT_PASSWORD_HASH.split(":")
        salt, expected = bytes.fromhex(salt_hex), bytes.fromhex(hash_hex)
    except ValueError:
        return False
    if len(salt) != 16 or len(expected) != 32:
        return False
    actual = hashlib.scrypt(password.encode(), salt=salt, n=2**17, r=8, p=1, dklen=32, maxmem=256 * 1024**2)
    return hmac.compare_digest(actual, expected)


def _token_hash(token: str | None) -> str | None:
    if not token or len(token) != 43 or not token.isascii():
        return None
    return hashlib.sha256(token.encode()).hexdigest()


def session_client_id(db: Session, token: str | None) -> str | None:
    digest = _token_hash(token)
    if digest and CLIENT_PASSWORD_HASH:
        session = db.get(ClientSession, digest)
        if session and session.expires_at > utcnow():
            return session.client_id
    return None


def demo_client_id(value: str | None) -> str | None:
    if DEMO_MODE and DEMO_TRUST_CLIENT_HEADER:
        return value
    return None


def get_client_id(
    request: Request,
    token: str | None = Security(session_cookie),
    db: Session = Depends(get_session),
) -> str:
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        _check_origin(request)
    client_id = session_client_id(db, token) if token else demo_client_id(request.headers.get("x-client-id"))
    if not client_id:
        raise ApiError(401, "unauthorized", "Войдите в личный кабинет")
    return client_id


def same_origin(origin: str | None, host: str | None) -> bool:
    if not origin:
        return True
    try:
        parsed = urlsplit(origin)
    except ValueError:
        return False
    return parsed.scheme in ("http", "https") and parsed.netloc == host


def _check_origin(request: Request) -> None:
    if not same_origin(request.headers.get("origin"), request.headers.get("host")):
        raise ApiError(403, "forbidden", "Запрос с другого сайта")


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_session)):
    _check_origin(request)
    if not CLIENT_PASSWORD_HASH:
        raise ApiError(503, "auth_unavailable", "Вход ещё не настроен")
    if not _password_matches(body.password) or body.client_id != CLIENT_ID:
        raise ApiError(401, "unauthorized", "Неверный ID клиента или пароль")

    previous = _token_hash(request.cookies.get(SESSION_COOKIE))
    now = utcnow()
    db.execute(delete(ClientSession).where(ClientSession.expires_at <= now))
    if previous:
        db.execute(delete(ClientSession).where(ClientSession.token_hash == previous))
    token = secrets.token_urlsafe(32)
    db.add(ClientSession(
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        client_id=CLIENT_ID,
        expires_at=now + timedelta(seconds=SESSION_SECONDS),
    ))
    db.commit()
    response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_SECONDS, path=COOKIE_PATH,
                        secure=CLIENT_SESSION_SECURE, httponly=True, samesite="strict")
    response.headers["Cache-Control"] = "no-store"
    return {"client_id": CLIENT_ID}


@router.get("/me")
def whoami(response: Response, client_id: str = Depends(get_client_id)):
    response.headers["Cache-Control"] = "no-store"
    return {"client_id": client_id}


@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_session)):
    _check_origin(request)
    digest = _token_hash(request.cookies.get(SESSION_COOKIE))
    if digest and CLIENT_PASSWORD_HASH:
        db.execute(delete(ClientSession).where(ClientSession.token_hash == digest))
        db.commit()
    response.delete_cookie(SESSION_COOKIE, path=COOKIE_PATH, secure=CLIENT_SESSION_SECURE,
                           httponly=True, samesite="strict")
    response.headers["Cache-Control"] = "no-store"
    return {"status": "ok"}
