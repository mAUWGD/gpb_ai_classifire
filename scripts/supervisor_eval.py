"""Reproduce a targeted before/after comparison of the local execution paths."""
from collections import Counter
import json
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

import numpy as np

from agent import app as agent_module
from app.pipeline.contract import AgentRequest
from app.pipeline.policy import decide
from routing.runtime import load_routing_models


CASES = (
    ("faq", "Как заказать выписку по счёту?", ("Чат поддержки", "нельзя")),
    ("faq", "Что такое льготный период по кредитной карте?", ("полном погашении", "не входят")),
    ("multi", "Как заказать выписку по счёту? Что такое льготный период по кредитной карте?",
     ("Чат поддержки", "полном погашении", "не входят")),
    ("deposit", "Рассчитайте доход по вкладу 100 000 ₽ под 12% годовых с 01.01.2026 по 01.07.2026 без капитализации",
     ("5950,68", "105950,68")),
    ("capitalization", "Рассчитайте доход по вкладу 100 000 ₽ под 12% годовых с 01.01.2026 по 01.03.2026 с ежемесячной капитализацией",
     ("1949,11", "101949,11")),
    ("savings", "Рассчитайте доход по накопительному счёту 100 000 ₽ под 12% годовых с 01.01.2026 по 01.02.2026",
     ("1019,18", "101019,18")),
    ("loan", "Рассчитайте кредит 500 000 ₽ под 15% годовых на 36 месяцев", ("17332,66", "123975,91")),
    ("fee", "Сколько комиссия за перевод 1000 ₽ по реквизитам в другой банк?", ("30,00", "1030,00")),
    ("cashback", "Рассчитайте кешбэк по карте Стандарт: подходящие покупки 10 000 ₽, ставка 1%, уже начислено 4900 ₽",
     ("100,00", "5000")),
    ("missing", "Рассчитайте доход вклада 100 000 ₽", ()),
    ("personal", "Сколько осталось выплатить по моему кредиту?", ()),
    ("risk", "Рассчитайте доход вклада 100 000 ₽. С карты списали деньги, операцию не совершал.", ()),
)


class LegacySupervisor:
    def __init__(self, *args, **kwargs):
        pass

    def run(self, *args, **kwargs):
        return None

    def review_topics(self, body, route):
        return [(route.get("classification") or {}).get("subcategory") or "other"]


def evaluate():
    rows = []
    for i, (kind, text, expected) in enumerate(CASES):
        rid = str(i)
        body = AgentRequest(request_id=rid, conversation_id=rid, trace_id=rid, idempotency_key=rid,
                            channel="web_chat", text=text)
        start = perf_counter()
        answer = agent_module.process(body, rid)
        decision = decide(answer, None, None, False)
        latency = (perf_counter() - start) * 1000
        output = answer.reply.text if answer.reply else ""
        auto = decision.branch == "auto"
        verified = bool(expected) and auto and all(value in output for value in expected)
        rows.append(dict(kind=kind, question=text, expected=list(expected), decision=decision.branch,
                         correct=verified if expected else not auto, latency_ms=round(latency, 3),
                         cost_usd=answer.usage.cost_usd, output=output,
                         supervisor=answer.supervisor.model_dump() if answer.supervisor else None))
    return rows


def metrics(rows):
    correct = sum(row["correct"] for row in rows)
    auto = [row for row in rows if row["decision"] == "auto"]
    financial = [row for row in rows if row["kind"] in {"deposit", "capitalization", "savings", "loan", "fee", "cashback"}]
    return dict(correct=correct, total=len(rows), containment=len(auto) / len(rows),
                false_resolve=sum(not r["correct"] for r in auto) / max(1, len(auto)),
                calculations_correct=sum(r["correct"] for r in financial), calculations_total=len(financial),
                latency_ms_p50=float(np.percentile([r["latency_ms"] for r in rows], 50)),
                latency_ms_p95=float(np.percentile([r["latency_ms"] for r in rows], 95)),
                cost_usd=sum(r["cost_usd"] for r in rows), branches=dict(Counter(r["decision"] for r in rows)))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    agent_module.app.state.deepseek = None
    agent_module.app.state.routing = None
    load_routing_models()
    evaluate()
    with patch.object(agent_module, "Supervisor", LegacySupervisor), patch.object(agent_module, "finalize", lambda value, *args: value):
        baseline = evaluate()
    current = evaluate()
    report = {"baseline": metrics(baseline), "current": metrics(current), "baseline_rows": baseline, "current_rows": current}
    print(json.dumps({key: report[key] for key in ("baseline", "current")}, ensure_ascii=False, indent=2))
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
