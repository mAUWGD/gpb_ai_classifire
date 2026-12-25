"""Администрирование: пользователи системы и (в демо) клиенты через админ-интерфейс заглушки CRM.
Каждое действие пишется в admin_audit. Токены в аудит не попадают."""

import hashlib
import re
import secrets
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .auth import Operator, hash_token
from .config import CRM_ADMIN_ENABLED, CRM_ADMIN_TOKEN, CRM_ADMIN_URL, DEMO_MODE
from .errors import ApiError
from .models import AdminAudit, User, new_id

USER_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{3,40}$")


def _new_token() -> str:
    return "tok_" + secrets.token_urlsafe(32)


def _audit(db: Session, actor: Operator, action: str, target_type: str, target_id: str, payload: dict) -> None:
    db.add(AdminAudit(actor=actor.user_id, action=action, target_type=target_type, target_id=target_id, payload=payload))


def user_view(u: User) -> dict[str, Any]:
    return {
        "user_id": u.user_id, "name": u.name, "role": u.role, "is_active": u.is_active,
        "created_by": u.created_by,
        "created_at": u.created_at.isoformat() if u.created_at else None,
        "updated_at": u.updated_at.isoformat() if u.updated_at else None,
    }


def _user_or_404(db: Session, user_id: str) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise ApiError(404, "not_found", "Пользователь не найден")
    return user


def create_user(db: Session, actor: Operator, user_id: str | None, name: str, role: str) -> dict:
    uid = user_id or new_id("usr")
    if not USER_ID_RE.match(uid):
        raise ApiError(400, "validation_error", "user_id: 3–40 символов, буквы, цифры, _ . -", {"field": "user_id"})
    if db.get(User, uid) is not None:
        raise ApiError(409, "conflict", "Пользователь с таким user_id уже есть", {"reason": "user_exists"})
    token = _new_token()
    user = User(user_id=uid, name=name.strip(), role=role, token_hash=hash_token(token),
                is_active=True, created_by=actor.user_id)
    db.add(user)
    _audit(db, actor, "user.create", "user", uid, {"role": role, "name": user.name})
    db.commit()
    db.refresh(user)
    return {**user_view(user), "token": token}  # токен показывается один раз


def list_users(db: Session, role: str | None, active: bool | None) -> list[dict]:
    query = select(User).order_by(User.created_at)
    if role:
        query = query.where(User.role == role)
    if active is not None:
        query = query.where(User.is_active.is_(active))
    return [user_view(u) for u in db.scalars(query).all()]


def get_user(db: Session, user_id: str) -> dict:
    return user_view(_user_or_404(db, user_id))


def update_user(db: Session, actor: Operator, user_id: str, name: str | None, role: str | None,
                is_active: bool | None) -> dict:
    user = _user_or_404(db, user_id)
    changes: dict[str, list] = {}
    if name is not None and name.strip() != user.name:
        changes["name"] = [user.name, name.strip()]
    if role is not None and role != user.role:
        changes["role"] = [user.role, role]
    if is_active is not None and is_active != user.is_active:
        changes["is_active"] = [user.is_active, is_active]
    if not changes:
        return user_view(user)

    if actor.user_id == user_id and ("role" in changes or "is_active" in changes):
        raise ApiError(400, "validation_error", "Нельзя менять собственную роль или блокировать себя")

    loses_admin = user.role == "admin" and user.is_active and (
        "role" in changes or changes.get("is_active", [None, True])[1] is False)
    if loses_admin:
        other_admins = db.scalar(select(func.count()).select_from(User).where(
            User.role == "admin", User.is_active.is_(True), User.user_id != user_id))
        if other_admins == 0:
            raise ApiError(409, "conflict", "Нельзя лишить доступа последнего активного админа",
                           {"reason": "last_admin"})

    if "name" in changes:
        user.name = changes["name"][1]
    if "role" in changes:
        user.role = changes["role"][1]
    if "is_active" in changes:
        user.is_active = changes["is_active"][1]
    _audit(db, actor, "user.update", "user", user_id, {"changes": changes})
    db.commit()
    db.refresh(user)
    return user_view(user)


def rotate_token(db: Session, actor: Operator, user_id: str) -> dict:
    user = _user_or_404(db, user_id)
    token = _new_token()
    user.token_hash = hash_token(token)
    _audit(db, actor, "user.rotate_token", "user", user_id, {})
    db.commit()
    return {"user_id": user_id, "token": token}


def list_audit(db: Session, limit: int) -> list[dict]:
    rows = db.scalars(select(AdminAudit).order_by(AdminAudit.id.desc()).limit(limit)).all()
    return [{"id": a.id, "actor": a.actor, "action": a.action, "target_type": a.target_type,
             "target_id": a.target_id, "payload": a.payload, "created_at": a.created_at.isoformat()} for a in rows]


# ---------- клиенты: через админ-интерфейс заглушки CRM (только демо) ----------

def _crm(method: str, path: str, json_body: dict | None = None) -> Any:
    if not DEMO_MODE or not CRM_ADMIN_ENABLED:
        raise ApiError(404, "not_found", "Администрирование клиентов отключено")
    try:
        resp = httpx.request(method, f"{CRM_ADMIN_URL}/crm/v1/admin{path}", json=json_body,
                             headers={"X-Admin-Token": CRM_ADMIN_TOKEN}, timeout=3.0)
    except httpx.TransportError as exc:
        raise ApiError(503, "crm_unavailable", "CRM недоступна") from exc
    if resp.status_code in (200, 201):
        return resp.json()
    detail = resp.json().get("detail") if resp.headers.get("content-type", "").startswith("application/json") else None
    if resp.status_code == 404:
        raise ApiError(404, "not_found", "Клиент не найден")
    if resp.status_code == 409:
        raise ApiError(409, "conflict", "Клиент с таким client_id уже есть", {"reason": "client_exists"})
    if resp.status_code in (400, 422):
        raise ApiError(400, "validation_error", str(detail)[:300] if detail else "Ошибка валидации")
    raise ApiError(503, "crm_unavailable", "CRM вернула ошибку")


def list_clients() -> Any:
    return _crm("GET", "/clients")


def get_client(client_id: str) -> Any:
    return _crm("GET", f"/clients/{client_id}")


def create_client(db: Session, actor: Operator, body: dict) -> Any:
    created = _crm("POST", "/clients", body)
    _audit(db, actor, "client.create", "client", body["client_id"], {"segment": body["client_segment"]})
    db.commit()
    return created


def update_client(db: Session, actor: Operator, client_id: str, body: dict) -> Any:
    updated = _crm("PATCH", f"/clients/{client_id}", body)
    _audit(db, actor, "client.update", "client", client_id, {"fields": sorted(body)})
    db.commit()
    return updated


def delete_client(db: Session, actor: Operator, client_id: str) -> Any:
    deleted = _crm("DELETE", f"/clients/{client_id}")
    _audit(db, actor, "client.delete", "client", client_id, {})
    db.commit()
    return deleted
