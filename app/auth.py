"""Авторизация. Порядок проверки токена:
1) бутстрап-токен админа из конфигурации (только чтобы создать первого админа),
2) таблица users (хеш токена, активный пользователь),
3) статичные dev-токены из конфигурации (в проде задать OPERATOR_TOKENS='{}')."""

import hashlib
import hmac
import json
from dataclasses import dataclass

from fastapi import Depends, Header
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import ADMIN_BOOTSTRAP_TOKEN, OPERATOR_TOKENS
from .db import get_session
from .errors import ApiError
from .models import User


@dataclass(frozen=True)
class Operator:
    name: str
    role: str
    user_id: str


_STATIC_TOKENS: dict[str, dict] = json.loads(OPERATOR_TOKENS)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def current_operator(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_session),
) -> Operator:
    if not authorization or not authorization.startswith("Bearer "):
        raise ApiError(401, "unauthorized", "Нужен заголовок Authorization: Bearer <token>")
    token = authorization[len("Bearer "):].strip()

    if ADMIN_BOOTSTRAP_TOKEN and hmac.compare_digest(token, ADMIN_BOOTSTRAP_TOKEN):
        return Operator(name="bootstrap", role="admin", user_id="bootstrap")

    user = db.scalar(select(User).where(User.token_hash == hash_token(token), User.is_active.is_(True)))
    if user is not None:
        return Operator(name=user.name, role=user.role, user_id=user.user_id)

    static = _STATIC_TOKENS.get(token)
    if static is not None:
        return Operator(name=static["name"], role=static["role"], user_id=f"static:{static['name']}")

    raise ApiError(401, "unauthorized", "Неизвестный или отключённый токен")


def require_roles(*roles: str):
    def dependency(op: Operator = Depends(current_operator)) -> Operator:
        if op.role not in roles:
            raise ApiError(403, "forbidden", "Недостаточно прав для этого действия")
        return op

    return dependency
