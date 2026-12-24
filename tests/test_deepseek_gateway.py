import json

import httpx
import pytest
from fastapi.testclient import TestClient

from agent.app import app
from agent.deepseek import DeepSeekGateway
from app.pipeline.contract import AgentResponse
from app.pipeline.policy import decide


def completion(content, reason="stop") -> httpx.Response:
    return httpx.Response(200, json={
        "choices": [{"message": {"content": content}, "finish_reason": reason}],
        "usage": {"prompt_tokens": 25, "completion_tokens": 5},
    })


@pytest.mark.parametrize(("content", "finish", "selected"), [
    ('{"passage_id": 1}', "stop", 1),
    ('{"passage_id": null}', "stop", None),
    ('{"passage_id": 2}', "stop", None),
    ('{"passage_id": -1}', "stop", None),
    ('{"passage_id": true}', "stop", None),
    ('{"passage_id": 0, "text": "unsupported"}', "stop", None),
    ('{"passage_id": 0}', "length", None),
    ("   ", "stop", None),
])
def test_gateway_reads_only_approved_passage_ids(content, finish, selected):
    def handle(request):
        body = json.loads(request.content)
        assert str(request.url) == "https://api.deepseek.com/chat/completions"
        assert request.headers["Authorization"] == "Bearer test-key"
        assert body["model"] == "deepseek-flash"
        assert body["response_format"] == {"type": "json_object"}
        assert body["thinking"] == {"type": "disabled"}
        assert json.loads(body["messages"][1]["content"]) == {
            "question": "Где выписка по счёту [число]? Адрес [REDACTED:email].",
            "passages": [{"id": 0, "text": "Фрагмент А"}, {"id": 1, "text": "Фрагмент Б"}],
        }
        return completion(content, finish)

    gateway = DeepSeekGateway("test-key", "deepseek-flash", transport=httpx.MockTransport(handle))
    try:
        index, usage = gateway.select("Где выписка по счёту 1234? Адрес user@example.com.", ["Фрагмент А", "Фрагмент Б"])
        assert index == selected
        assert (usage.tokens_in, usage.tokens_out) == (25, 5)
        assert gateway.select("Вопрос без источников", [])[0] is None
    finally:
        gateway.close()


def test_gateway_network_timeout_fails_closed():
    def timeout(request):
        raise httpx.ReadTimeout("mock timeout", request=request)

    gateway = DeepSeekGateway("test-key", "deepseek-flash", transport=httpx.MockTransport(timeout))
    try:
        assert gateway.select("Где выписка?", ["Утверждённый текст"])[0] is None
    finally:
        gateway.close()


@pytest.mark.parametrize(("selection", "expected"), [
    ('{"passage_ids": [1, 0]}', [1, 0]),
    ('{"passage_ids": []}', []),
    ('{"passage_ids": [0, 0]}', []),
    ('{"passage_ids": [false]}', []),
    ('{"passage_ids": [2]}', []),
    ('{"passage_ids": [0], "answer": "add an unsupported claim"}', []),
])
def test_public_selection_rejects_bad_ids_and_generated_text(selection, expected):
    transport = httpx.MockTransport(lambda request: completion(selection))
    gateway = DeepSeekGateway("test-key", "deepseek-flash", transport=transport)
    try:
        ids, usage = gateway.select_public("Публичный вопрос", ["Справка А", "Справка Б"])
    finally:
        gateway.close()
    assert ids == expected
    assert usage.tokens_out == 5


def test_gateway_does_not_wait_indefinitely_for_keepalive(monkeypatch):
    class KeepAlive(httpx.SyncByteStream):
        def __iter__(self):
            yield b"\n"
            yield b"\n"
            pytest.fail("The response stream was not stopped at the deadline")

    times = iter((0.0, 3.0, 7.0))
    monkeypatch.setattr("agent.deepseek.monotonic", lambda: next(times))
    transport = httpx.MockTransport(lambda request: httpx.Response(200, stream=KeepAlive()))
    gateway = DeepSeekGateway("test-key", "deepseek-flash", transport=transport)
    try:
        assert gateway.select("Где выписка?", ["Утверждённый текст"])[0] is None
    finally:
        gateway.close()


