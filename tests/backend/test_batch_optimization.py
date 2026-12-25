"""Transaction and compatibility checks for bulk batch ingestion."""

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import func, select

from app import batch
from app.models import BatchItem, BatchJob, Conversation, Message, Request, Trace, utcnow
from app.schemas import RequestIn
from app.service import accept_request


def sample():
    return "\n".join(json.dumps({
        "request_id": identifier, "client_id": "TEST-BATCH", "channel": "email",
        "text": f"Message {identifier}", "gold_answer": "ignored",
    }) for identifier in ("row-2", "row-1")).encode()


def table_counts(db):
    return [db.scalar(select(func.count()).select_from(model)) for model in (
        BatchJob, BatchItem, Conversation, Message, Request,
    )]


def test_parallel_uploads_share_one_batch_and_one_request_per_row(backend):
    _, sessions = backend
    barrier = Barrier(2, timeout=10)
    content = sample()

    def upload():
        with sessions() as db:
            barrier.wait()
            return batch.create_job(db, content, "input.jsonl")

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = [pool.submit(upload) for _ in range(2)]
        assert first.result(timeout=15) == second.result(timeout=15)
    with sessions() as db:
        assert table_counts(db) == [1, 2, 2, 2, 2]
        assert [row["request_id"] for row in batch.job_results(db, batch.job_id_for(content))] == ["row-2", "row-1"]


def test_bulk_failure_rolls_back_the_job_and_all_inserted_rows(backend, monkeypatch):
    _, sessions = backend
    content = sample()
    insert_items = batch._insert_batch_items

    def fail_after_inserting_second_chunk(db, job_id, rows, recovered):
        insert_items(db, job_id, rows, recovered)
        if rows[0][0] == 2:
            raise RuntimeError("simulated failure after inserts")

    with monkeypatch.context() as patch:
        patch.setattr(batch, "BATCH_INSERT_SIZE", 1)
        patch.setattr(batch, "_insert_batch_items", fail_after_inserting_second_chunk)
        with sessions() as db, pytest.raises(RuntimeError, match="after inserts"):
            batch.create_job(db, content, "input.jsonl")

    with sessions() as db:
        assert table_counts(db) == [0, 0, 0, 0, 0]
        assert batch.create_job(db, content, "input.jsonl")["total"] == 2
        assert table_counts(db) == [1, 2, 2, 2, 2]


def test_reupload_recovers_legacy_request_and_export_uses_old_policy_trace(backend):
    _, sessions = backend
    content = sample()
    job_id = batch.job_id_for(content)
    with sessions() as db:
        db.add(BatchJob(job_id=job_id, filename="original.jsonl", total=2))
        db.commit()
        old = accept_request(
            db, "TEST-BATCH", RequestIn(channel="email", text="Message row-2"),
            f"batch:{job_id}:row-2",
        )
        old.status = "done"
        old.decision = "l2"
        old.result = {"reply": {"text": "Contact private@example.net"}}
        old.updated_at = utcnow()
        db.add_all([
            Trace(request_id=old.request_id, step="policy", latency_ms=4, output_masked={"rule": "previous_reason"}),
            Trace(request_id=old.request_id, step="policy", latency_ms=6, output_masked={}),
        ])
        db.commit()
        old_id = old.request_id

    with sessions() as db:
        assert batch.create_job(db, content, "reupload.jsonl")["status"] == "running"
        assert table_counts(db) == [1, 2, 2, 2, 2]
        assert db.get(BatchItem, (job_id, "row-2")).request_id == old_id
        result = batch.job_results(db, job_id)[0]
        assert result["request_id"] == "row-2"
        assert result["handoff_reason"] == "previous_reason"
        assert result["reply_text"] == "Contact [email]"
        assert result["latency_ms"] == 10
