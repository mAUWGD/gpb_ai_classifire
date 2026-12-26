from time import monotonic
from types import SimpleNamespace

import pytest

from agent.deepseek import ComposedAnswer
from agent.ensemble import generate_reviewed
from agent.supervisor import TaskResult
from agent.validators import clarification_supported
from app.pipeline.contract import AgentRequest, Usage


@pytest.mark.parametrize("history,question,summary,blocker,plan,route,revision", [
    (["Не устанавливается приложение банка", "Поищите в официальном магазине",
      "Его там нет", "Какая у вас модель устройства?"], "Айфон",
     "Какую именно модель iPhone вы используете?", "bank_knowledge", None, "L2", False),
    (["Не устанавливается приложение банка", "Установите из официального магазина",
      "В официальном магазине его нет", "Уточните платформу"], "Айфон",
     "Установка на iPhone другими способами не описана. Напишите в чат поддержки в интернет-банке.",
     "none", None, "L1", False),
    ([], "Какая став", "По какому продукту нужна ставка?", "client_input",
     {"missing_fact": "Тип продукта", "next_step": "Посмотреть условия вклада или кредита",
      "basis": {"kind": "topic_choice", "topics": ["deposit_rates", "loan_rates"]}}, "L1", False),
    (["Какая ставка?", "По вкладу или кредиту?"], "По вклд",
     "По какому продукту нужна ставка?", "repairable", None, "L2", True),
    (["Хочу накопить 1 млн за 3 года", "Допускаете последовательные вклады?",
      "Да, допустимо", "Какой вклад предпочтительнее?"], "Без разницы",
     "Какой вариант вклада выбрать?", "repairable", None, "L2", True),
    (["Хочу накопить 1 млн за 3 года", "Какую ставку использовать?"], "Условно 12%",
     "Ежемесячный взнос составит 22 500 рублей.", "repairable", None, "L2", True),
])
def test_review_with_past_dialogue(history, question, summary, blocker, plan, route, revision):
    body = AgentRequest(request_id="r", conversation_id="c", trace_id="r", idempotency_key="r",
                        channel="web_chat", text=question,
                        history=[{"author": ("client", "agent")[i % 2], "text": t} for i, t in enumerate(history)])
    kind = "clarification" if summary.endswith("?") else "final_answer"
    feedback = []

    class Replay:
        model = "offline"

        def generate(self, *args, **kwargs):
            return ComposedAnswer(summary, (), kind), Usage()

        def audit(self, q, answer, passages, *, context, inputs, **kwargs):
            assert [m.text for m in context.history] == history and q == question and answer == summary
            assert inputs["calculations"] == []
            return {"route": route, "blocker": blocker, "clarification_plan": plan,
                    "classified_type": kind, "context_status": "consistent", "reason": blocker,
                    "grounding_status": "clarification_only", "passage_ids": [],
                    "на доработку": blocker == "bank_knowledge"}, Usage()

    supervisor = SimpleNamespace(gateway=Replay(), deadline=monotonic() + 30, revision_limit=1)
    result = TaskResult()
    generate_reviewed(supervisor, body, question, lambda expanded: [], [], [], result, "test",
                      replan=lambda reason: feedback.append(reason) or True, current_plan=lambda: {})
    if blocker == "none":
        assert result.review_queue == "L2" and result.blocker == "human_access"
    else:
        assert result.review_queue == (None if route == "L1" else route)
    assert bool(result.revisions) == bool(feedback) == revision
    assert result.operator_draft.text == summary


def test_unsubstantiated_clarification_basis():
    passage = SimpleNamespace(text="Установите приложение из официального магазина.")
    base = {"missing_fact": "Модель устройства", "next_step": "Выбрать способ установки"}
    for basis in ({}, {"kind": "passage", "id": 0, "quote": "Для отдельных моделей iPhone"},
                  {"kind": "topic_choice", "topics": ["deposit_rates", "deposit_rates"]},
                  {"kind": "calculator", "tool": "calculate_loan_payment", "argument": "device"}):
        assert not clarification_supported({**base, "basis": basis}, [passage])


def test_live_iphone_handoff_disguised_as_supported_answer():
    from agent.evidence import source_text
    from agent.retrieval import Passage
    from agent.validators import route_review

    ref = "source/knowledge#L468-L471"
    passage = Passage("6", ref, source_text(ref), "")
    summary = ("В доступной информации подтверждён только способ установки приложения из официального "
               "магазина; установка на iPhone другими способами не описана. Напишите в чат поддержки "
               "в интернет-банке, указав модель iPhone, версию iOS и что приложение отсутствует в "
               "официальном магазине, — там проверят совместимость и дальнейшие действия.")
    audit = {"route": "L1", "blocker": "none", "classified_type": "final_answer",
             "grounding_status": "supported", "context_status": "consistent", "passage_ids": [0]}
    review = route_review(audit, summary, [passage], [], question="У меня iPhone. Как установить приложение?")
    assert review[0] == "L2" and review[1] == "L1"
    assert "требуется оператор" in review[3]
