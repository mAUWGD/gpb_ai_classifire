import json

import httpx
import pytest

from agent.calculator import ParameterError
from agent.llm import LLMGateway
from agent.dialogue import parse_dialogue_plan, semantic_calculation_plan
from agent.evidence import source_text
from agent.retrieval import Passage
from agent.supervisor import Supervisor
from app.pipeline.contract import AgentRequest, Versions


def test_semantic_plan_preserves_client_parameters_and_executes_tool(monkeypatch):
    body = AgentRequest(request_id="r", conversation_id="c", trace_id="r", idempotency_key="r",
                        channel="web_chat", text="На 15 лет, как часто переоткрывать вклад?",
                        history=[{"author": "client", "text": "Хочу разместить 2,5млн."},
                                 {"author": "agent", "text": "Какой срок для 1 млн?"}])
    semantic = {"goal": "Сравнить периодичность переоткрытия вклада на 15 лет",
                "facts": [{"name": "сумма", "value": "2500000", "unit": "RUB", "quote": "2,5млн", "message_index": 0},
                          {"name": "горизонт", "value": "15", "unit": "years", "quote": "15 лет", "message_index": 2}],
                "tasks": [{"topic": "deposit_rates", "text": "Условия долгосрочных вкладов", "tool": "rag"},
                          {"topic": "deposit_income_calculator", "text": "Условная доходность при ежегодном переоткрытии", "tool": "calculator"}]}
    ref = "source/knowledge#L157-L161"
    passage = Passage("3.9", ref, source_text(ref), "Вклады")
    args = {"principal": "2500000", "annual_rate": "10", "horizon_months": "180", "cycle_months": "12",
            "argument_sources": {"principal": ["fact:0"], "annual_rate": ["scenario"],
                                 "horizon_months": ["fact:1"], "cycle_months": ["scenario"]}}
    with pytest.raises(ParameterError):
        semantic_calculation_plan("calculate_reinvestment", {**args, "principal": "1000000"}, semantic["facts"], [passage])
    calls = []

    def completion(data):
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {
            "content": json.dumps(data, ensure_ascii=False)}}]})

    def handler(request):
        envelope = json.loads(request.content)
        data = json.loads(envelope["messages"][-1]["content"])
        calls.append(data)
        assert data["history"][0]["text"] == body.history[0].text
        assert data["question"] == body.text
        if "topics" in data:
            return completion({"subcategory": "deposit_rates", "operation_intent": "other", "first_queue": "L1",
                               "resolved_question": "Как переоткрывать вклад 2,5 млн на 15 лет?", "risk_reason": None})
        if "planning_goal" in data:
            return completion(semantic)
        if "calculation_task" in data:
            assert data["facts"] == semantic["facts"]
            return httpx.Response(200, json={"choices": [{"finish_reason": "tool_calls", "message": {"tool_calls": [
                {"id": "call1", "type": "function", "function": {"name": "calculate_reinvestment", "arguments": json.dumps(args)}}
            ]}}]})
        assert data["dialogue_plan"]["facts"] == semantic["facts"]
        calculation = data["calculations"][0]
        assert calculation["parameters"]["horizon_months"] == "180"
        assert calculation["parameters"]["principal"] == "2500000"
        answer = ("При условной постоянной ставке 10% и ежегодном реинвестировании доход составит "
                  + calculation["result"]["income"] + " ₽, всего " + calculation["result"]["total"]
                  + " ₽. Будущая ставка не гарантирована.")
        if "answer" in data:
            return completion({"route": "L1", "classified_type": "final_answer", "grounding_status": "supported",
                               "context_status": "consistent", "reason": "Подтверждённый условный сценарий", "passage_ids": [0]})
        return completion({"answer": answer, "response_type": "final_answer", "passage_ids": [0]})

    route = {"normalized_text": body.text, "classification": {"category": "deposit_yield", "subcategory": "deposit_rates",
                                                               "operation_intent": "other"},
             "first_queue": "L1", "reason": "standard_first_line_service", "requires_hitl_review": False,
             "requires_human_confirmation": False, "safety": {"is_blocked": False, "language": "ru"}}
    monkeypatch.setattr(Supervisor, "_passages", lambda *a, **k: [passage])
    gateway = LLMGateway("mock-key", "mock-model", base_url="https://llm.example", transport=httpx.MockTransport(handler))
    try:
        response = Supervisor(gateway, lambda _: route).process(body, Versions(model="m", prompt="p", taxonomy="t"), None)
    finally:
        gateway.close()
    assert response.routing.first_queue == "L1"
    assert response.entities["facts"] == semantic["facts"]
    assert [task["tool"] for task in response.supervisor.plan] == ["rag", "calculator"]
    assert response.supervisor.calculations[0]["intermediate"]["cycles"] == 15
    assert len(calls) == 8
    invented = {**semantic, "facts": [{**semantic["facts"][0], "quote": "1 млн"}]}
    assert parse_dialogue_plan(invented, body)["facts"] == []
