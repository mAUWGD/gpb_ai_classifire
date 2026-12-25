"""Пакетный прогон. Строки файла становятся обычными запросами и идут через тот же конвейер, что и онлайн-сообщения.
Метки из датасета в обработку не попадают: модель BatchRow игнорирует все поля, кроме входных."""

import csv
import hashlib
import io
import json
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import Text, and_, case, cast, func, insert, select
from sqlalchemy.dialects.postgresql import ARRAY, insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .config import BATCH_MAX_ROWS
from .errors import ApiError
from .models import BatchItem, BatchJob, Conversation, Message, Request, Trace, new_id, utcnow
from .pipeline.masking import mask_obj
from .realtime import emit_many
from .schemas import Channel

BATCH_INSERT_SIZE = 500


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


def _recover_request_ids(db: Session, rows: list[tuple[int, BatchRow]], job_id: str) -> dict[str, str]:
    # Older versions could commit a request before linking it to its batch.
    keys = {f"batch:{job_id}:{row.request_id}": row for _, row in rows}
    wanted = func.unnest(
        cast([row.client_id for row in keys.values()], ARRAY(Text)),
        cast(list(keys), ARRAY(Text)),
    ).table_valued("client_id", "idem_key").render_derived()
    existing = db.execute(
        select(Request.idempotency_key, Request.request_id, Request.channel,
               Request.channel_message_id, Message.text, Message.attachments_meta)
        .join(wanted, and_(wanted.c.client_id == Request.client_id,
                           wanted.c.idem_key == Request.idempotency_key))
        .join(Message, Message.id == Request.message_id)
    )
    recovered = {}
    for key, request_id, channel, channel_message_id, text_value, attachments in existing:
        row = keys[key]
        if channel != row.channel or text_value != row.text or channel_message_id is not None or attachments:
            raise ApiError(409, "conflict", "Ключ пакета уже использован для другого сообщения",
                           {"reason": "idempotency_mismatch", "request_id": row.request_id})
        recovered[row.request_id] = request_id
    return recovered


def _insert_batch_items(db: Session, job_id: str, rows: list[tuple[int, BatchRow]],
                        recovered: dict[str, str]) -> None:
    conversations, messages, requests, items, events = [], [], [], [], []
    for line_no, row in rows:
        request_id = recovered.get(row.request_id)
        if request_id is None:
            now = utcnow()
            conversation_id, message_id, request_id = new_id("conv"), new_id("msg"), new_id("REQ")
            conversations.append({
                "id": conversation_id, "client_id": row.client_id, "channel": row.channel,
                "created_at": now, "last_message_at": now,
            })
            messages.append({
                "id": message_id, "conversation_id": conversation_id, "author": "client",
                "text": row.text, "created_at": now,
            })
            requests.append({
                "request_id": request_id, "client_id": row.client_id, "conversation_id": conversation_id,
                "message_id": message_id, "channel": row.channel, "created_at": now,
                "idempotency_key": f"batch:{job_id}:{row.request_id}",
            })
            events.append({
                "type": "message.created", "client_id": row.client_id, "conversation_id": conversation_id,
                "message_id": message_id, "request_id": request_id, "author": "client",
            })
        items.append({"job_id": job_id, "source_id": row.request_id, "request_id": request_id, "line_no": line_no})

    if conversations:
        db.execute(insert(Conversation.__table__).values(conversations))
        db.execute(insert(Message.__table__).values(messages))
        db.execute(insert(Request.__table__).values(requests))
    db.execute(insert(BatchItem.__table__).values(items))
    emit_many(db, events)