def test_agent_uses_deepseek_for_grounded_faq_only(monkeypatch):
    sent = []

    def handle(request):
        data = json.loads(json.loads(request.content)["messages"][1]["content"])
        sent.append(data)
        if len(sent) == 1:
            return completion('{"passage_id": 0}')
        return httpx.Response(429)

    gateway = DeepSeekGateway("test-key", "deepseek-flash", transport=httpx.MockTransport(handle))
    monkeypatch.setattr(DeepSeekGateway, "from_env", classmethod(lambda cls: gateway))

    def process(service, message, rid, **context):
        response = service.post("/v1/process", json={
            "request_id": rid, "trace_id": rid, "conversation_id": "c-test", "idempotency_key": rid,
            "text": message, "channel": "app_chat", **context,
        })
        return AgentResponse.model_validate(response.raise_for_status().json())

    question = "Как заказать выписку по счёту?"
    with TestClient(app) as service:
        grounded = process(service, question, "R-1")
        risky = process(service, "С карты списали деньги, операцию не совершал.", "R-2")
        private = process(service, question, "R-3", client={"segment": "private", "tenure_months": 2})
        failed = process(service, question, "R-4")
        catalog = process(service, "Какие кредиты предлагает банк?", "R-5")
        balance_help = process(service, "Как посмотреть баланс карты?", "R-6")

    assert len(sent) == 2 and all(set(x) == {"question", "passages"} for x in sent)
    assert grounded.reply is not None
    assert grounded.reply.text == sent[0]["passages"][0]["text"]
    assert grounded.reply.sources == ["source/knowledge_base.md#L579"]
    assert (grounded.usage.tokens_in, grounded.usage.tokens_out) == (25, 5)
    assert decide(grounded, None, None, False).branch == "auto"
    assert decide(risky, None, None, False).branch == "escalated"
    assert private.reply is None and private.operator_draft is not None
    assert failed.reply is None and decide(failed, None, None, False).branch == "l2"
    assert catalog.reply is not None and "Кредит наличными" in catalog.reply.text
    assert balance_help.reply is not None and "выберите нужную карту" in balance_help.reply.text
    assert all(answer.usage.tokens_in == 0 for answer in (catalog, balance_help))


def test_public_retrieval_handles_new_topics_without_faq_rules(monkeypatch):
    outbound_questions = []
    checked_questions = []
    selected_texts = []
    valid_answers = {
        "Что означает ПСК в кредитном договоре?": ("Полная стоимость кредита (ПСК)",),
        "Какие документы нужны для заявки на ипотеку?": ("Документ, удостоверяющий личность",),
        "Как работает оплата по QR-коду?": ("Оплата по QR-коду через СБП позволяет",),
    }

    def handle(request):
        body = json.loads(request.content)
        data = json.loads(body["messages"][1]["content"])
        if '"fully_supported"' in body["messages"][0]["content"]:
            checked_questions.append(data["question"])
            assert [passage["text"] for passage in data["passages"]] == selected_texts
            return completion(json.dumps({"fully_supported": data["question"] in valid_answers}))
        assert '"passage_ids"' in body["messages"][0]["content"]
        outbound_questions.append(data["question"])
        prefixes = valid_answers.get(data["question"], ())
        if "посольство" in data["question"]:
            prefixes = ("Документ, удостоверяющий личность",)
        matches = [p for p in data["passages"] if any(prefix in p["text"] for prefix in prefixes)]
        if prefixes:
            assert matches, data
        selected_texts[:] = [p["text"] for p in matches]
        return completion(json.dumps({"passage_ids": [p["id"] for p in matches]}))

    gateway = DeepSeekGateway("test-key", "deepseek-flash", transport=httpx.MockTransport(handle))
    monkeypatch.setattr(DeepSeekGateway, "from_env", classmethod(lambda cls: gateway))

    def process(service, message, rid, **context):
        response = service.post("/v1/process", json={
            "request_id": rid, "trace_id": rid, "conversation_id": "c-test", "idempotency_key": rid,
            "text": message, "channel": "app_chat", **context,
        })
        return AgentResponse.model_validate(response.raise_for_status().json())

    with TestClient(app) as service:
        for i, question in enumerate(valid_answers):
            answer = process(service, question, f"public-{i}")
            assert answer.reply and answer.reply.text == "\n\n".join(selected_texts)
            assert answer.routing.answer_origin == "public_knowledge"
            assert decide(answer, None, None, False).rule == "grounded_public_knowledge"

        unknown = process(service, "Какие документы нужны для заявки на ипотеку через посольство?", "unknown")
        risk = process(service, "Что означает ПСК? Я не совершал списание.", "fraud")
        personal = process(service, "Какие документы приложены к моей заявке на ипотеку?", "personal")
        private = process(service, next(iter(valid_answers)), "private", client={"segment": "private", "tenure_months": 2})

    assert outbound_questions == [*valid_answers, "Какие документы нужны для заявки на ипотеку через посольство?"]
    assert checked_questions == outbound_questions
    assert all(answer.reply is None for answer in (unknown, risk, personal, private))
    assert decide(risk, None, None, False).branch == "escalated"
