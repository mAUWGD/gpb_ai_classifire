"""Заглушка агента по контракту v1. Ответы по ключевым словам, чтобы прогнать конвейер целиком."""

import os
import time

from fastapi import FastAPI, Header

app = FastAPI(title="Agent stub", version="0.1.0")

DELAY_MS = int(os.getenv("AGENT_DELAY_MS", "0"))
VERSIONS = {"model": "stub", "prompt": "stub-1", "taxonomy": "v0"}


def _resp(**kw) -> dict:
    base = {
        "category": "other",
        "subcategory": "other",
        "complexity": "simple",
        "priority": "normal",
        "intents": ["other"],
        "confidence": 0.4,
        "tone": "neutral",
        "language": "ru",
        "safety_flags": [],
        "entities": {},
        "summary": "",
        "reply": None,
        "needs_clarification": True,
        "clarify_question": "Уточните, пожалуйста, что именно вас интересует?",
        "usage": {"tokens_in": 120, "tokens_out": 40, "cost_usd": 0.0004},
        "versions": VERSIONS,
    }
    base.update(kw)
    return base


@app.post("/v1/process")
def process(body: dict, idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")) -> dict:
    if DELAY_MS:
        time.sleep(DELAY_MS / 1000)  # для проверки параллельных воркеров
    text = body.get("text", "").lower()
    if "мошен" in text:
        return _resp(category="fraud", subcategory="fraud_report", complexity="escalation",
                     priority="critical", intents=["fraud_report"], confidence=0.95, tone="negative",
                     safety_flags=["fraud"], needs_clarification=False, clarify_question=None,
                     summary="Клиент сообщает о мошеннической операции")
    if "комисс" in text and "верн" in text:
        return _resp(category="cards", subcategory="refund", complexity="complex", priority="high",
                     intents=["refund", "tariff_change"], confidence=0.9, entities={"amount_rub": 450},
                     needs_clarification=False, clarify_question=None, summary="Запрос возврата комиссии")
    if "карт" in text and "статус" in text:
        return _resp(category="cards", subcategory="card_status", intents=["card_status"], confidence=0.93,
                     needs_clarification=False, clarify_question=None,
                     reply={"text": "Статус карты можно проверить в разделе «Карты» приложения.",
                            "sources": ["cards_tariffs_v2.1"], "grounding": 0.9},
                     summary="Статус карты")
    if "ставк" in text or "вклад" in text:
        return _resp(category="deposits", subcategory="deposit_rate", intents=["deposit_rate"], confidence=0.9,
                     needs_clarification=False, clarify_question=None,
                     reply={"text": "Актуальные ставки по вкладам указаны в тарифах банка.",
                            "sources": ["deposits_tariffs_v3.0"], "grounding": 0.88},
                     summary="Ставки по вкладам")
    return _resp()


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}
