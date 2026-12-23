"""Пакетный прогон на синтетическом примере: загрузка, повтор загрузки (без дублей), обработка воркером,
выгрузка результатов, расчёт метрик. Нужны схема 001+002, заглушки CRM и агента."""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from sqlalchemy import func, select  # noqa: E402

from app.batch import create_job, job_results, job_status  # noqa: E402
from app.crm_client import CrmClient  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.metrics import evaluate  # noqa: E402
from app.models import Request  # noqa: E402
from app.pipeline.agent_client import AgentClient  # noqa: E402
from app.pipeline.delivery import deliver_batch  # noqa: E402
from app.pipeline.worker import claim_one, process  # noqa: E402


def check(name: str, ok: bool) -> None:
    print(("OK   " if ok else "FAIL ") + name)
    if not ok:
        raise SystemExit(1)


def main() -> None:
    content = open(os.path.join(ROOT, "scripts/sample/input.jsonl"), "rb").read()
    with SessionLocal() as db:
        first = create_job(db, content, "input.jsonl")
        second = create_job(db, content, "input.jsonl")
        check("повторная загрузка продолжает ту же задачу", first["job_id"] == second["job_id"])
        n_requests = db.scalar(select(func.count()).select_from(Request))
        check("повтор не создал дублей запросов", n_requests == first["total"])

    agent, crm = AgentClient(), CrmClient()
    while (claim := claim_one()) is not None:
        process(claim, agent, crm)
    deliver_batch()

    with SessionLocal() as db:
        status = job_status(db, first["job_id"])
        check(f"задача завершена {status}", status["status"] == "done")
        rows = job_results(db, first["job_id"])

    pred_path = os.path.join(ROOT, "scripts/sample/pred.jsonl")
    with open(pred_path, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(__import__("json").dumps(r, ensure_ascii=False) + "\n")
    print("predictions ->", pred_path)

    import json
    gold = {
        r["request_id"]: r
        for r in (json.loads(line) for line in open(os.path.join(ROOT, "scripts/sample/gold.jsonl"), encoding="utf-8"))
        if r.get("label_source") == "human"
    }
    report = evaluate(gold, rows)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    check("покрытие эталона 100%", report["coverage"] == 1.0)
    print("BATCH CHECKS PASSED")


if __name__ == "__main__":
    main()
