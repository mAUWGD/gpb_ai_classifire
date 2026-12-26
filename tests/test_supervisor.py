from dataclasses import replace
from datetime import date

import pytest

from agent.app import app, process
from agent.calculation_plan import plan_calculation
from agent.calculator import call_tool, ParameterError
from agent.llm import ComposedAnswer
from agent.evidence import EvidenceGate, hybrid_search
from agent.retrieval import Passage
from agent.supervisor import Supervisor, Task
from agent.validators import validate_math
from app.pipeline.contract import AgentRequest, Usage
from app.pipeline.policy import decide


def request(text, **kwargs):
    return AgentRequest(request_id="r", conversation_id="c", trace_id="r", idempotency_key="r",
                        channel="web_chat", text=text, **kwargs)


@pytest.mark.parametrize("name,parameters,expected", [
    ("calculate_deposit_income", dict(principal="100000", annual_rate="12", start="2024-12-01",
                                      end="2025-02-01", payout="at_end"), {"income": "2035.57"}),
    ("calculate_capitalization", dict(principal="100000", annual_rate="12", start="2026-01-01",
                                      end="2026-03-01"), {"income": "1949.11"}),
    ("calculate_savings_income", dict(principal="100000", annual_rate="12", start="2026-01-01",
                                      end="2026-02-01", cashflows=[{"date": "2026-01-16", "amount": "50000"}]),
     {"income": "1282.19"}),
    ("calculate_loan_payment", dict(principal="500000", annual_rate="15", months="36", payment_type="annuity"),
     {"payment": "17332.66"}),
    ("calculate_transfer_fee", dict(amount="1000", rate="0.3", minimum_fee="30"), {"fee": "30.00"}),
    ("calculate_cashback", dict(amount="10000", rate="3", monthly_cap="5000", already_earned="4900", eligible=True),
     {"cashback": "100.00"}),
])
def test_six_financial_tools(name, parameters, expected):
    from agent.calculation_plan import CalculationPlan

    sources = {key: ["client_input"] for key in parameters}
    calculation = call_tool(name, parameters, sources)
    assert all(calculation.result[key] == value for key, value in expected.items())
    plan = CalculationPlan(name, parameters, sources, ())
    assert validate_math(plan, calculation).status == "pass"
    incorrect = replace(calculation, result={**calculation.result, next(iter(expected)): "99999.99"})
    assert validate_math(plan, incorrect).status == "fail"


def test_parameter_gate_rejects_missing_sources_and_invalid_values():
    params = dict(amount="100", rate="0.3")
    with pytest.raises(ParameterError):
        call_tool("calculate_transfer_fee", params, {"amount": ["client_input"]})
    params["rate"] = "NaN"
    with pytest.raises(ParameterError):
        call_tool("calculate_transfer_fee", params, {key: ["client_input"] for key in params})


def test_zero_rate_and_dated_withdrawal():
    loan = dict(principal="120000", annual_rate="0", months="12", payment_type="annuity")
    assert call_tool("calculate_loan_payment", loan, {k: ["client_input"] for k in loan}).result["payment"] == "10000.00"
    savings = dict(principal="100000", annual_rate="12", start="2026-01-01", end="2026-02-01",
                   cashflows=[{"date": "2026-01-16", "amount": "-50000"}])
    assert call_tool("calculate_savings_income", savings, {k: ["client_input"] for k in savings}).result["income"] == "756.16"


@pytest.fixture
def local(monkeypatch):
    monkeypatch.setattr(app.state, "llm", None, raising=False)
    monkeypatch.setattr(app.state, "routing", None, raising=False)
    return lambda text, **kw: process(request(text, **kw), "r")


def test_calculation_and_independent_faqs_use_normal_entrypoint(local):
    q = "Рассчитайте доход по вкладу 100 000 ₽ под 12% годовых с 01.01.2026 по 01.07.2026 без капитализации"
    response = local(q)
    assert response.supervisor.status == "PASS"
    assert response.supervisor.calculations[0]["result"]["income"] == "5950.68"
    assert decide(response, None, "mass", False).branch == "auto"
    response = local("Как заказать выписку по счёту? Что такое льготный период по кредитной карте?")
    assert response.supervisor.status == "PASS" and len(response.intents) == 2
    assert "выписк" in response.reply.text and "льготный период" in response.reply.text
    assert decide(response, None, "mass", False).branch == "auto"


def test_missing_parameters_and_calculation_followup(local):
    original = "Рассчитайте доход вклада 100 000 ₽"
    first = local(original)
    assert first.supervisor.status == "CLARIFY"
    assert decide(first, None, "mass", False).branch == "clarify"
    second = local("12% годовых с 01.01.2026 по 01.07.2026 без капитализации",
                   is_clarification_reply=True, history=[
                       {"author": "client", "text": original},
                       {"author": "agent", "text": first.clarify_question},
                   ])
    assert second.reply and second.supervisor.status == "PASS"
    assert decide(second, None, "mass", True).branch == "auto"


