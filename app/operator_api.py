from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from . import operator_service as svc
from .api import get_idem_key
from .auth import Operator, require_roles
from .db import get_session
from .schemas import ActionIn, ReplyIn, StatusIn

router = APIRouter(prefix="/v1")
OPERATOR = ("operator_l2", "operator_l2_lead")
LEAD = ("operator_l2_lead",)
TRACE_READERS = ("demo", "operator_l2_lead")


@router.get("/tickets")
def list_tickets(
    queue: str = Query(default="l2", max_length=20),
    status: str | None = Query(default=None, max_length=30),
    priority: str | None = Query(default=None, max_length=20),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    view: Literal["active", "overdue", "resolved", "all"] = "all",
    sort: Literal["priority_desc", "priority_asc", "date_desc", "date_asc"] = "priority_desc",
    _op: Operator = Depends(require_roles(*OPERATOR)),
    db: Session = Depends(get_session),
):
    return svc.list_tickets(db, queue, status, priority, limit, offset, view=view, sort=sort)


@router.get("/tickets/{ticket_id}")
def get_ticket(ticket_id: str, message_limit: int | None = Query(default=None, ge=1, le=200),
               before_message: str | None = Query(default=None, max_length=40),
               _op: Operator = Depends(require_roles(*OPERATOR)), db: Session = Depends(get_session)):
    return svc.ticket_detail(db, ticket_id, message_limit, before_message)


@router.post("/tickets/{ticket_id}/reply", status_code=202)
def reply_ticket(
    ticket_id: str,
    body: ReplyIn,
    idem_key: str | None = Depends(get_idem_key),
    op: Operator = Depends(require_roles(*OPERATOR)),
    db: Session = Depends(get_session),
):
    return svc.reply(db, op, ticket_id, body.text, body.close, idem_key)


@router.post("/tickets/{ticket_id}/actions", status_code=202)
def ticket_action(
    ticket_id: str,
    body: ActionIn,
    op: Operator = Depends(require_roles(*LEAD)),
    db: Session = Depends(get_session),
):
    # Финансовые и необратимые действия подтверждает только старший оператор (принцип четырёх глаз)
    return svc.record_action(db, op, ticket_id, body.action, body.params, body.confirmed)


@router.post("/tickets/{ticket_id}/status")
def ticket_status(
    ticket_id: str,
    body: StatusIn,
    op: Operator = Depends(require_roles(*OPERATOR)),
    db: Session = Depends(get_session),
):
    return svc.set_status(db, op, ticket_id, body.status)


@router.get("/requests/{request_id}/trace")
def request_trace(
    request_id: str,
    _op: Operator = Depends(require_roles(*TRACE_READERS)),
    db: Session = Depends(get_session),
):
    return svc.trace_view(db, request_id)


@router.get("/stats")
def get_stats(_op: Operator = Depends(require_roles(*TRACE_READERS)), db: Session = Depends(get_session)):
    return svc.stats(db)
