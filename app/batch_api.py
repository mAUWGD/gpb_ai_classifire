import hmac
import json

from fastapi import APIRouter, Depends, File, Header, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm import Session

from .batch import create_job, job_results, job_status
from .config import BATCH_MAX_BYTES, BATCH_TOKEN
from .db import get_session
from .errors import ApiError

router = APIRouter(prefix="/v1/batch")


def require_batch_token(x_batch_token: str | None = Header(default=None)) -> None:
    # Пакетный эндпоинт внутренний (жюри и команда), не клиентский. Полноценная авторизация оператора — вне MVP.
    if not BATCH_TOKEN or not x_batch_token or not hmac.compare_digest(x_batch_token.encode(), BATCH_TOKEN.encode()):
        raise ApiError(401, "unauthorized", "Нужен заголовок X-Batch-Token")


@router.post("", status_code=202, dependencies=[Depends(require_batch_token)])
def create_batch(file: UploadFile = File(...), db: Session = Depends(get_session)):
    content = file.file.read(BATCH_MAX_BYTES + 1)
    if len(content) > BATCH_MAX_BYTES:
        raise ApiError(413, "payload_too_large", "Файл больше допустимого размера")
    return create_job(db, content, file.filename or "upload")


@router.get("/{job_id}", dependencies=[Depends(require_batch_token)])
def get_batch(job_id: str, db: Session = Depends(get_session)):
    status = job_status(db, job_id)
    if status is None:
        raise ApiError(404, "not_found", "Задача не найдена")
    return status


@router.get("/{job_id}/result", dependencies=[Depends(require_batch_token)])
def get_batch_result(job_id: str, db: Session = Depends(get_session)):
    status = job_status(db, job_id)
    if status is None:
        raise ApiError(404, "not_found", "Задача не найдена")
    if status["status"] != "done":
        raise ApiError(409, "conflict", "Задача не завершена", {"reason": "job_running", **status})
    rows = job_results(db, job_id)
    body = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n"
    return Response(content=body, media_type="application/x-ndjson")