def test_risk_overrides_read_only_calculation(local):
    response = local("Рассчитайте доход по вкладу 100 000 ₽. С карты списали деньги, операцию не совершал.")
    assert not response.reply
    assert decide(response, None, "mass", False).branch in {"l2", "escalated"}
    assert response.routing.requires_hitl_review


def test_context_dependent_clause_does_not_create_spurious_critical_route(local):
    response = local("Не могу найти в приложении график платежей по кредиту. Можете прислать, когда у меня следующий платёж и сколько я уже выплатил?")
    assert decide(response, None, "mass", False).branch == "l2"
    assert not response.routing.requires_hitl_review


def test_handoff_includes_independent_topics(local):
    response = local("Верните комиссию и объясните, почему не пришёл кешбэк.")
    assert decide(response, None, "mass", False).branch in {"l2", "escalated"}
    assert len(response.intents) >= 2


def test_tariff_from_structured_rows():
    plan = plan_calculation("Сколько комиссия за перевод 1000 ₽ по реквизитам в другой банк?", "transfer_fees")
    assert plan.execute().result["fee"] == "30.00"
    assert plan.references and plan.sources["rate"] == list(plan.references)


def test_hybrid_rag_and_document_gate():
    evidence = hybrid_search().search("Какие тарифы на переводы по реквизитам?", "transfer_fees")
    assert evidence and EvidenceGate.check(evidence, "transfer_fees", as_of=date(2026, 12, 25)) is None
    assert EvidenceGate.check(evidence, "transfer_fees", as_of=date(2025, 1, 1))
    missing = replace(evidence[0], passage=Passage("5.2", "source/knowledge#L999999", "", ""))
    assert EvidenceGate.check([missing], "transfer_fees", as_of=date(2026, 12, 25))


def test_evidence_gate_rejects_conflicting_tariffs(monkeypatch):
    evidence = hybrid_search().search("Какие тарифы на переводы по реквизитам?", "transfer_fees")
    first = replace(evidence[0], passage=Passage("5.2", "first", "", ""))
    second = replace(first, passage=Passage("5.2", "second", "", ""))
    def conflicting(source):
        return "| Тип | Комиссия |\n| --- | --- |\n| СБП | " + ("0%" if source == "first" else "1%") + " |"
    monkeypatch.setattr("agent.evidence.source_text", conflicting)
    assert EvidenceGate.check([first, second], "transfer_fees", as_of=date(2026, 12, 25)) == "Противоречащие строки тарифа"


def test_reasoning_gateway_plans_complex_task(monkeypatch):
    import httpx
    import json
    from agent.llm import LLMGateway
    monkeypatch.setenv("LLM_REASONING_MODEL", "reasoning-model")
    def handler(request):
        payload = json.loads(request.content)
        assert payload["model"] == "flash" and payload["thinking"]["type"] == "disabled"
        assert "planning_tasks" in json.loads(payload["messages"][1]["content"])
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"steps":["Проверить условия"]}'},
                                                      "finish_reason": "stop"}]})
    gateway = LLMGateway("test", "flash", base_url="https://llm.example", transport=httpx.MockTransport(handler))
    try:
        steps, _ = gateway.plan_complex(request("Вопрос"), "Вопрос",
                                        [{"text": "Вопрос", "topic": "other", "tool": "rag"}], deadline=None)
        assert steps == ["Проверить условия"]
    finally:
        gateway.close()


def test_supervisor_preserves_draft_on_validator_l2(monkeypatch):
    passage = Passage("5.2", "source/knowledge#L330", "Лимит на один перевод — 600 000 ₽", "")
    # Use actual source text so numeric verification uses the original file.
    from agent.evidence import line_source
    ref, text = line_source("| Лимит на один перевод |")
    passage = replace(passage, source=ref, text=text)
    calls = []

    class Gateway:
        model = "fast"
        reasoning_model = "reasoning"

        def generate(self, body, question, passages, prompt, *, feedback, **kwargs):
            calls.append(feedback)
            return ComposedAnswer("Лимит на один перевод — 600 000 ₽.", (0,), "final_answer"), Usage(tokens_in=10)

        def audit(self, question, answer, passages, **kwargs):
            return {"route": "L2", "classified_type": "final_answer", "reason": "Нужна ручная проверка",
                    "passage_ids": [0]}, Usage(tokens_in=8)

    supervisor = Supervisor(Gateway(), None, revision_limit=2)
    monkeypatch.setattr(supervisor, "_retrieve", lambda task, expanded: [passage])
    task = Task("Какой лимит одного перевода по СБП?", "transfer_security_limits")
    from agent.ensemble import generate_reviewed
    from agent.supervisor import TaskResult
    result = TaskResult()
    generate_reviewed(supervisor, request(task.text), task.text, lambda expanded: [passage],
                      [], [], result, "standard_first_line_service")
    assert result.reply is None and result.attempts == 1
    assert result.review_queue == "L2" and result.validator_route == "L2"
    assert result.operator_draft.text == "Лимит на один перевод — 600 000 ₽."
    assert len(calls) == 4 and len(result.models) == 5



