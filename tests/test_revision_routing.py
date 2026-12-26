from time import monotonic
from types import SimpleNamespace

import pytest

from agent.deepseek import ComposedAnswer
from agent.ensemble import generate_reviewed
from agent.supervisor import TaskResult
from app.pipeline.contract import Usage


@pytest.mark.parametrize("route,flag,mixed,retries,expected", [
    ("L1", False, True, 1, None),
    ("L2", True, False, 1, None),
    ("L2", False, False, 0, "L2"),
    ("HITL", True, False, 0, "HITL"),
])
def test_revision_routing(route, flag, mixed, retries, expected):
    class Gateway:
        model = "offline"
        def generate(self, *args, inputs, feedback, **kwargs):
            if feedback:
                assert inputs["previous_summary"]
            answer = "За какой срок хотите накопить?"
            if mixed and not feedback:
                answer += " Проверьте сумму в калькуляторе."
            return ComposedAnswer(answer, (), "clarification"), Usage()

        def audit(self, *args, inputs, **kwargs):
            revised = "previous_summary" in inputs
            return {"route": "L1" if revised else route, "на доработку": False if revised else flag,
                    "classified_type": "clarification", "grounding_status": "clarification_only",
                    "blocker": "client_input", "clarification_plan": {
                        "missing_fact": "Период", "next_step": "Рассчитать взнос за указанный горизонт",
                        "basis": {"kind": "calculator", "tool": "calculate_monthly_contribution", "argument": "horizon_months"}},
                    "context_status": "consistent", "reason": "Уточнить срок", "passage_ids": []}, Usage()

    supervisor = SimpleNamespace(gateway=Gateway(), deadline=monotonic() + 30, revision_limit=2)
    result = TaskResult()
    generate_reviewed(supervisor, None, "Пополняю регулярно", lambda expanded: [], [], [], result, "test")
    assert result.review_queue == expected
    assert len(result.revisions) == retries
    assert result.attempts == retries + 1


def test_three_replans_replace_context_and_stop_at_limit():
    plans = []

    class Gateway:
        model = "offline"

        def generate(self, *args, inputs, feedback, **kwargs):
            assert inputs["dialogue_plan"]["number"] == len(plans)
            return ComposedAnswer("Уточните срок?", (), "clarification"), Usage()

        def audit(self, *args, **kwargs):
            return {"route": "L2", "на доработку": True, "classified_type": "clarification",
                    "grounding_status": "clarification_only", "context_status": "conflict",
                    "reason": "Перепланировать", "passage_ids": []}, Usage()

    def replan(feedback):
        assert feedback == "Перепланировать"
        plans.append({"number": len(plans) + 1})
        return True

    supervisor = SimpleNamespace(gateway=Gateway(), deadline=monotonic() + 30, revision_limit=3)
    result = TaskResult()
    generate_reviewed(supervisor, None, "Пополняю регулярно", lambda expanded: [], [], [], result, "test",
                      dialogue_plan={"number": 0}, replan=replan, current_plan=lambda: plans[-1])
    assert result.review_queue == "L2"
    assert result.attempts == 4
    assert len(plans) == len(result.revisions) == 3
