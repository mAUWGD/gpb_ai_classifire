from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from . import admin_service as svc
from .auth import Operator, require_roles
from .db import get_session
from .schemas import ClientCreateIn, ClientPatchIn, UserCreateIn, UserPatchIn

router = APIRouter(prefix="/v1/admin")
ADMIN = Depends(require_roles("admin"))


@router.post("/users", status_code=201)
def create_user(body: UserCreateIn, actor: Operator = ADMIN, db: Session = Depends(get_session)):
    return svc.create_user(db, actor, body.user_id, body.name, body.role)


@router.get("/users")
def list_users(
    role: str | None = Query(default=None, max_length=30),
    active: bool | None = Query(default=None),
    _actor: Operator = ADMIN,
    db: Session = Depends(get_session),
):
    return {"items": svc.list_users(db, role, active)}


@router.get("/users/{user_id}")
def get_user(user_id: str, _actor: Operator = ADMIN, db: Session = Depends(get_session)):
    return svc.get_user(db, user_id)


@router.patch("/users/{user_id}")
def patch_user(user_id: str, body: UserPatchIn, actor: Operator = ADMIN, db: Session = Depends(get_session)):
    return svc.update_user(db, actor, user_id, body.name, body.role, body.is_active)


@router.post("/users/{user_id}/rotate-token")
def rotate_token(user_id: str, actor: Operator = ADMIN, db: Session = Depends(get_session)):
    return svc.rotate_token(db, actor, user_id)


@router.get("/audit")
def audit(limit: int = Query(default=50, ge=1, le=500), _actor: Operator = ADMIN, db: Session = Depends(get_session)):
    return {"items": svc.list_audit(db, limit)}


@router.get("/clients")
def list_clients(_actor: Operator = ADMIN):
    return svc.list_clients()


@router.get("/clients/{client_id}")
def get_client(client_id: str, _actor: Operator = ADMIN):
    return svc.get_client(client_id)


@router.post("/clients", status_code=201)
def create_client(body: ClientCreateIn, actor: Operator = ADMIN, db: Session = Depends(get_session)):
    return svc.create_client(db, actor, body.model_dump())


@router.patch("/clients/{client_id}")
def patch_client(client_id: str, body: ClientPatchIn, actor: Operator = ADMIN, db: Session = Depends(get_session)):
    return svc.update_client(db, actor, client_id, body.model_dump(exclude_unset=True))


@router.delete("/clients/{client_id}")
def delete_client(client_id: str, actor: Operator = ADMIN, db: Session = Depends(get_session)):
    return svc.delete_client(db, actor, client_id)