def create_job(db: Session, content: bytes, filename: str) -> dict[str, Any]:
    rows = parse_rows(content, filename)
    job_id = job_id_for(content)

    for attempt in range(2):
        try:
            db.execute(
                pg_insert(BatchJob).values(job_id=job_id, filename=filename, total=len(rows))
                .on_conflict_do_nothing(index_elements=[BatchJob.job_id])
            )
            # Concurrent uploads of the same bytes must not both create requests.
            total = db.execute(select(BatchJob.total).where(BatchJob.job_id == job_id)
                               .with_for_update()).scalar_one()
            if total != len(rows):
                raise ApiError(409, "conflict", "Сохранённый пакет отличается от загруженного")
            linked = set(db.scalars(select(BatchItem.source_id).where(BatchItem.job_id == job_id)))
            missing = [(line, row) for line, row in rows if row.request_id not in linked]
            if missing:
                recovered = _recover_request_ids(db, missing, job_id)
                for offset in range(0, len(missing), BATCH_INSERT_SIZE):
                    _insert_batch_items(db, job_id, missing[offset:offset + BATCH_INSERT_SIZE], recovered)
                status = "running" if len(recovered) < len(missing) else job_status(db, job_id)["status"]
            else:
                status = job_status(db, job_id)["status"]
            db.commit()
            return {"job_id": job_id, "total": len(rows), "status": status}
        except IntegrityError as exc:
            db.rollback()
            if getattr(exc.orig, "sqlstate", None) != "23505":
                raise
            if attempt:
                raise ApiError(409, "conflict", "Конфликт загрузки пакета, повторите запрос") from exc
        except Exception:
            db.rollback()
            raise


def job_status(db: Session, job_id: str) -> dict[str, Any] | None:
    row = db.execute(
        select(
            BatchJob.total,
            func.count().filter(Request.status == "done"),
            func.count().filter(Request.status == "failed"),
        )
        .outerjoin(BatchItem, BatchItem.job_id == BatchJob.job_id)
        .outerjoin(Request, Request.request_id == BatchItem.request_id)
        .where(BatchJob.job_id == job_id)
        .group_by(BatchJob.job_id)
    ).one_or_none()
    if row is None:
        return None
    total, done, failed = row
    finished = done + failed
    return {
        "job_id": job_id,
        "status": "done" if finished == total else "running",
        "total": total,
        "done": done,
        "failed": failed,
        "in_progress": total - finished,
    }


def job_results(db: Session, job_id: str) -> list[dict[str, Any]]:
    items = (
        select(BatchItem.source_id, BatchItem.request_id, BatchItem.line_no)
        .where(BatchItem.job_id == job_id)
        .cte("selected_batch")
    )
    timing = (
        select(Trace.request_id, func.sum(Trace.latency_ms).label("latency"), func.sum(Trace.cost_usd).label("cost"))
        .join(items, items.c.request_id == Trace.request_id)
        .group_by(Trace.request_id)
        .subquery()
    )
    trace_reason = func.coalesce(
        func.nullif(Trace.output_masked["routing"]["reason"].astext, ""),
        func.nullif(Trace.output_masked["rule"].astext, ""),
    )
    previous_handoff = (
        select(trace_reason)
        .where(Trace.request_id == Request.request_id, Trace.step == "policy", trace_reason.is_not(None))
        .order_by(Trace.id.desc())
        .limit(1)
        .correlate(Request)
        .scalar_subquery()
    )
    handoff = case(
        (Request.decision.in_(("l2", "escalated")), func.coalesce(
            func.nullif(Request.result["handoff_reason"].astext, ""),
            func.nullif(Request.result["escalation_reason"].astext, ""),
            previous_handoff,
        )),
    )
    rows = db.execute(
        select(items.c.source_id, Request, timing.c.latency, timing.c.cost, handoff)
        .select_from(items)
        .join(Request, Request.request_id == items.c.request_id)
        .outerjoin(timing, timing.c.request_id == Request.request_id)
        .order_by(items.c.line_no)
    )

    out = []
    for source_id, req, latency, cost, handoff_reason in rows:
        res = req.result or {}
        cls = res.get("classification") or {}
        out.append({"request_id": source_id, **mask_obj({
            "category": cls.get("category"),
            "subcategory": cls.get("subcategory"),
            "complexity": cls.get("complexity"),
            "priority": cls.get("priority"),
            "decision": req.decision,
            "reply_text": (res.get("reply") or {}).get("text"),
            "escalation_reason": res.get("escalation_reason"),
            "handoff_reason": handoff_reason,
            "latency_ms": int(latency or 0),
            "first_reply_ready_ms": max(0, round((req.updated_at - req.created_at).total_seconds() * 1000))
            if req.status == "done" else None,
            "cost_usd": float(cost or 0),
        })})
    return out
