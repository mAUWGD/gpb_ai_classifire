from fastapi import APIRouter, Depends, Header
from sqlalchemy.orm import Session

from .config import DEMO_CLIENTS, DEMO_MODE
from .db import get_session
from .errors import ApiError
from .models import Request
from .schemas import Accepted, FeedbackIn, RequestIn, RequestStatusOut
from . import operator_service as svc
from .service import accept_request

router = APIRouter(prefix="/v1")


def get_client_id(x_client_id: str | None = Header(default=None)) -> str:
    # Заглушка шлюза: в реальной системе заголовок ставит шлюз с подписью
    if not x_client_id:
        raise ApiError(401, "unauthorized", "Нет заголовка X-Client-Id")
    return x_client_id


def get_idem_key(idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")) -> str | None:
    if idempotency_key is not None and len(idempotency_key) > 64:
        raise ApiError(400, "validation_error", "Idempotency-Key длиннее 64 символов")
    return idempotency_key


def _accepted(req: Request) -> Accepted:
    return Accepted(request_id=req.request_id, conversation_id=req.conversation_id, status=req.status)


@router.post("/requests", status_code=202, response_model=Accepted)
def create_request(
    body: RequestIn,
    client_id: str = Depends(get_client_id),
    idem_key: str | None = Depends(get_idem_key),
    db: Session = Depends(get_session),
):
    return _accepted(accept_request(db, client_id, body, idem_key))


@router.post("/conversations/{conversation_id}/messages", status_code=202, response_model=Accepted)
def reply_in_conversation(
    conversation_id: str,
    body: RequestIn,
    client_id: str = Depends(get_client_id),
    idem_key: str | None = Depends(get_idem_key),
    db: Session = Depends(get_session),
):
    return _accepted(accept_request(db, client_id, body, idem_key, conversation_id))


@router.get("/requests/{request_id}", response_model=RequestStatusOut)
def get_request(
    request_id: str,
    client_id: str = Depends(get_client_id),
    db: Session = Depends(get_session),
):
    req = db.get(Request, request_id)
    if req is None or req.client_id != client_id:
        raise ApiError(404, "not_found", "Запрос не найден")
    r = req.result or {}
    return RequestStatusOut(
        request_id=req.request_id,
        conversation_id=req.conversation_id,
        status=req.status,
        decision=req.decision,
        classification=r.get("classification"),
        reply=r.get("reply"),
        ticket_id=r.get("ticket_id"),
        clarify_question=r.get("clarify_question"),
        escalation_reason=r.get("escalation_reason"),
    )


@router.post("/requests/{request_id}/feedback", status_code=201)
def request_feedback(
    request_id: str,
    body: FeedbackIn,
    client_id: str = Depends(get_client_id),
    db: Session = Depends(get_session),
):
    return svc.feedback(db, client_id, request_id, body.helpful, body.comment)


@router.get("/conversations/{conversation_id}")
def get_conversation(
    conversation_id: str,
    client_id: str = Depends(get_client_id),
    db: Session = Depends(get_session),
):
    return svc.conversation_view(db, client_id, conversation_id)


@router.get("/demo/clients")
def demo_clients():
    # Только для демо: список тестовых клиентов для выбора на фронте
    if not DEMO_MODE:
        raise ApiError(404, "not_found", "Недоступно")
    return {"items": [{"client_id": c} for c in DEMO_CLIENTS]}