def test_complex_product_question_real_retrieval_and_mock_provider(monkeypatch):
    import json
    import httpx
    from agent.llm import LLMGateway
    from fastapi.testclient import TestClient

    q = "В каких случаях взимается комиссия за обслуживание дебетовой карты?"
    calls = []

    def handler(request):
        body = json.loads(request.content)
        payload = json.loads(body["messages"][1]["content"])
        calls.append(body["thinking"]["type"])
        if "planning_tasks" in payload:
            result = {"steps": ["Проверить условия обслуживания по каждой карте"]}
            return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(result, ensure_ascii=False)},
                                                          "finish_reason": "stop"}]})
        assert payload["planning_steps"] == ["Проверить условия обслуживания по каждой карте"]
        if "answer" in payload:
            passage = next(p for p in payload["passages"] if "Обслуживание в месяц" in p["text"] and "99 ₽" in p["text"])
            answer = payload["answer"]
            result = {"route": "L1", "classified_type": "final_answer", "grounding_status": "supported", "reason": "Подтверждено", "passage_ids": [passage["id"]]}
        else:
            passage = next(p for p in payload["passages"] if "Обслуживание в месяц" in p["text"] and "99 ₽" in p["text"])
            result = {"response_type":"final_answer","answer": "По карте «Стандарт» обслуживание стоит 99 ₽ в месяц, бесплатно при остатке от 30 000 ₽ или тратах от 10 000 ₽. "
                                "По карте «Премиум» — 590 ₽ в месяц, бесплатно при остатке от 1 000 000 ₽.",
                      "passage_ids": [passage["id"]]}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(result, ensure_ascii=False)},
                                                      "finish_reason": "stop"}], "usage": {"prompt_tokens": 10, "completion_tokens": 10}})

    gateway = LLMGateway("test", "flash", base_url="https://llm.example", transport=httpx.MockTransport(handler))
    monkeypatch.setattr(LLMGateway, "from_env", classmethod(lambda cls: gateway))
    with TestClient(app) as service:
        response = service.post("/v1/process", json=request(q).model_dump()).raise_for_status().json()
    from app.pipeline.contract import AgentResponse
    answer = AgentResponse.model_validate(response)
    assert answer.supervisor.status == "PASS" and answer.supervisor.strategy == "ensemble"
    assert answer.supervisor.response_type == "final_answer"
    assert "99 ₽" in answer.reply.text
    assert calls == ["disabled"] * 6
    assert answer.supervisor.plan[0]["planning_step"] == "Проверить условия обслуживания по каждой карте"
    assert decide(answer, None, "mass", False).branch == "auto"


def test_whole_answer_validator_routes():
    from agent.evidence import line_source
    from agent.validators import route_review
    ref, source = line_source("| Лимит на один перевод |")
    passage = Passage("5.2", ref, source, "")
    for route in ("L1", "L2", "HITL"):
        audit = {"route": route, "classified_type": "final_answer", "grounding_status": "supported", "reason": "Решение", "passage_ids": [0]}
        result = route_review(audit, "Лимит на один перевод — 600 000 ₽.", [passage], [])
        assert result[0] == route
        assert result[-1] == [ref]
    audit = {"route": "L1", "classified_type": "clarification", "grounding_status": "clarification_only", "reason": "Нужен вид перевода", "passage_ids": []}
    audit.update(blocker="client_input", clarification_plan={
        "missing_fact": "Цель", "next_step": "Выбрать инструкцию для розыска или возврата",
        "basis": {"kind": "topic_choice", "topics": ["transfer_trace", "transfer_return"]}})
    assert route_review(audit, "Уточните вид перевода.", [], [])[0] == "L1"
    assert route_review({**audit, "classified_type": "final_answer"}, "Уточните вид перевода.", [], [])[0] == "L2"
    assert route_review(audit, "Сообщите пароль.", [], [])[0] == "HITL"
    assert route_review(None, "Текст", [], []) is None


def test_deposit_calculator_contradiction_blocks_l1(monkeypatch):
    monkeypatch.setattr("agent.validators.document", lambda: ["Калькулятора точной доходности на демосайте нет"])
    from agent.evidence import line_source
    from agent.validators import route_review, demo_calculator_conflict
    ref, source = line_source("- Какая ставка по вкладу?")
    passage = Passage("8", ref, source, "")
    audit = {"route": "L1", "classified_type": "clarification", "grounding_status": "supported", "reason": "Ответ полезен", "passage_ids": [0]}
    text = "Актуальные значения и итоговую доходность покажет калькулятор вкладов в приложении."
    checked = route_review(audit, text, [passage], [], question="Какая ставка по вкладу?")
    assert checked[0] == "L2" and checked[1] == "L1"
    assert "калькулятора" in checked[3]
    assert not demo_calculator_conflict("Калькулятора точной доходности на демосайте нет.", "Вклад")
    assert not demo_calculator_conflict("В реальном банковском приложении доступен калькулятор вкладов.", "Вклад")
