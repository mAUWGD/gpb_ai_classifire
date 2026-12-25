"""Client login and revocable browser sessions."""

import hashlib
import hmac
import re
import secrets
from datetime import timedelta
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import APIRouter, Depends, Request, Response, Security
from fastapi.security import APIKeyCookie
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .config import CLIENT_PASSWORD_HASH, CLIENT_SESSION_SECURE, DEMO_MODE, DEMO_TRUST_CLIENT_HEADER
from .db import engine, get_session
from .errors import ApiError
from .models import ClientAccount, ClientSession, utcnow

CLIENT_ID = "CLI-237683"
REGISTERED_PREFIX = "CLI-REG-"
SESSION_COOKIE = "support_session"
SESSION_SECONDS = 8 * 60 * 60
COOKIE_PATH = "/v1"
router = APIRouter(prefix="/v1/auth", tags=["client auth"])
session_cookie = APIKeyCookie(name=SESSION_COOKIE, scheme_name="ClientSession", auto_error=False)


class LoginIn(BaseModel):
    client_id: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=256)


class RegisterIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=12, max_length=256)

    @field_validator("name", mode="before")
    @classmethod
    def normalize_name(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        email = value.strip().lower()
        if not re.fullmatch(r"[^\s@<>]+@[^\s@<>.]+(?:\.[^\s@<>.]+)+", email):
            raise ValueError("Укажите корректный email")
        return email


def init_client_sessions() -> None:
    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(57304021)"))
        ClientAccount.__table__.create(conn, checkfirst=True)
        ClientSession.__table__.create(conn, checkfirst=True)


def _derive_password(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**17, r=8, p=1, dklen=32, maxmem=256 * 1024**2)


def _hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}:{_derive_password(password, salt).hex()}"


def _password_matches(password: str, password_hash: str) -> bool:
    try:
        salt_hex, hash_hex = password_hash.split(":")
        salt, expected = bytes.fromhex(salt_hex), bytes.fromhex(hash_hex)
    except ValueError:
        return False
    if len(salt) != 16 or len(expected) != 32:
        return False
    actual = _derive_password(password, salt)
    return hmac.compare_digest(actual, expected)


def _token_hash(token: str | None) -> str | None:
    if not token or len(token) != 43 or not token.isascii():
        return None
    return hashlib.sha256(token.encode()).hexdigest()


def session_client_id(db: Session, token: str | None) -> str | None:
    digest = _token_hash(token)
    if digest:
        session = db.get(ClientSession, digest)
        if session and session.expires_at > utcnow() and (session.client_id != CLIENT_ID or CLIENT_PASSWORD_HASH):
            return session.client_id
    return None


def demo_client_id(value: str | None) -> str | None:
    if DEMO_MODE and DEMO_TRUST_CLIENT_HEADER and value and not value.startswith(REGISTERED_PREFIX):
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


def _start_session(db: Session, request: Request, response: Response, client_id: str) -> None:
    previous = _token_hash(request.cookies.get(SESSION_COOKIE))
    now = utcnow()
    db.execute(delete(ClientSession).where(ClientSession.expires_at <= now))
    if previous:
        db.execute(delete(ClientSession).where(ClientSession.token_hash == previous))
    token = secrets.token_urlsafe(32)
    db.add(ClientSession(
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        client_id=client_id,
        expires_at=now + timedelta(seconds=SESSION_SECONDS),
    ))
    db.commit()
    response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_SECONDS, path=COOKIE_PATH,
                        secure=CLIENT_SESSION_SECURE, httponly=True, samesite="strict")
    response.headers["Cache-Control"] = "no-store"


def _profile(client_id: str, account: ClientAccount | None) -> dict:
    if account is None:
        return {"client_id": client_id}
    return {"client_id": account.client_id, "name": account.name, "email": account.email,
            "created_at": account.created_at}


@router.post("/register", status_code=201)
def register(body: RegisterIn, request: Request, response: Response, db: Session = Depends(get_session)):
    _check_origin(request)
    account = ClientAccount(client_id=REGISTERED_PREFIX + uuid4().hex, name=body.name,
                            email=body.email, password_hash=_hash_password(body.password))
    db.add(account)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        if db.scalar(select(ClientAccount.client_id).where(ClientAccount.email == body.email)):
            raise ApiError(409, "conflict", "Аккаунт с таким email уже существует")
        raise
    _start_session(db, request, response, account.client_id)
    return _profile(account.client_id, account)


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_session)):
    _check_origin(request)
    identifier = body.client_id.strip()
    if identifier == CLIENT_ID:
        if not CLIENT_PASSWORD_HASH:
            raise ApiError(503, "auth_unavailable", "Вход в демо-аккаунт ещё не настроен")
        account = None
        password_hash = CLIENT_PASSWORD_HASH
    else:
        account = db.scalar(select(ClientAccount).where(
            (ClientAccount.client_id == identifier) | (ClientAccount.email == identifier.lower())))
        password_hash = account.password_hash if account else ""
    if not _password_matches(body.password, password_hash):
        raise ApiError(401, "unauthorized", "Неверный ID клиента, email или пароль")
    client_id = account.client_id if account else CLIENT_ID
    _start_session(db, request, response, client_id)
    return _profile(client_id, account)


@router.get("/me")
def whoami(response: Response, client_id: str = Depends(get_client_id), db: Session = Depends(get_session)):
    response.headers["Cache-Control"] = "no-store"
    account = db.get(ClientAccount, client_id) if client_id.startswith(REGISTERED_PREFIX) else None
    return _profile(client_id, account)


@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_session)):
    _check_origin(request)
    digest = _token_hash(request.cookies.get(SESSION_COOKIE))
    if digest:
        db.execute(delete(ClientSession).where(ClientSession.token_hash == digest))
        db.commit()
    response.delete_cookie(SESSION_COOKIE, path=COOKIE_PATH, secure=CLIENT_SESSION_SECURE,
                           httponly=True, samesite="strict")
    response.headers["Cache-Control"] = "no-store"
    return {"status": "ok"}
