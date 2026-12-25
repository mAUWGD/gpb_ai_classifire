from html import escape
import hmac
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Response
from fastapi.responses import HTMLResponse, PlainTextResponse
from pydantic import Field
from sqlalchemy.orm import Session

from .client_auth import get_client_id
from .config import DEMO_CLIENTS, DEMO_MODE, INTEGRATION_TOKEN
from .db import get_session
from .errors import ApiError
from .knowledge_sources import citation_text
from .models import Request
from .pipeline.masking import mask_pii
from .schemas import Accepted, FeedbackIn, RequestIn, RequestStatusOut
from . import operator_service as svc
from .service import accept_request
from .pipeline.public_terms import card_tariffs

router = APIRouter(prefix="/v1")


@router.get("/public/card-tariffs", response_class=HTMLResponse)
def tariff_document():
    terms = card_tariffs()
    if terms is None:
        raise ApiError(404, "not_found", "Тарифы недоступны")
    date, rows, _ = terms
    table = []
    for index, row in enumerate(rows):
        tag = "th" if index == 0 else "td"
        table.append("<tr>" + "".join(f"<{tag}>{escape(cell)}</{tag}>" for cell in row) + "</tr>")
    return (
        '<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
        '<title>Тарифы по дебетовым картам</title><style>body{font:16px/1.5 system-ui;color:#12294b;'
        'max-width:920px;margin:5vh auto;padding:16px}table{border-collapse:collapse}th,td{padding:12px;'
        'border:1px solid #d5deeb;text-align:left;vertical-align:top}th{background:#e8f1ff}'
        'div{overflow:auto}</style><h1>Тарифы по дебетовым картам</h1>'
        f'<p>Демонстрационная база банка · § 2.2 · действует с {date}</p><div><table>'
        + "".join(table) + "</table></div></html>"
    )


class IntegrationMessage(RequestIn):
    client_id: str = Field(min_length=1, max_length=40)


def integration_access(x_integration_token: Annotated[str | None, Header()] = None) -> None:
    if not INTEGRATION_TOKEN or not x_integration_token or not hmac.compare_digest(
        x_integration_token.encode(), INTEGRATION_TOKEN.encode()
    ):
        raise ApiError(401, "unauthorized", "Требуется токен интеграции")


def get_idem_key(idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")) -> str | None:
    if idempotency_key is not None and (not idempotency_key.strip() or len(idempotency_key) > 64):
        raise ApiError(400, "validation_error", "Idempotency-Key должен содержать от 1 до 64 символов")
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
    return _request_status(req)


def _request_status(req: Request) -> RequestStatusOut:
    result = dict(req.result or {})
    if result.get("reply"):
        result["reply"] = {"text": mask_pii(result["reply"]["text"])}
    if result.get("clarify_question"):
        result["clarify_question"] = mask_pii(result["clarify_question"])
    return RequestStatusOut.model_validate({
        **result,
        "request_id": req.request_id,
        "conversation_id": req.conversation_id,
        "status": req.status,
        "decision": req.decision,
    })


@router.get("/requests/{request_id}/sources/{index}", response_class=PlainTextResponse)
def request_source(request_id: str, index: int, client_id: str = Depends(get_client_id),
                   db: Session = Depends(get_session)):
    req = db.get(Request, request_id)
    if req is None or req.client_id != client_id or req.decision != "auto":
        raise ApiError(404, "not_found", "Источник не найден")
    result = req.result or {}
    sources = result.get("sources") or []
    excerpt = citation_text(sources[index], result.get("knowledge_version")) if 0 <= index < len(sources) else None
    if excerpt is None:
        raise ApiError(404, "not_found", "Источник не найден или версия базы изменилась")
    return PlainTextResponse(excerpt, headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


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
    response: Response,
    client_id: str = Depends(get_client_id),
    if_none_match: str | None = Header(default=None),
    db: Session = Depends(get_session),
):
    body, etag = svc.conversation_view(db, client_id, conversation_id, if_none_match)
    headers = {"ETag": etag, "Cache-Control": "private, no-store"}
    if body is None:
        return Response(status_code=304, headers=headers)
    response.headers.update(headers)
    return body


@router.post("/integrations/requests", status_code=202, response_model=Accepted,
             dependencies=[Depends(integration_access)])
def create_integration_request(body: IntegrationMessage, idem_key: str | None = Depends(get_idem_key),
                               db: Session = Depends(get_session)):
    return _accepted(accept_request(db, body.client_id, body, idem_key))


@router.get("/integrations/clients/{client_id}/requests/{request_id}", response_model=RequestStatusOut,
            dependencies=[Depends(integration_access)])
def integration_request_status(client_id: str, request_id: str, db: Session = Depends(get_session)):
    return get_request(request_id, client_id, db)


@router.get("/integrations/clients/{client_id}/conversations/{conversation_id}",
            dependencies=[Depends(integration_access)])
def integration_conversation(client_id: str, conversation_id: str, response: Response,
                             if_none_match: str | None = Header(default=None),
                             db: Session = Depends(get_session)):
    return get_conversation(conversation_id, response, client_id, if_none_match, db)


@router.get("/demo/clients")
def demo_clients():
    # Только для демо: список тестовых клиентов для выбора на фронте
    if not DEMO_MODE:
        raise ApiError(404, "not_found", "Недоступно")
    return {"items": [{"client_id": c} for c in DEMO_CLIENTS]}
