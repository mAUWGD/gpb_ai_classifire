"""Пакетный прогон. Строки файла становятся обычными запросами и идут через тот же конвейер, что и онлайн-сообщения.
Метки из датасета в обработку не попадают: модель BatchRow игнорирует все поля, кроме входных."""

import csv
import hashlib
import io
import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from .config import BATCH_MAX_ROWS
from .errors import ApiError
from .models import BatchItem, BatchJob, Request, Trace
from .schemas import Channel, RequestIn
from .service import accept_request


class BatchRow(BaseModel):
    model_config = ConfigDict(extra="ignore")

    request_id: str = Field(min_length=1, max_length=64)
    channel: Channel
    client_id: str = Field(min_length=1, max_length=40)
    text: str = Field(min_length=1, max_length=4000)

    @field_validator("text")
    @classmethod
    def strip_text(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Текст пустой")
        return v


def job_id_for(content: bytes) -> str:
    return "job_" + hashlib.sha256(content).hexdigest()[:16]


def parse_rows(content: bytes, filename: str) -> list[tuple[int, BatchRow]]:
    try:
        decoded = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ApiError(400, "validation_error", "Файл должен быть в UTF-8") from exc

    raw_lines: list[tuple[int, Any]] = []
    if filename.lower().endswith(".csv"):
        for i, row in enumerate(csv.DictReader(io.StringIO(decoded))):
            raw_lines.append((i + 2, row))  # строка 1 — заголовок
    else:
        for n, line in enumerate(decoded.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                raw_lines.append((n, json.loads(line)))
            except ValueError as exc:
                raise ApiError(400, "validation_error", f"Строка {n}: не JSON", {"line": n}) from exc

    if not raw_lines:
        raise ApiError(400, "validation_error", "Файл пуст")
    if len(raw_lines) > BATCH_MAX_ROWS:
        raise ApiError(413, "payload_too_large", f"Больше {BATCH_MAX_ROWS} строк")

    rows: list[tuple[int, BatchRow]] = []
    errors: list[dict] = []
    for n, raw in raw_lines:
        try:
            rows.append((n, BatchRow.model_validate(raw)))
        except ValidationError as exc:
            errors.append({"line": n, "message": exc.errors()[0]["msg"]})
            if len(errors) >= 5:
                break
    if errors:
        raise ApiError(400, "validation_error", "Ошибки в строках файла", {"errors": errors})

    ids = [r.request_id for _, r in rows]
    if len(set(ids)) != len(ids):
        raise ApiError(400, "validation_error", "Повторы request_id в файле")
    return rows


def create_job(db: Session, content: bytes, filename: str) -> dict[str, Any]:
    rows = parse_rows(content, filename)
    job_id = job_id_for(content)

    if db.get(BatchJob, job_id) is None:
        db.add(BatchJob(job_id=job_id, filename=filename, total=len(rows)))
        db.commit()

    for line_no, row in rows:
        # Ключ идемпотентности зависит от задачи и строки: повтор загрузки не создаёт дублей
        req = accept_request(
            db,
            row.client_id,
            RequestIn(channel=row.channel, text=row.text),
            f"batch:{job_id}:{row.request_id}",
        )
        db.execute(
            pg_insert(BatchItem)
            .values(job_id=job_id, source_id=row.request_id, request_id=req.request_id, line_no=line_no)
            .on_conflict_do_nothing()
        )
        db.commit()

    return {"job_id": job_id, "total": len(rows), "status": job_status(db, job_id)["status"]}


def job_status(db: Session, job_id: str) -> dict[str, Any] | None:
    job = db.get(BatchJob, job_id)
    if job is None:
        return None
    counts = dict(
        db.execute(
            select(Request.status, func.count())
            .join(BatchItem, BatchItem.request_id == Request.request_id)
            .where(BatchItem.job_id == job_id)
            .group_by(Request.status)
        ).all()
    )
    done = counts.get("done", 0)
    failed = counts.get("failed", 0)
    finished = done + failed
    return {
        "job_id": job_id,
        "status": "done" if finished == job.total else "running",
        "total": job.total,
        "done": done,
        "failed": failed,
        "in_progress": job.total - finished,
    }


def job_results(db: Session, job_id: str) -> list[dict[str, Any]]:
    rows = db.execute(
        select(BatchItem.source_id, Request)
        .join(Request, Request.request_id == BatchItem.request_id)
        .where(BatchItem.job_id == job_id)
        .order_by(BatchItem.line_no)
    ).all()
    req_ids = [req.request_id for _, req in rows]
    cost_map: dict[str, tuple[int, float]] = {}
    if req_ids:
        for rid, lat, cost in db.execute(
            select(Trace.request_id, func.sum(Trace.latency_ms), func.sum(Trace.cost_usd))
            .where(Trace.request_id.in_(req_ids))
            .group_by(Trace.request_id)
        ).all():
            cost_map[rid] = (int(lat or 0), float(cost or 0))

    out = []
    for source_id, req in rows:
        res = req.result or {}
        cls = res.get("classification") or {}
        latency, cost = cost_map.get(req.request_id, (0, 0.0))
        out.append({
            "request_id": source_id,
            "category": cls.get("category"),
            "subcategory": cls.get("subcategory"),
            "complexity": cls.get("complexity"),
            "priority": cls.get("priority"),
            "decision": req.decision,
            "reply_text": (res.get("reply") or {}).get("text"),
            "escalation_reason": res.get("escalation_reason"),
            "latency_ms": latency,
            "cost_usd": cost,
        })
    return out
