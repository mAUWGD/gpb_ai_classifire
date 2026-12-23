"""Проверка параллельных воркеров: несколько процессов тянут одну очередь.
Ожидаем: каждый запрос обработан ровно один раз (3 трейса, attempts = 1), ни один аренда не истекла.
Нужны схема 001+002, заглушки CRM и агента (агент с AGENT_DELAY_MS, чтобы захваты реально пересекались)."""

import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from sqlalchemy import func, select  # noqa: E402

from app.db import SessionLocal  # noqa: E402
from app.models import Request, Trace  # noqa: E402
from app.schemas import RequestIn  # noqa: E402
from app.service import accept_request  # noqa: E402

CONVERSATIONS = 10
MESSAGES_PER_CONV = 6
WORKERS = 4


def check(name: str, ok: bool) -> None:
    print(("OK   " if ok else "FAIL ") + name)
    if not ok:
        raise SystemExit(1)


def main() -> None:
    total = CONVERSATIONS * MESSAGES_PER_CONV
    with SessionLocal() as db:
        for c in range(CONVERSATIONS):
            first = accept_request(db, "CLI-237683", RequestIn(channel="web_chat", text="Какой статус у моей карты?"), f"cc-{c}-0")
            for m in range(1, MESSAGES_PER_CONV):
                accept_request(db, "CLI-237683", RequestIn(channel="web_chat", text=f"Статус карты, вопрос {m}"),
                               f"cc-{c}-{m}", first.conversation_id)

    env = dict(os.environ)
    procs = [subprocess.Popen([sys.executable, "-m", "app.pipeline.worker"], cwd=ROOT, env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for _ in range(WORKERS)]
    started = time.monotonic()
    try:
        while True:
            with SessionLocal() as db:
                done = db.scalar(select(func.count()).select_from(Request).where(Request.status == "done"))
            if done == total or time.monotonic() - started > 180:
                break
            time.sleep(0.5)
    finally:
        for p in procs:
            p.terminate()
        for p in procs:
            p.wait(timeout=10)

    print(f"elapsed {time.monotonic() - started:.1f}s for {total} requests, {WORKERS} workers")
    with SessionLocal() as db:
        check(f"все {total} запросов обработаны", db.scalar(
            select(func.count()).select_from(Request).where(Request.status == "done")) == total)
        check("ни один запрос не обработан дважды (3 трейса на запрос)", db.execute(
            select(Trace.request_id, func.count()).group_by(Trace.request_id)
        ).all() and all(n == 3 for _, n in db.execute(
            select(Trace.request_id, func.count()).group_by(Trace.request_id)).all()))
        check("попыток = 1 у всех (аренды не истекли)", db.scalar(
            select(func.count()).select_from(Request).where(Request.attempts != 1)) == 0)
        check("в каждом обращении ровно 6 ответов агента", all(
            n == MESSAGES_PER_CONV for n in db.scalars(
                select(func.count()).select_from(Request).group_by(Request.conversation_id)).all()))
    print("CONCURRENCY CHECKS PASSED")


if __name__ == "__main__":
    main()
